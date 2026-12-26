"""Statistiklagret. Både Discord-boten och Flask-hemsidan ska bara prata med den här modulen."""
import asyncio
import json
import logging
import math
import re
import time

import db

log = logging.getLogger(__name__)

STEAM64_BASE = 76561197960265728
RANK_NAMES = [
    "Initiate", "Seeker", "Acolyte", "Sentinel", "Mystic", "Ritualist",
    "Emissary", "Oracle", "Phantom", "Ascendant", "Eternus",
]  # tier 1-11, verifierat mot /v1/assets/ranks 2026-11-27 (tier 0 = Obscurus = orankad)
PERIODS = {"vecka": 7 * 86400, "månad": 30 * 86400, "totalt": None}
METRICS = {
    "vinster": "wins",
    "matcher": "games",
    "kd": "(CAST(total_kills AS REAL) / MAX(total_deaths, 1))",
    "winrate": "(CAST(wins AS REAL) / games)",
}
RATE_METRICS = {"kd", "winrate"}
MIN_GAMES_RATE = 5  # färre matcher än så gör kvoter till brus
DIRECTIONS = {"högst": "DESC", "lägst": "ASC"}


def vanity_name(text: str) -> str | None:
    """Namnet i en anpassad Steam-länk (steamcommunity.com/id/<namn>), annars None."""
    m = re.search(r"steamcommunity\.com/id/([^/?#\s]+)", text.strip())
    return m.group(1) if m else None


async def resolve_account(api, text: str) -> int | None:
    """Som parse_account_id, men löser även upp anpassade Steam-länkar (/id/...) via Steam. Kastar vid nätfel."""
    account_id = parse_account_id(text)
    if account_id is None and (name := vanity_name(text)):
        steam64 = await api.resolve_vanity(name)
        account_id = parse_account_id(str(steam64)) if steam64 else None
    return account_id


def parse_account_id(text: str) -> int | None:
    """Tar konto-ID, SteamID64 eller steamcommunity.com/profiles/-länk. Anpassade länkar: se resolve_account."""
    text = text.strip()
    m = re.search(r"steamcommunity\.com/profiles/(\d{17})", text)
    if m:
        text = m.group(1)
    if not text.isdigit():
        return None
    n = int(text)
    if n >= STEAM64_BASE:
        n -= STEAM64_BASE
    return n if 0 < n < 2**32 else None


def rank_label(badge: int | None) -> str:
    if not badge:
        return "Unranked"
    tier, sub = divmod(int(badge), 10)
    if 1 <= tier <= len(RANK_NAMES):
        return f"{RANK_NAMES[tier - 1]} {sub}" if sub else RANK_NAMES[tier - 1]
    return "Okänd rank"


def rank_tier(badge: int | None) -> int | None:
    if not badge:
        return None
    tier = int(badge) // 10
    return tier if 1 <= tier <= len(RANK_NAMES) else None


def since_ts(period: str) -> int:
    seconds = PERIODS[period]
    return 0 if seconds is None else int(time.time()) - seconds


# --- medlemmar -------------------------------------------------------------

def link(discord_id: int, account_id: int) -> None:
    """Raises sqlite3.IntegrityError om kontot redan är kopplat till någon annan."""
    with db.connect() as c:
        c.execute(
            "INSERT INTO members (discord_id, account_id, public_stats, linked_at) VALUES (?, ?, 1, ?) "
            "ON CONFLICT(discord_id) DO UPDATE SET account_id = excluded.account_id, linked_at = excluded.linked_at",
            (discord_id, account_id, int(time.time())),
        )


def get_account(discord_id: int) -> int | None:
    with db.connect() as c:
        row = c.execute("SELECT account_id FROM members WHERE discord_id = ?", (discord_id,)).fetchone()
    return row["account_id"] if row else None


def all_members() -> list:
    with db.connect() as c:
        return c.execute("SELECT discord_id, account_id FROM members").fetchall()


def get_public(discord_id: int) -> bool | None:
    """Om medlemmen syns på hemsidan, eller None om medlemmen saknar akt."""
    with db.connect() as c:
        row = c.execute("SELECT public_stats FROM members WHERE discord_id = ?", (discord_id,)).fetchone()
    return bool(row["public_stats"]) if row else None


def set_public(discord_id: int, public: bool) -> bool:
    """Medlemmens eget val. Returnerar False om medlemmen saknar akt."""
    with db.connect() as c:
        return c.execute(
            "UPDATE members SET public_stats = ?, visibility_set_at = ? WHERE discord_id = ?",
            (int(public), int(time.time()), discord_id),
        ).rowcount > 0


def public_members() -> list:
    """Bara medlemmar som är offentliga. Hemsidan får inte visa någon annan."""
    with db.connect() as c:
        return c.execute("SELECT discord_id, account_id FROM members WHERE public_stats = 1").fetchall()


# --- hämtning --------------------------------------------------------------

async def refresh_ranks(api, account_ids: list[int]) -> None:
    """Rank för hela gruppen i ett anrop. Best effort: fel loggas men stoppar inget."""
    if not account_ids:
        return
    try:
        ranks = await api.ranks(account_ids)
    except Exception:
        log.exception("Rank-batch misslyckades")
        return
    now = int(time.time())
    with db.connect() as c:
        current = {r["account_id"]: r["badge"] for r in c.execute("SELECT account_id, badge FROM ranks")}
        c.executemany(  # historik för "största klättrare": en rad per ny badge
            "INSERT OR IGNORE INTO rank_history (account_id, badge, changed_at) VALUES (?, ?, ?)",
            [(acc, badge, now) for acc, badge in ranks.items() if current.get(acc) != badge],
        )
        c.executemany(  # announced_badge lämnas orörd: den sköts av rankflödet (rank_changes)
            "INSERT INTO ranks (account_id, badge, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(account_id) DO UPDATE SET badge = excluded.badge, updated_at = excluded.updated_at",
            [(acc, badge, now) for acc, badge in ranks.items()],
        )


async def refresh_overview(api, account_ids: list[int]) -> None:
    """Rank och hjältestatistik för hela gruppen med två anrop. Best effort: fel loggas men stoppar inget."""
    if not account_ids:
        return
    await refresh_ranks(api, account_ids)
    try:
        heroes = await api.hero_stats(account_ids)
    except Exception:
        log.exception("Hjältestatistik-batch misslyckades")
        heroes = []
    with db.connect() as c:
        for acc in {h["account_id"] for h in heroes}:
            c.execute("DELETE FROM hero_totals WHERE account_id = ?", (acc,))
        c.executemany(
            "INSERT OR REPLACE INTO hero_totals (account_id, hero_id, games, wins, kills, deaths, assists) "
            "VALUES (:account_id, :hero_id, :games, :wins, :kills, :deaths, :assists)",
            heroes,
        )


async def refresh_history(api, account_id: int) -> int:
    """Hämtar och lagrar matchhistorik. Kastar fel vid API-problem. Returnerar antal räknade matcher.

    Rader som filtret avvisar tas bort, så att äldre versioners ofiltrerade rader inte blåser upp siffrorna.
    """
    matches, rejected = await api.match_history(account_id)
    with db.connect() as c:
        c.executemany(
            "DELETE FROM matches WHERE account_id = ? AND match_id = ?", [(account_id, mid) for mid in rejected]
        )
        c.executemany(
            "INSERT OR REPLACE INTO matches (match_id, account_id, start_time, hero_id, team, match_mode, kills, "
            "deaths, assists, won, duration_s, net_worth) VALUES (:match_id, :account_id, :start_time, :hero_id, "
            ":team, :match_mode, :kills, :deaths, :assists, :won, :duration_s, :net_worth)",
            matches,
        )
    return len(matches)


MATE_MIN_GAMES = 3      # lagkamrater med färre gemensamma matcher sparas inte (slumpade spelare)
STRANGER_NAME_LIMIT = 10  # Steam-namn hämtas bara för de vanligaste icke-medlemmarna per medlem


async def refresh_mates(api, account_ids: list[int]) -> None:
    """Lagkamrater per medlem (ett anrop per medlem) och Steam-namn för de vanligaste (ett anrop totalt).

    Best effort: fel loggas men stoppar inget. Bara det publika Steam-namnet sparas.
    """
    if not account_ids:
        return
    members = set(account_ids) | {r["account_id"] for r in all_members()}
    wanted_names: set[int] = set()
    for acc in account_ids:
        try:
            mates = await api.mate_stats(acc)
        except Exception:
            log.exception("Lagkamrater misslyckades för %s", acc)
            continue
        mates = [m for m in mates if m["games"] >= MATE_MIN_GAMES]
        with db.connect() as c:
            c.execute("DELETE FROM mates WHERE account_id = ?", (acc,))
            c.executemany(
                "INSERT INTO mates (account_id, mate_id, games, wins) VALUES (?, ?, ?, ?)",
                [(acc, m["mate_id"], m["games"], m["wins"]) for m in mates],
            )
        strangers = sorted((m for m in mates if m["mate_id"] not in members), key=lambda m: -m["games"])
        wanted_names.update(m["mate_id"] for m in strangers[:STRANGER_NAME_LIMIT])
    if not wanted_names:
        return
    try:
        names = await api.steam_names(sorted(wanted_names))
    except Exception:
        log.exception("Steam-namn misslyckades")
        return
    now = int(time.time())
    with db.connect() as c:
        c.executemany(
            "INSERT OR REPLACE INTO steam_names (account_id, name, updated_at) VALUES (?, ?, ?)",
            [(acc, name, now) for acc, name in names.items()],
        )


async def refresh_member(api, account_id: int) -> int:
    """En medlem: historik (kastar fel) plus rank, hjältestatistik och lagkamrater (best effort)."""
    n = await refresh_history(api, account_id)
    await refresh_overview(api, [account_id])
    await refresh_mates(api, [account_id])
    return n


# --- frågor ----------------------------------------------------------------

def totals(account_id: int, since: int = 0) -> dict:
    """Summerade matcher från och med `since` (unix-tid, 0 = hela arkivet)."""
    with db.connect() as c:
        row = c.execute(
            "SELECT COUNT(*) AS games, COALESCE(SUM(won), 0) AS wins, COALESCE(SUM(kills), 0) AS kills, "
            "COALESCE(SUM(deaths), 0) AS deaths, COALESCE(SUM(assists), 0) AS assists "
            "FROM matches WHERE account_id = ? AND start_time >= ?",
            (account_id, since),
        ).fetchone()
    return dict(row)


def main_heroes(account_id: int, c=None) -> list[dict]:
    """De tre mains: [{hero_id, games, wins}], ur hela historiken (hero_totals) om den finns, annars ur matches."""
    if c is None:
        with db.connect() as c:
            return main_heroes(account_id, c)
    heroes = c.execute(  # hela historiken (hero-stats) om vi har den, annars det vi har arkiverat
        "SELECT hero_id, games, wins FROM hero_totals WHERE account_id = ? "
        "ORDER BY games DESC, wins DESC, hero_id LIMIT 3",
        (account_id,),
    ).fetchall()
    if not heroes:
        heroes = c.execute(
            "SELECT hero_id, COUNT(*) AS games, SUM(won) AS wins FROM matches "
            "WHERE account_id = ? GROUP BY hero_id ORDER BY games DESC, wins DESC, hero_id LIMIT 3",
            (account_id,),
        ).fetchall()
    return [dict(h) for h in heroes]


def all_main_hero_ids(top: int = 3) -> set[int]:
    """De `top` första mains för alla länkade medlemmar tillsammans. Profilforumet taggar bara första main (top=1)."""
    with db.connect() as c:
        accounts = [r["account_id"] for r in c.execute("SELECT account_id FROM members")]
        return {h["hero_id"] for acc in accounts for h in main_heroes(acc, c)[:top]}


def profile(account_id: int) -> dict:
    total = totals(account_id)
    with db.connect() as c:
        heroes = main_heroes(account_id, c)
        rank = c.execute("SELECT badge FROM ranks WHERE account_id = ?", (account_id,)).fetchone()
    return {"total": total, "streak": streaks(account_id)["current"], "heroes": heroes, "badge": rank["badge"] if rank else None}


def leaderboard(since: int, metric: str = "vinster", direction: str = "högst", limit: int = 10) -> list[dict]:
    min_games = MIN_GAMES_RATE if metric in RATE_METRICS else 1
    with db.connect() as c:
        rows = c.execute(
            "SELECT mem.discord_id, COUNT(*) AS games, SUM(m.won) AS wins, SUM(m.kills) AS total_kills, "
            "SUM(m.deaths) AS total_deaths, SUM(m.assists) AS total_assists "
            "FROM members mem JOIN matches m ON m.account_id = mem.account_id "
            "WHERE m.start_time >= ? GROUP BY mem.account_id HAVING COUNT(*) >= ? "
            f"ORDER BY {METRICS[metric]} {DIRECTIONS[direction]}, games DESC LIMIT ?",
            (since, min_games, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def gravediggers(since: int, limit: int = 5, min_games: int = MIN_GAMES_RATE) -> list[dict]:
    """Feeder-listan: flest deaths per match, inte totalt (totalen vinner alltid den som spelar mest).

    Kräver minst `min_games` matcher, som K/D och winrate, så att en enda dålig match inte avgör.
    """
    with db.connect() as c:
        rows = c.execute(
            "SELECT mem.discord_id, COUNT(*) AS games, SUM(m.deaths) AS total_deaths, MAX(m.deaths) AS worst, "
            "CAST(SUM(m.deaths) AS REAL) / COUNT(*) AS avg_deaths "
            "FROM members mem JOIN matches m ON m.account_id = mem.account_id "
            "WHERE m.start_time >= ? GROUP BY mem.account_id HAVING COUNT(*) >= ? "
            "ORDER BY avg_deaths DESC, games DESC LIMIT ?",
            (since, min_games, limit),
        ).fetchall()
    return [dict(r) for r in rows]


# --- socialt: vem spelar med vem ---------------------------------------------

def duo_partners(account_id: int, since: int = 0) -> list[dict]:
    """Medlemmar som spelat i samma lag som `account_id`, ur vår egen matchhistorik.

    Returnerar [{discord_id, games, wins}], flest matcher först. Kräver att `team` är känt.
    """
    with db.connect() as c:
        rows = c.execute(
            "SELECT mem.discord_id, COUNT(*) AS games, SUM(me.won) AS wins "
            "FROM matches me JOIN matches o ON o.match_id = me.match_id AND o.team = me.team "
            "AND o.account_id != me.account_id "
            "JOIN members mem ON mem.account_id = o.account_id "
            "WHERE me.account_id = ? AND me.start_time >= ? AND me.team IS NOT NULL "
            "GROUP BY o.account_id ORDER BY games DESC",
            (account_id, since),
        ).fetchall()
    return [dict(r) for r in rows]


def frequent_strangers(account_id: int, limit: int = 3) -> list[dict]:
    """Vanligaste lagkamraterna som inte är medlemmar (hela historiken, från mate-stats)."""
    with db.connect() as c:
        rows = c.execute(
            "SELECT m.mate_id, m.games, m.wins, s.name FROM mates m "
            "LEFT JOIN steam_names s ON s.account_id = m.mate_id "
            "WHERE m.account_id = ? AND m.mate_id NOT IN (SELECT account_id FROM members) "
            "ORDER BY m.games DESC LIMIT ?",
            (account_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def _stack_matches(since: int) -> list[dict]:
    """En rad per (match, lag) där minst två medlemmar spelade tillsammans, nyast först."""
    with db.connect() as c:
        rows = c.execute(
            "SELECT m.match_id, m.team, MAX(m.start_time) AS start_time, MAX(m.won) AS won, "
            "GROUP_CONCAT(mem.discord_id) AS ids "
            "FROM matches m JOIN members mem ON mem.account_id = m.account_id "
            "WHERE m.start_time >= ? AND m.team IS NOT NULL "
            "GROUP BY m.match_id, m.team HAVING COUNT(*) >= 2 ORDER BY start_time DESC",
            (since,),
        ).fetchall()
    return [
        {"discord_ids": tuple(sorted(int(i) for i in r["ids"].split(","))), "won": r["won"], "start_time": r["start_time"]}
        for r in rows
    ]


def stacks(since: int = 0, size: int | None = None) -> list[dict]:
    """Serverstackar: exakt samma uppsättning medlemmar i samma lag.

    `size` = 2 för duos, 3 för trios osv., None för alla storlekar. Returnerar
    [{discord_ids, games, wins, streak}] där streak > 0 är win streak och < 0 loss streak (nuvarande).
    """
    groups: dict[tuple, dict] = {}
    for m in _stack_matches(since):  # nyast först, så streaken räknas från senaste matchen
        ids = m["discord_ids"]
        if size and len(ids) != size:
            continue
        g = groups.setdefault(ids, {"discord_ids": ids, "games": 0, "wins": 0, "streak": 0, "_open": True})
        g["games"] += 1
        g["wins"] += m["won"]
        step = 1 if m["won"] else -1
        if g["_open"] and (g["streak"] == 0 or (g["streak"] > 0) == (step > 0)):
            g["streak"] += step
        else:
            g["_open"] = False
    for g in groups.values():
        del g["_open"]
    return sorted(groups.values(), key=lambda g: -g["games"])


def last_match_teammates(account_id: int) -> list[dict]:
    """Medlemmar i samma lag i medlemmens senaste match, med gemensam statistik över hela arkivet."""
    last = last_match(account_id)
    if not last or last.get("team") is None:
        return []
    with db.connect() as c:
        mates = c.execute(
            "SELECT mem.discord_id, mem.account_id FROM matches m JOIN members mem ON mem.account_id = m.account_id "
            "WHERE m.match_id = ? AND m.team = ? AND m.account_id != ?",
            (last["match_id"], last["team"], account_id),
        ).fetchall()
    duo = {d["discord_id"]: d for d in duo_partners(account_id)}
    return [duo[r["discord_id"]] for r in mates if r["discord_id"] in duo]


# --- utmärkelser (API:ets scoreboard) ---------------------------------------

# (API-mått, utmärkelse, format). Varje mått är ett anrop per period; håll listan kort.
AWARDS = [
    ("avg_player_damage_per_match", "Damage dealer (hero damage)", "{:.0f}"),
    ("avg_damage_taken_per_match", "Boxningssäcken (damage taken)", "{:.0f}"),
    ("avg_net_worth_per_match", "Soul-miljonären (souls)", "{:.0f}"),
    ("avg_last_hits_per_match", "Farmbonden (last hits)", "{:.1f}"),
    ("avg_assists_per_match", "Assist-kungen (assists)", "{:.1f}"),
    ("avg_boss_damage_per_match", "Spelar faktiskt objectives (objective damage)", "{:.0f}"),
    ("max_kills_per_match", "Bästa matchen (flest kills i en match)", "{:.0f}"),
    ("max_deaths_per_match", "Värsta kvällen (flest deaths i en match)", "{:.0f}"),
]
# Korta beskrivningar till veckans awards-inlägg, per mått i AWARDS.
AWARD_BLURBS = {
    "avg_player_damage_per_match": "Mest hero damage per match. Någon måste ju göra jobbet.",
    "avg_damage_taken_per_match": "Tog mest stryk per match. Tank eller bara i vägen, svårt att säga.",
    "avg_net_worth_per_match": "Flest souls per match. Köpte allt utom en vinst.",
    "avg_last_hits_per_match": "Flest last hits per match. Lanen var aldrig säker.",
    "avg_assists_per_match": "Flest assists per match. Gjorde grovjobbet, någon annan fick killen.",
    "avg_boss_damage_per_match": "Mest skada på objectives. Kom ihåg att man vinner genom att slå på byggnader.",
    "max_kills_per_match": "Flest kills i en enda match. Den matchen pratar vi fortfarande om.",
    "max_deaths_per_match": "Flest deaths i en enda match. Den matchen pratar vi helst inte om.",
}


async def refresh_scoreboards(api, account_ids: list[int]) -> None:
    """Alla utmärkelser för alla perioder (len(AWARDS) × len(PERIODS) anrop). Best effort."""
    if not account_ids:
        return
    now = int(time.time())
    for period in PERIODS:
        since = since_ts(period)
        for metric, _, _ in AWARDS:
            try:
                rows = await api.scoreboard(metric, account_ids, since, MIN_GAMES_RATE)
            except Exception:
                log.exception("Scoreboard %s/%s misslyckades", period, metric)
                continue
            with db.connect() as c:
                c.execute("DELETE FROM scoreboard WHERE period = ? AND metric = ?", (period, metric))
                c.executemany(
                    "INSERT INTO scoreboard (period, metric, account_id, value, matches, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    [(period, metric, r["account_id"], r["value"], r["matches"], now) for r in rows],
                )


def awards(period: str) -> list[dict]:
    """[{metric, title, fmt, blurb, rows: [{discord_id, value, matches}] (bäst först)}] för utmärkelser med data."""
    out = []
    with db.connect() as c:
        for metric, title, fmt in AWARDS:
            rows = c.execute(
                "SELECT mem.discord_id, s.value, s.matches, s.updated_at FROM scoreboard s "
                "JOIN members mem ON mem.account_id = s.account_id "
                "WHERE s.period = ? AND s.metric = ? ORDER BY s.value DESC",
                (period, metric),
            ).fetchall()
            if rows:
                out.append({"metric": metric, "title": title, "fmt": fmt, "blurb": AWARD_BLURBS.get(metric, ""),
                            "rows": [dict(r) for r in rows]})
    return out


# --- hjältar ------------------------------------------------------------------

def hero_board(hero_id: int, since: int = 0) -> list[dict]:
    """Medlemmar som spelat hjälten: [{discord_id, games, wins, kills, deaths, assists}], flest matcher först."""
    with db.connect() as c:
        rows = c.execute(
            "SELECT mem.discord_id, COUNT(*) AS games, SUM(m.won) AS wins, SUM(m.kills) AS kills, "
            "SUM(m.deaths) AS deaths, SUM(m.assists) AS assists, MAX(m.start_time) AS last_played "
            "FROM matches m JOIN members mem ON mem.account_id = m.account_id "
            "WHERE m.hero_id = ? AND m.start_time >= ? GROUP BY m.account_id ORDER BY games DESC, wins DESC",
            (hero_id, since),
        ).fetchall()
    return [dict(r) for r in rows]


def member_heroes(account_id: int, since: int = 0) -> list[dict]:
    """En medlems hjältar: [{hero_id, games, wins, kills, deaths, assists, last_played}], flest matcher först."""
    with db.connect() as c:
        rows = c.execute(
            "SELECT hero_id, COUNT(*) AS games, SUM(won) AS wins, SUM(kills) AS kills, SUM(deaths) AS deaths, "
            "SUM(assists) AS assists, MAX(start_time) AS last_played FROM matches "
            "WHERE account_id = ? AND start_time >= ? AND hero_id IS NOT NULL "
            "GROUP BY hero_id ORDER BY games DESC, wins DESC",
            (account_id, since),
        ).fetchall()
    return [dict(r) for r in rows]


def latest_match_id(account_id: int) -> int | None:
    with db.connect() as c:
        row = c.execute(
            "SELECT match_id FROM matches WHERE account_id = ? ORDER BY start_time DESC LIMIT 1", (account_id,)
        ).fetchone()
    return row["match_id"] if row else None


# --- streaks --------------------------------------------------------------------

def _runs(results: list[tuple[int, int]]) -> dict:
    """Streaks ur [(start_time, won)] i tidsordning.

    {current (> 0 vinster i rad, < 0 förluster i rad), longest_win, longest_loss,
     loss_from, loss_to (start_time för första och sista matchen i längsta loss streaken)}
    """
    out = {"current": 0, "longest_win": 0, "longest_loss": 0, "loss_from": None, "loss_to": None}
    run, run_start = 0, None
    for ts, won in results:
        step = 1 if won else -1
        if run == 0 or (run > 0) != (step > 0):
            run, run_start = step, ts
        else:
            run += step
        if run > out["longest_win"]:
            out["longest_win"] = run
        if -run > out["longest_loss"]:
            out["longest_loss"], out["loss_from"], out["loss_to"] = -run, run_start, ts
    out["current"] = run
    return out


def streaks(account_id: int, since: int = 0) -> dict:
    with db.connect() as c:
        rows = c.execute(
            "SELECT start_time, won FROM matches WHERE account_id = ? AND start_time >= ? ORDER BY start_time",
            (account_id, since),
        ).fetchall()
    return _runs([(r["start_time"], r["won"]) for r in rows])


def all_streaks(since: int = 0) -> list[dict]:
    """[{discord_id, account_id, **streaks}] för alla medlemmar med matcher under perioden."""
    out = []
    for m in all_members():
        s = streaks(m["account_id"], since)
        if s["longest_win"] or s["longest_loss"]:
            out.append({"discord_id": m["discord_id"], "account_id": m["account_id"], **s})
    return out


# --- veckorapport -----------------------------------------------------------------

def rank_steps(badge: int | None) -> int:
    """Badge som antal divisioner från botten (tier 1 div 1 = 1), så att klättring kan jämföras."""
    if not badge:
        return 0
    tier, sub = divmod(int(badge), 10)
    return (tier - 1) * 6 + sub


def climbers(since: int) -> list[dict]:
    """[{discord_id, old, new, steps}] för medlemmar vars rank ändrats sedan `since`, mest klättring först."""
    out = []
    with db.connect() as c:
        for m in c.execute(
            "SELECT mem.discord_id, r.account_id, r.badge FROM ranks r JOIN members mem ON mem.account_id = r.account_id"
        ).fetchall():
            before = c.execute(
                "SELECT badge FROM rank_history WHERE account_id = ? AND changed_at < ? ORDER BY changed_at DESC LIMIT 1",
                (m["account_id"], since),
            ).fetchone()
            if before is None:  # ingen känd rank före perioden: ta den första under perioden
                before = c.execute(
                    "SELECT badge FROM rank_history WHERE account_id = ? ORDER BY changed_at LIMIT 1", (m["account_id"],)
                ).fetchone()
            if before and before["badge"] != m["badge"]:
                out.append({
                    "discord_id": m["discord_id"], "old": before["badge"], "new": m["badge"],
                    "steps": rank_steps(m["badge"]) - rank_steps(before["badge"]),
                })
    return sorted(out, key=lambda r: -r["steps"])


def tragic_match(since: int) -> dict | None:
    """Periodens mest tragiska förlust: flest dödsfall, därefter färst kills."""
    with db.connect() as c:
        row = c.execute(
            "SELECT m.*, mem.discord_id FROM matches m JOIN members mem ON mem.account_id = m.account_id "
            "WHERE m.start_time >= ? AND m.won = 0 ORDER BY m.deaths DESC, m.kills ASC LIMIT 1",
            (since,),
        ).fetchone()
    return dict(row) if row else None


def federation_totals(since: int) -> dict:
    """Förbundets samlade matcher under perioden. En match med flera medlemmar i samma lag räknas en gång."""
    with db.connect() as c:
        row = c.execute(
            "SELECT COUNT(*) AS games, COALESCE(SUM(won), 0) AS wins FROM ("
            "SELECT m.match_id, m.team, MAX(m.won) AS won FROM matches m "
            "JOIN members mem ON mem.account_id = m.account_id WHERE m.start_time >= ? GROUP BY m.match_id, m.team)",
            (since,),
        ).fetchone()
    return dict(row)


def get_meta(key: str) -> str | None:
    with db.connect() as c:
        row = c.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(key: str, value: str) -> None:
    with db.connect() as c:
        c.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


# --- patchpåverkan -------------------------------------------------------------

IMPACT_WINDOW = 14 * 86400  # jämför två veckor före med två veckor efter
IMPACT_MIN_GAMES = 3         # per sida, per medlem eller (medlem, hjälte)


def _record(c, account_id: int, start: int, end: int, hero_id: int | None = None) -> dict:
    sql = "SELECT COUNT(*) AS games, COALESCE(SUM(won), 0) AS wins FROM matches WHERE account_id = ? AND start_time >= ? AND start_time < ?"
    args = [account_id, start, end]
    if hero_id is not None:
        sql += " AND hero_id = ?"
        args.append(hero_id)
    return dict(c.execute(sql, args).fetchone())


def patch_impact(published: int, now: int | None = None) -> dict:
    """Vinstprocent före och efter en patch.

    {members: [{discord_id, before, after}], heroes: [{discord_id, hero_id, before, after}]}, där before/after är
    {games, wins}. Bara poster med minst IMPACT_MIN_GAMES matcher på båda sidor tas med.
    """
    now = now or int(time.time())
    b0, b1 = published - IMPACT_WINDOW, published
    a0, a1 = published, min(published + IMPACT_WINDOW, now)
    members, heroes = [], []
    with db.connect() as c:
        for m in all_members():
            before, after = _record(c, m["account_id"], b0, b1), _record(c, m["account_id"], a0, a1)
            if before["games"] >= IMPACT_MIN_GAMES and after["games"] >= IMPACT_MIN_GAMES:
                members.append({"discord_id": m["discord_id"], "before": before, "after": after})
            hero_ids = [r["hero_id"] for r in c.execute(
                "SELECT DISTINCT hero_id FROM matches WHERE account_id = ? AND start_time >= ? AND start_time < ?",
                (m["account_id"], b0, a1),
            )]
            for hid in hero_ids:
                hb, ha = _record(c, m["account_id"], b0, b1, hid), _record(c, m["account_id"], a0, a1, hid)
                if hb["games"] >= IMPACT_MIN_GAMES and ha["games"] >= IMPACT_MIN_GAMES:
                    heroes.append({"discord_id": m["discord_id"], "hero_id": hid, "before": hb, "after": ha})
    return {"members": members, "heroes": heroes, "after_days": (a1 - a0) / 86400}


def patch_for_impact(min_age: int = 7 * 86400, max_age: int = 10 * 86400) -> dict | None:
    """Nyaste patch som är mellan en vecka och tio dagar gammal och inte fått sin påverkan publicerad."""
    now = int(time.time())
    with db.connect() as c:
        row = c.execute(
            "SELECT * FROM patches WHERE published <= ? AND published >= ? AND COALESCE(impact_posted, 0) = 0 "
            "ORDER BY published DESC LIMIT 1",
            (now - min_age, now - max_age),
        ).fetchone()
    return dict(row) if row else None


def mark_impact_posted(link: str) -> None:
    with db.connect() as c:
        c.execute("UPDATE patches SET impact_posted = 1 WHERE link = ?", (link,))


# --- kronor och bets --------------------------------------------------------

START_BALANCE = 1000
WEEKLY_ALLOWANCE = 100
MIN_STAKE = 10
HOUSE_MARGIN = 0.95          # 5 % förvaltningsavgift på oddsen
BET_EXPIRY = 24 * 3600       # ingen match inom ett dygn: insatsen betalas tillbaka
ODDS_WINDOW = 30 * 86400     # vinstprocenten som oddsen bygger på


def balance(discord_id: int) -> int:
    """Saldo; nya medlemmar får startkapitalet första gången de syns."""
    with db.connect() as c:
        c.execute("INSERT OR IGNORE INTO wallets (discord_id, balance) VALUES (?, ?)", (discord_id, START_BALANCE))
        return c.execute("SELECT balance FROM wallets WHERE discord_id = ?", (discord_id,)).fetchone()["balance"]


def credit(discord_id: int, amount: int) -> int:
    balance(discord_id)  # säkerställ plånbok
    with db.connect() as c:
        c.execute("UPDATE wallets SET balance = balance + ? WHERE discord_id = ?", (amount, discord_id))
        return c.execute("SELECT balance FROM wallets WHERE discord_id = ?", (discord_id,)).fetchone()["balance"]


def richest(limit: int = 10) -> list[dict]:
    for m in all_members():  # alla medlemmar ska synas, även de som aldrig rört sina pengar
        balance(m["discord_id"])
    with db.connect() as c:
        rows = c.execute(
            "SELECT w.discord_id, w.balance FROM wallets w JOIN members mem ON mem.discord_id = w.discord_id "
            "ORDER BY w.balance DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def pay_allowance() -> int:
    """Veckobidrag till alla länkade medlemmar. Returnerar antal mottagare."""
    members = all_members()
    for m in members:
        credit(m["discord_id"], WEEKLY_ALLOWANCE)
    return len(members)


# Över/under-marknader: linjen sätts ur medlemmens egna matcher (median, avrundad till x.5 så att det aldrig blir
# lika), och oddsen ur hur ofta medlemmen hamnat över linjen. Linjen låses när vadet läggs.
BET_MARKETS = {
    "deaths": {"column": "deaths", "default": 6.5},
    "kills": {"column": "kills", "default": 6.5},
    "length": {"column": "duration_s / 60.0", "default": 30.5},  # minuter
}
# Vad på sig själv som belönar att spela dåligt (kind, outcome): förlust, många deaths, få kills.
SELF_BET_DENIED = {
    ("win", 0): "Du kan inte betta på din egen förlust. Snyggt försök.",
    ("deaths", 1): "Du kan inte betta på att du själv dör mycket. Feeda gratis som alla andra.",
    ("kills", 0): "Du kan inte betta på att du själv får få kills. Snyggt försök.",
}


def _clamp(p: float) -> float:
    return min(max(p, 0.25), 0.75)  # ingen ska kunna få absurda odds på en enda match


def _market_sample(target_account: int, kind: str, now: int) -> list[float]:
    """Värdena linjen och oddsen bygger på: senaste 30 dagarna, eller hela arkivet om det är för lite."""
    column = BET_MARKETS[kind]["column"]
    where = "account_id = ? AND duration_s > 0" if kind == "length" else "account_id = ?"
    with db.connect() as c:
        for since in (now - ODDS_WINDOW, 0):
            values = [r[0] for r in c.execute(
                f"SELECT {column} FROM matches WHERE {where} AND start_time >= ?", (target_account, since)
            )]
            if len(values) >= MIN_GAMES_RATE:
                return values
    return []


def bet_line(target_account: int, kind: str, now: int | None = None) -> float | None:
    """Över/under-linjen för en marknad, eller None för vinst/förlust."""
    if kind == "win":
        return None
    values = sorted(_market_sample(target_account, kind, now or int(time.time())))
    if not values:
        return BET_MARKETS[kind]["default"]
    mid = len(values) // 2
    median = values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2
    return math.floor(median) + 0.5


def odds_for(target_account: int, outcome: int, now: int | None = None, kind: str = "win") -> float:
    """Odds på vinst (1) eller förlust (0), eller över (1) eller under (0) linjen för en över/under-marknad."""
    now = now or int(time.time())
    if kind == "win":
        t = totals(target_account, now - ODDS_WINDOW)
        p_yes = t["wins"] / t["games"] if t["games"] >= MIN_GAMES_RATE else 0.5
    else:
        values = _market_sample(target_account, kind, now)
        line = bet_line(target_account, kind, now)
        p_yes = sum(v > line for v in values) / len(values) if values else 0.5
    return round(HOUSE_MARGIN / _clamp(p_yes if outcome else 1 - p_yes), 2)


def bet_text(kind: str, outcome: int, line: float | None) -> str:
    """Vad vadet gäller, i löptext: "vinst", "över 6.5 deaths", "kort match (under 30.5 min)"."""
    if kind == "win" or kind is None:
        return "vinst" if outcome else "förlust"
    side = "över" if outcome else "under"
    if kind == "length":
        return f"{'lång' if outcome else 'kort'} match ({side} {line:g} min)"
    return f"{side} {line:g} {kind}"


def bet_result(bet: dict, match: dict) -> bool | None:
    """Vann vadet på matchen? None när matchen saknar värdet (matchlängd 0), då betalas insatsen tillbaka."""
    kind = bet.get("kind") or "win"
    if kind == "win":
        return int(match["won"]) == bet["outcome"]
    if kind == "length":
        if not match["duration_s"]:
            return None
        value = match["duration_s"] / 60
    else:
        value = match[kind]
    return (value > bet["line"]) == bool(bet["outcome"])


class BetError(ValueError):
    """Ogiltigt vad. Meddelandet visas för användaren."""


def place_bet(bettor_id: int, target_id: int, outcome: int, stake: int, now: int | None = None,
              kind: str = "win") -> dict:
    now = now or int(time.time())
    target_account = get_account(target_id)
    if not target_account:
        raise BetError("Den personen har inte länkat något konto, så det finns inget att betta på.")
    if bettor_id == target_id and (kind, outcome) in SELF_BET_DENIED:
        raise BetError(SELF_BET_DENIED[(kind, outcome)])
    if stake < MIN_STAKE:
        raise BetError(f"Minsta insats är {MIN_STAKE} kronor.")
    line = bet_line(target_account, kind, now)
    odds = odds_for(target_account, outcome, now, kind)
    with db.connect() as c:
        c.execute("INSERT OR IGNORE INTO wallets (discord_id, balance) VALUES (?, ?)", (bettor_id, START_BALANCE))
        if c.execute(
            "SELECT 1 FROM bets WHERE bettor_id = ? AND target_id = ? AND kind = ? AND status = 'open'",
            (bettor_id, target_id, kind),
        ).fetchone():
            raise BetError("Du har redan ett öppet bet av den sorten på den personen. Vänta tills det är avgjort.")
        # Villkorad debitering: saldot kan inte bli negativt ens om två vad läggs samtidigt.
        cur = c.execute(
            "UPDATE wallets SET balance = balance - ? WHERE discord_id = ? AND balance >= ?", (stake, bettor_id, stake)
        )
        if cur.rowcount == 0:
            have = c.execute("SELECT balance FROM wallets WHERE discord_id = ?", (bettor_id,)).fetchone()["balance"]
            raise BetError(f"Du har inte råd. Du har {have} kronor.")
        bet_id = c.execute(
            "INSERT INTO bets (bettor_id, target_id, outcome, stake, odds, placed_at, kind, line) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bettor_id, target_id, outcome, stake, odds, now, kind, line),
        ).lastrowid
    return {"id": bet_id, "odds": odds, "line": line, "payout": round(stake * odds), "balance": balance(bettor_id)}


def bet_menu(target_account: int, now: int | None = None) -> list[dict]:
    """Alla marknader för en medlem just nu: [{kind, line, yes, no}] med odds för vinst/över och förlust/under."""
    now = now or int(time.time())
    return [
        {"kind": kind, "line": bet_line(target_account, kind, now),
         "yes": odds_for(target_account, 1, now, kind), "no": odds_for(target_account, 0, now, kind)}
        for kind in ("win", *BET_MARKETS)
    ]


def open_bets() -> list[dict]:
    with db.connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM bets WHERE status = 'open' ORDER BY placed_at").fetchall()]


def settle_bets(now: int | None = None) -> list[dict]:
    """Avgör öppna vad mot den första matchen som startade efter vadet. Returnerar avgjorda vad.

    En match som redan pågick när vadet lades räknas inte (start_time < placed_at).
    """
    now = now or int(time.time())
    settled = []
    for bet in open_bets():
        account = get_account(bet["target_id"])
        with db.connect() as c:
            match = c.execute(
                "SELECT match_id, won, kills, deaths, assists, hero_id, duration_s FROM matches "
                "WHERE account_id = ? AND start_time >= ? ORDER BY start_time LIMIT 1",
                (account, bet["placed_at"]),
            ).fetchone() if account else None
            result = bet_result(bet, match) if match else None
            if result is not None:
                status = "won" if result else "lost"
                payout = round(bet["stake"] * bet["odds"]) if result else 0
            elif match or now - bet["placed_at"] >= BET_EXPIRY or not account:
                status, payout = "refunded", bet["stake"]
            else:
                continue
            # status = 'open' i villkoret: ett vad avgörs bara en gång även om två jobb kör samtidigt
            cur = c.execute(
                "UPDATE bets SET status = ?, match_id = ?, settled_at = ? WHERE id = ? AND status = 'open'",
                (status, match["match_id"] if match else None, now, bet["id"]),
            )
            if cur.rowcount == 0:
                continue
        if payout:
            credit(bet["bettor_id"], payout)
        settled.append({**bet, "status": status, "payout": payout, "match": dict(match) if match else None})
    return settled


# --- veckans utmaningar ------------------------------------------------------------

def _wins_on_new_hero(c, acc, since, until):
    row = c.execute(
        "SELECT MAX(w) FROM (SELECT SUM(won) AS w FROM matches WHERE account_id = ? AND start_time >= ? "
        "AND start_time < ? AND hero_id NOT IN (SELECT hero_id FROM matches WHERE account_id = ? AND start_time < ? "
        "AND hero_id IS NOT NULL) GROUP BY hero_id)",
        (acc, since, until, acc, since),
    ).fetchone()
    return row[0] or 0


def _stack_games(c, acc, since, until):
    return c.execute(
        "SELECT COUNT(DISTINCT me.match_id) FROM matches me JOIN matches o ON o.match_id = me.match_id "
        "AND o.team = me.team AND o.account_id != me.account_id JOIN members mem ON mem.account_id = o.account_id "
        "WHERE me.account_id = ? AND me.start_time >= ? AND me.start_time < ?",
        (acc, since, until),
    ).fetchone()[0]


def _deathless_wins(c, acc, since, until):
    return c.execute(
        "SELECT COUNT(*) FROM matches WHERE account_id = ? AND start_time >= ? AND start_time < ? AND won = 1 AND deaths = 0",
        (acc, since, until),
    ).fetchone()[0]


def _win_run(c, acc, since, until):
    rows = c.execute(
        "SELECT start_time, won FROM matches WHERE account_id = ? AND start_time >= ? AND start_time < ? ORDER BY start_time",
        (acc, since, until),
    ).fetchall()
    return _runs([(r[0], r[1]) for r in rows])["longest_win"]


def _max_kills(c, acc, since, until):
    return c.execute(
        "SELECT COALESCE(MAX(kills), 0) FROM matches WHERE account_id = ? AND start_time >= ? AND start_time < ?",
        (acc, since, until),
    ).fetchone()[0]


def _distinct_hero_wins(c, acc, since, until):
    return c.execute(
        "SELECT COUNT(DISTINCT hero_id) FROM matches WHERE account_id = ? AND start_time >= ? AND start_time < ? AND won = 1",
        (acc, since, until),
    ).fetchone()[0]


def _games(c, acc, since, until):
    return c.execute(
        "SELECT COUNT(*) FROM matches WHERE account_id = ? AND start_time >= ? AND start_time < ?", (acc, since, until)
    ).fetchone()[0]


# id: (text, mål, belöning, mätfunktion). Varje vecka dras CHALLENGES_PER_WEEK av dem.
CHALLENGES = {
    "ny_hjalte": ("Vinn 3 matcher med en hjälte du aldrig spelat före veckan", 3, 400, _wins_on_new_hero),
    "stack": ("Spela 5 matcher i samma lag som någon annan från servern", 5, 200, _stack_games),
    "felfri": ("Vinn en match utan att dö", 1, 400, _deathless_wins),
    "svit": ("Vinn 3 matcher i rad", 3, 300, _win_run),  # id:t är sparat i challenge_done: byt inte namn
    "kills": ("Gör minst 15 kills i en och samma match", 15, 250, _max_kills),
    "mangsidig": ("Vinn med 3 olika hjältar", 3, 250, _distinct_hero_wins),
    "flit": ("Spela 15 matcher", 15, 150, _games),
}
CHALLENGES_PER_WEEK = 3


def week_challenges(week: str) -> list[str]:
    """Veckans utmaningar, samma för alla och samma vid varje omstart (seedat på veckan)."""
    import random
    return sorted(random.Random(week).sample(sorted(CHALLENGES), CHALLENGES_PER_WEEK))


def challenge_progress(week: str, since: int, until: int) -> list[dict]:
    """[{challenge, text, goal, reward, members: [{discord_id, progress, done, claimed}]}]."""
    out = []
    with db.connect() as c:
        claimed = {(r["challenge"], r["discord_id"]) for r in c.execute(
            "SELECT challenge, discord_id FROM challenge_done WHERE week = ?", (week,)
        )}
        for cid in week_challenges(week):
            text, goal, reward, measure = CHALLENGES[cid]
            rows = []
            for m in all_members():
                progress = measure(c, m["account_id"], since, until)
                rows.append({
                    "discord_id": m["discord_id"], "progress": progress, "done": progress >= goal,
                    "claimed": (cid, m["discord_id"]) in claimed,
                })
            rows.sort(key=lambda r: -r["progress"])
            out.append({"challenge": cid, "text": text, "goal": goal, "reward": reward, "members": rows})
    return out


def award_challenges(week: str, since: int, until: int) -> list[dict]:
    """Belönar nyss klarade utmaningar (en gång per vecka, utmaning och medlem). Returnerar nya."""
    awarded = []
    now = int(time.time())
    for ch in challenge_progress(week, since, until):
        for m in ch["members"]:
            if not m["done"] or m["claimed"]:
                continue
            with db.connect() as c:
                new = c.execute(
                    "INSERT OR IGNORE INTO challenge_done (week, challenge, discord_id, done_at) VALUES (?, ?, ?, ?)",
                    (week, ch["challenge"], m["discord_id"], now),
                ).rowcount
            if new:
                credit(m["discord_id"], ch["reward"])
                awarded.append({"discord_id": m["discord_id"], "text": ch["text"], "reward": ch["reward"]})
    return awarded


# --- prestationsroller ---------------------------------------------------------------

ACHIEVEMENT_ROLES = ["Veckans MVP", "Feeder", "Unstoppable", "Tiltad"]
# Tidigare namn (2026-12-05): finns rollen kvar i Discord byts namnet, och gamla innehavare följer med.
LEGACY_ROLE_NAMES = {"Feeder": "Gravgrävare", "Unstoppable": "Obesegrad", "Tiltad": "Förlustombud"}
UNBEATEN_STREAK = 5   # vinster i rad under veckan för Unstoppable
LOSS_ROLE_STREAK = 3  # förluster i rad under veckan för Tiltad


def achievement_results(since: int) -> dict[str, dict | None]:
    """{rollnamn: {discord_id, reason} eller None} för perioden. `reason` är en kort mening om varför."""
    results: dict[str, dict | None] = dict.fromkeys(ACHIEVEMENT_ROLES)
    mvp = leaderboard(since, "kd", "högst", limit=1)
    if mvp:
        r = mvp[0]
        kd = r["total_kills"] / max(r["total_deaths"], 1)
        results["Veckans MVP"] = {"discord_id": r["discord_id"],
                                  "reason": f"bäst K/D, {kd:.2f} på {r['games']} matcher"}
    graves = gravediggers(since, limit=1)
    if graves:
        g = graves[0]
        results["Feeder"] = {"discord_id": g["discord_id"],
                             "reason": f"flest deaths per match, {g['avg_deaths']:.1f} i snitt på {g['games']} matcher"}
    runs = all_streaks(since)
    best = max(runs, key=lambda r: r["longest_win"], default=None)
    if best and best["longest_win"] >= UNBEATEN_STREAK:
        results["Unstoppable"] = {"discord_id": best["discord_id"], "reason": f"{best['longest_win']} vinster i rad"}
    worst = max(runs, key=lambda r: r["longest_loss"], default=None)
    if worst and worst["longest_loss"] >= LOSS_ROLE_STREAK:
        results["Tiltad"] = {"discord_id": worst["discord_id"], "reason": f"{worst['longest_loss']} förluster i rad"}
    return results


def achievement_winners(since: int) -> dict[str, int | None]:
    """{rollnamn: discord_id eller None} för perioden."""
    return {name: r["discord_id"] if r else None for name, r in achievement_results(since).items()}


def _role_names(role: str) -> tuple[str, ...]:
    return (role, LEGACY_ROLE_NAMES[role]) if role in LEGACY_ROLE_NAMES else (role,)


def role_holders(role: str) -> list[int]:
    """Innehavare, även de som sparades under rollens tidigare namn."""
    names = _role_names(role)
    with db.connect() as c:
        return [r["discord_id"] for r in c.execute(
            f"SELECT DISTINCT discord_id FROM role_holders WHERE role IN ({','.join('?' * len(names))})", names
        )]


def set_role_holder(role: str, discord_id: int | None) -> None:
    names = _role_names(role)
    with db.connect() as c:
        c.execute(f"DELETE FROM role_holders WHERE role IN ({','.join('?' * len(names))})", names)
        if discord_id:
            c.execute("INSERT INTO role_holders (role, discord_id) VALUES (?, ?)", (role, discord_id))


# --- live: matchflöde och rankförändringar -----------------------------------

FEED_MAX_AGE = 3 * 3600  # äldre matcher postas inte (skyddar mot flod vid första start och nya medlemmar)


def unposted_matches(max_age: int = FEED_MAX_AGE) -> list[dict]:
    """Avslutade matcher med medlemmar som inte postats, äldst först. En rad per (match, lag).

    [{match_id, team, start_time, duration_s, won, match_mode, players: [{discord_id, account_id, hero_id, ...}]}]
    """
    cutoff = int(time.time()) - max_age
    with db.connect() as c:
        rows = c.execute(
            "SELECT m.*, mem.discord_id FROM matches m JOIN members mem ON mem.account_id = m.account_id "
            "LEFT JOIN match_feed f ON f.match_id = m.match_id AND f.team = m.team "
            "WHERE m.team IS NOT NULL AND m.start_time + m.duration_s >= ? AND f.match_id IS NULL "
            "ORDER BY m.start_time, m.match_id",
            (cutoff,),
        ).fetchall()
    groups: dict[tuple, dict] = {}
    for r in rows:
        g = groups.setdefault((r["match_id"], r["team"]), {
            "match_id": r["match_id"], "team": r["team"], "start_time": r["start_time"],
            "duration_s": r["duration_s"], "won": r["won"], "match_mode": r["match_mode"], "players": [],
        })
        g["players"].append({
            k: r[k] for k in ("discord_id", "account_id", "hero_id", "kills", "deaths", "assists", "net_worth")
        })
    return list(groups.values())


def mark_match_posted(match_id: int, team: int) -> None:
    with db.connect() as c:
        c.execute(
            "INSERT OR IGNORE INTO match_feed (match_id, team, posted_at) VALUES (?, ?, ?)",
            (match_id, team, int(time.time())),
        )


def rank_changes() -> list[dict]:
    """Medlemmar vars badge skiljer sig från den senast annonserade: [{discord_id, account_id, old, new}].

    Första gången en medlem syns sätts baslinjen tyst (ingen annons), så att en omstart inte annonserar alla.
    """
    with db.connect() as c:
        c.execute("UPDATE ranks SET announced_badge = badge WHERE announced_badge IS NULL")
        rows = c.execute(
            "SELECT mem.discord_id, r.account_id, r.announced_badge AS old, r.badge AS new "
            "FROM ranks r JOIN members mem ON mem.account_id = r.account_id WHERE r.badge != r.announced_badge"
        ).fetchall()
    return [dict(r) for r in rows]


def mark_rank_announced(account_id: int, badge: int) -> None:
    with db.connect() as c:
        c.execute("UPDATE ranks SET announced_badge = ? WHERE account_id = ?", (badge, account_id))


def last_played() -> list[dict]:
    """Senaste avslutade match per medlem: [{discord_id, ended_at, hero_id, won}], senast först."""
    with db.connect() as c:
        rows = c.execute(
            "SELECT mem.discord_id, m.start_time + m.duration_s AS ended_at, m.hero_id, m.won "
            "FROM members mem JOIN matches m ON m.account_id = mem.account_id "
            "WHERE m.start_time = (SELECT MAX(start_time) FROM matches WHERE account_id = mem.account_id) "
            "ORDER BY ended_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def last_match(account_id: int) -> dict | None:
    with db.connect() as c:
        row = c.execute(
            "SELECT * FROM matches WHERE account_id = ? ORDER BY start_time DESC LIMIT 1", (account_id,)
        ).fetchone()
    return dict(row) if row else None


# --- patchnoter --------------------------------------------------------------

async def refresh_patches(api) -> list[str]:
    """Sparar patcharna. Returnerar länkar till opublicerade patchar, äldst först.

    Första gången (tom tabell) markeras allt utom den nyaste som publicerat, så att kanalen
    inte översvämmas av ett års patchhistorik.
    """
    patches = await api.patches()
    if not patches:
        return []
    with db.connect() as c:
        first_run = c.execute("SELECT COUNT(*) FROM patches").fetchone()[0] == 0
        c.executemany(
            "INSERT INTO patches (link, title, published, body, posted) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(link) DO UPDATE SET title = excluded.title, body = excluded.body",
            [(p["link"], p["title"], p["published"], p["body"], int(first_run and i > 0)) for i, p in enumerate(patches)],
        )
        rows = c.execute("SELECT link FROM patches WHERE posted = 0 ORDER BY published").fetchall()
    return [r["link"] for r in rows]


def get_patch(link: str | None = None) -> dict | None:
    """En patch via länk, eller den nyaste om länk saknas."""
    with db.connect() as c:
        if link:
            row = c.execute("SELECT * FROM patches WHERE link = ?", (link,)).fetchone()
        else:
            row = c.execute("SELECT * FROM patches ORDER BY published DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def search_patches(text: str = "", limit: int = 25) -> list[dict]:
    with db.connect() as c:
        rows = c.execute(
            "SELECT link, title, published FROM patches WHERE title LIKE ? ORDER BY published DESC LIMIT ?",
            (f"%{text}%", limit),
        ).fetchall()
    return [dict(r) for r in rows]


def mark_patch_posted(link: str, thread_id: int | None) -> None:
    with db.connect() as c:
        c.execute("UPDATE patches SET posted = 1, thread_id = ? WHERE link = ?", (thread_id, link))


# --- profilinlägg i Discord ---------------------------------------------------

def get_profile_post(discord_id: int) -> dict | None:
    with db.connect() as c:
        row = c.execute("SELECT thread_id, state FROM profiles WHERE discord_id = ?", (discord_id,)).fetchone()
    return dict(row) if row else None


def set_profile_post(discord_id: int, thread_id: int | None, state: str) -> None:
    with db.connect() as c:
        c.execute(
            "INSERT INTO profiles (discord_id, thread_id, state) VALUES (?, ?, ?) "
            "ON CONFLICT(discord_id) DO UPDATE SET "
            "thread_id = COALESCE(excluded.thread_id, profiles.thread_id), state = excluded.state",
            (discord_id, thread_id, state),
        )


# --- hemsidan ------------------------------------------------------------------
# Allt här filtrerar på members.public_stats = 1 i SQL. Offentligt är standard, men den som valt privat med
# /synlighet får aldrig synas. Hemsidan får inte anropa något annat i modulen som listar medlemmar
# (all_members, leaderboard, stacks ...), eftersom de inte tar hänsyn till valet.

HERO_CATALOG_MAX_AGE = 24 * 3600


async def refresh_heroes(api, force: bool = False) -> None:
    """Sparar hjältekatalogen (namn, bild, färg) högst en gång per dygn. Best effort."""
    fetched = get_meta("heroes_fetched_at")
    if not force and fetched and int(time.time()) - int(fetched) < HERO_CATALOG_MAX_AGE:
        return
    try:
        heroes = await api.hero_catalog()
    except Exception:
        log.exception("Hjältekatalogen misslyckades")
        return
    if not heroes:
        return
    with db.connect() as c:
        c.executemany(
            "INSERT INTO heroes (hero_id, name, image, color) VALUES (:hero_id, :name, :image, :color) "
            "ON CONFLICT(hero_id) DO UPDATE SET name = excluded.name, image = excluded.image, color = excluded.color",
            heroes,
        )
    set_meta("heroes_fetched_at", str(int(time.time())))


async def refresh_items(api, force: bool = False) -> None:
    """Sparar item-katalogen högst en gång per dygn. Best effort."""
    fetched = get_meta("items_fetched_at")
    if not force and fetched and int(time.time()) - int(fetched) < HERO_CATALOG_MAX_AGE:
        return
    try:
        items = await api.item_catalog()
    except Exception:
        log.exception("Item-katalogen misslyckades")
        return
    if not items:
        return
    with db.connect() as c:
        c.executemany(
            "INSERT INTO items (item_id, name, tier, slot, cost, image) VALUES (:item_id, :name, :tier, :slot, :cost, :image) "
            "ON CONFLICT(item_id) DO UPDATE SET name = excluded.name, tier = excluded.tier, slot = excluded.slot, "
            "cost = excluded.cost, image = excluded.image",
            items,
        )
    set_meta("items_fetched_at", str(int(time.time())))


def item_catalog() -> dict[int, dict]:
    """{item_id: {name, tier, slot, cost, image}} ur databasen."""
    with db.connect() as c:
        return {r["item_id"]: dict(r) for r in c.execute("SELECT * FROM items")}


def hero_catalog() -> dict[int, dict]:
    """{hero_id: {name, image, color}} ur databasen."""
    with db.connect() as c:
        return {r["hero_id"]: dict(r) for r in c.execute("SELECT hero_id, name, image, color FROM heroes")}


def set_display_name(discord_id: int, name: str) -> None:
    with db.connect() as c:
        c.execute(
            "UPDATE members SET display_name = ? WHERE discord_id = ? AND display_name IS NOT ?",
            (name[:64], discord_id, name[:64]),
        )


def site_members(since: int = 0) -> list[dict]:
    """Offentliga medlemmar med summerad statistik för perioden, flest matcher först.

    [{account_id, name, badge, games, wins, kills, deaths, assists, last_played}]
    """
    with db.connect() as c:
        rows = c.execute(
            "SELECT mem.account_id, mem.display_name AS name, r.badge, COUNT(m.match_id) AS games, "
            "COALESCE(SUM(m.won), 0) AS wins, COALESCE(SUM(m.kills), 0) AS kills, "
            "COALESCE(SUM(m.deaths), 0) AS deaths, COALESCE(SUM(m.assists), 0) AS assists, "
            "MAX(m.start_time + m.duration_s) AS last_played "
            "FROM members mem LEFT JOIN ranks r ON r.account_id = mem.account_id "
            "LEFT JOIN matches m ON m.account_id = mem.account_id AND m.start_time >= ? "
            "WHERE mem.public_stats = 1 GROUP BY mem.account_id ORDER BY games DESC, wins DESC",
            (since,),
        ).fetchall()
    return [dict(r) for r in rows]


def site_recent_matches(limit: int = 8, offset: int = 0) -> list[dict]:
    """Senaste matcherna med offentliga medlemmar, en rad per (match, lag): stackar blir en rad.

    [{match_id, start_time, duration_s, match_mode, won, players: [{account_id, name, hero_id, kills, deaths,
    assists, net_worth}]}], nyast först. Medlemmar i samma match men olika lag (mot varandra) blir två rader.
    """
    with db.connect() as c:
        rows = c.execute(
            "SELECT m.match_id, COALESCE(m.team, -1) AS team, m.start_time, m.duration_s, m.match_mode, m.won, "
            "m.account_id, mem.display_name AS name, m.hero_id, m.kills, m.deaths, m.assists, m.net_worth "
            "FROM matches m JOIN members mem ON mem.account_id = m.account_id AND mem.public_stats = 1 "
            "WHERE (m.match_id, COALESCE(m.team, -1)) IN ("
            "  SELECT m2.match_id, COALESCE(m2.team, -1) FROM matches m2 "
            "  JOIN members mem2 ON mem2.account_id = m2.account_id AND mem2.public_stats = 1 "
            "  GROUP BY m2.match_id, COALESCE(m2.team, -1) ORDER BY MAX(m2.start_time) DESC, m2.match_id DESC, "
            "  COALESCE(m2.team, -1) LIMIT ? OFFSET ?"
            ") ORDER BY m.start_time DESC, m.match_id DESC, team, m.kills DESC",
            (limit, offset),
        ).fetchall()
    out, index = [], {}
    for r in rows:
        key = (r["match_id"], r["team"])
        if key not in index:
            index[key] = len(out)
            out.append({k: r[k] for k in ("match_id", "start_time", "duration_s", "match_mode", "won")} | {"players": []})
        out[index[key]]["players"].append(
            {k: r[k] for k in ("account_id", "name", "hero_id", "kills", "deaths", "assists", "net_worth")}
        )
    return out


def site_heroes(since: int = 0) -> list[dict]:
    """Heroes som offentliga medlemmar spelat under perioden: [{hero_id, games, wins, kills, deaths, assists,
    players}], flest matcher först."""
    with db.connect() as c:
        rows = c.execute(
            "SELECT m.hero_id, COUNT(*) AS games, SUM(m.won) AS wins, SUM(m.kills) AS kills, SUM(m.deaths) AS deaths, "
            "SUM(m.assists) AS assists, COUNT(DISTINCT m.account_id) AS players "
            "FROM matches m JOIN members mem ON mem.account_id = m.account_id AND mem.public_stats = 1 "
            "WHERE m.start_time >= ? AND m.hero_id IS NOT NULL GROUP BY m.hero_id ORDER BY games DESC, wins DESC",
            (since,),
        ).fetchall()
    return [dict(r) for r in rows]


def site_hero(hero_id: int, since: int = 0, recent: int = 15) -> dict:
    """En heros sida: offentliga medlemmar som spelat den (flest matcher först) och de senaste matcherna med den.

    {players: [{account_id, name, games, wins, kills, deaths, assists, last_played}],
     recent: [{match_id, start_time, duration_s, match_mode, won, account_id, name, kills, deaths, assists}]}
    """
    with db.connect() as c:
        players = c.execute(
            "SELECT mem.account_id, mem.display_name AS name, COUNT(*) AS games, SUM(m.won) AS wins, "
            "SUM(m.kills) AS kills, SUM(m.deaths) AS deaths, SUM(m.assists) AS assists, "
            "MAX(m.start_time + m.duration_s) AS last_played "
            "FROM matches m JOIN members mem ON mem.account_id = m.account_id AND mem.public_stats = 1 "
            "WHERE m.hero_id = ? AND m.start_time >= ? GROUP BY m.account_id ORDER BY games DESC, wins DESC",
            (hero_id, since),
        ).fetchall()
        matches = c.execute(
            "SELECT m.match_id, m.start_time, m.duration_s, m.match_mode, m.won, m.account_id, "
            "mem.display_name AS name, m.kills, m.deaths, m.assists "
            "FROM matches m JOIN members mem ON mem.account_id = m.account_id AND mem.public_stats = 1 "
            "WHERE m.hero_id = ? AND m.start_time >= ? ORDER BY m.start_time DESC, m.match_id DESC LIMIT ?",
            (hero_id, since, recent),
        ).fetchall()
    return {"players": [dict(r) for r in players], "recent": [dict(r) for r in matches]}


def site_member(account_id: int) -> dict | None:
    """En offentlig medlems akt, eller None om medlemmen inte finns eller valt privat."""
    with db.connect() as c:
        row = c.execute(
            "SELECT account_id, display_name AS name, linked_at FROM members WHERE account_id = ? AND public_stats = 1",
            (account_id,),
        ).fetchone()
        if not row:
            return None
        recent = c.execute(
            "SELECT match_id, start_time, duration_s, hero_id, kills, deaths, assists, won, net_worth, match_mode "
            "FROM matches WHERE account_id = ? ORDER BY start_time DESC LIMIT 20",
            (account_id,),
        ).fetchall()
        partners = c.execute(  # bara lagkamrater som också är offentliga
            "SELECT mem.account_id, mem.display_name AS name, COUNT(*) AS games, SUM(me.won) AS wins "
            "FROM matches me JOIN matches o ON o.match_id = me.match_id AND o.team = me.team "
            "AND o.account_id != me.account_id "
            "JOIN members mem ON mem.account_id = o.account_id AND mem.public_stats = 1 "
            "WHERE me.account_id = ? AND me.team IS NOT NULL GROUP BY o.account_id ORDER BY games DESC",
            (account_id,),
        ).fetchall()
    p = profile(account_id)
    return {
        **dict(row), "badge": p["badge"], "total": p["total"], "week": totals(account_id, since_ts("vecka")),
        "streaks": streaks(account_id), "heroes": member_heroes(account_id),
        "recent": [dict(r) for r in recent], "partners": [dict(r) for r in partners],
    }


def site_match(match_id: int) -> dict | None:
    """Vad hemsidan vet om en match utan API:et, eller None om ingen offentlig medlem spelade den.

    Kravet på en offentlig medlem gör att matchsidan inte kan användas för att slå upp godtyckliga matcher.
    {match_id, start_time, duration_s, match_mode, public: {account_id: {name, team, won, ...}}, cached: dict | None}
    """
    with db.connect() as c:
        rows = c.execute(
            "SELECT m.*, mem.display_name AS name FROM matches m JOIN members mem ON mem.account_id = m.account_id "
            "WHERE m.match_id = ? AND mem.public_stats = 1",
            (match_id,),
        ).fetchall()
        if not rows:
            return None
        cached = c.execute("SELECT data FROM match_cache WHERE match_id = ?", (match_id,)).fetchone()
    first = rows[0]
    return {
        "match_id": match_id, "start_time": first["start_time"], "duration_s": first["duration_s"],
        "match_mode": first["match_mode"],
        "public": {r["account_id"]: dict(r) for r in rows},
        "cached": json.loads(cached["data"]) if cached else None,
    }


def cache_match(match_id: int, data: dict) -> None:
    with db.connect() as c:
        c.execute(
            "INSERT OR REPLACE INTO match_cache (match_id, data, fetched_at) VALUES (?, ?, ?)",
            (match_id, json.dumps(data, separators=(",", ":")), int(time.time())),
        )
        c.executemany(
            "INSERT OR IGNORE INTO match_players (match_id, account_id) VALUES (?, ?)",
            [(match_id, p["account_id"]) for p in data.get("players", []) if p.get("account_id")],
        )


# --- spelaruppslag: vem som helst, även motståndare -------------------------------
#
# Ägarens beslut 2026-12-05: andra spelare (motståndare, lagkamrater utanför servern) visas med Steam-namn och egen
# sida, både på hemsidan och i Discord. Undantag: medlemmar som valt privat med /synlighet syns aldrig på hemsidan.
# Hemsidan har bara sidor för spelare som dykt upp i en match den visat, så den blir ingen allmän uppslagstjänst.

PLAYER_CACHE_TTL = 3600   # sekunder: matchhistorik, rank och namn för en spelare hämtas högst en gång i timmen
PLAYER_FIELDS = ("match_id", "start_time", "hero_id", "team", "kills", "deaths", "assists", "won", "duration_s",
                 "match_mode")


def private_member_accounts() -> set[int]:
    """Medlemmar som valt privat: de visas aldrig på hemsidan, inte heller som motståndare."""
    with db.connect() as c:
        return {r["account_id"] for r in c.execute("SELECT account_id FROM members WHERE public_stats = 0")}


def public_member_names() -> dict[int, str]:
    """{account_id: visningsnamn} för offentliga medlemmar."""
    with db.connect() as c:
        return {
            r["account_id"]: r["display_name"] or "Namnlös spelare"
            for r in c.execute("SELECT account_id, display_name FROM members WHERE public_stats = 1")
        }


def steam_name_map(account_ids) -> dict[int, str]:
    ids = list(account_ids)
    if not ids:
        return {}
    with db.connect() as c:
        rows = c.execute(
            f"SELECT account_id, name FROM steam_names WHERE account_id IN ({','.join('?' * len(ids))})", ids
        ).fetchall()
    return {r["account_id"]: r["name"] for r in rows}


def save_steam_names(names: dict[int, str]) -> None:
    now = int(time.time())
    with db.connect() as c:
        c.executemany(
            "INSERT OR REPLACE INTO steam_names (account_id, name, updated_at) VALUES (?, ?, ?)",
            [(acc, name, now) for acc, name in names.items()],
        )


def site_player_allowed(account_id: int) -> bool:
    """Har spelaren varit med i en match med en offentlig medlem (sedd på hemsidan eller i match_roster)?"""
    if account_id in private_member_accounts():
        return False
    with db.connect() as c:
        for table in ("match_players", "match_roster"):
            if c.execute(
                f"SELECT 1 FROM {table} mp JOIN matches m ON m.match_id = mp.match_id "
                "JOIN members mem ON mem.account_id = m.account_id AND mem.public_stats = 1 "
                "WHERE mp.account_id = ? LIMIT 1",
                (account_id,),
            ).fetchone():
                return True
    return False


# --- nemesis och favoritoffer ---------------------------------------------------

NEMESIS_MIN_GAMES = 2       # spelare möts sällan: 4 av 1273 motståndare hade mötts två gånger 2026-12-05
HERO_NEMESIS_MIN_GAMES = 5  # heroes möts hela tiden: alla 44 hade minst tio möten 2026-12-05
HERO_MATCHUP_MIN_GAMES = 3  # matchups för en enda hero: 30 matcher ger bara ~5 möten per motståndarhero
ROSTER_RETRY_AGE = 2 * 86400  # matcher API:et inte hade: försök igen så här länge efter matchstart
ROSTER_RETRY_EVERY = 3600
ROSTERS_PER_RUN = 150         # backfill i omgångar: ~150 MB kvot per körning som mest


async def refresh_rosters(api, limit: int = ROSTERS_PER_RUN, now: int | None = None) -> int:
    """Hämtar alla tolv spelare för medlemmarnas matcher som saknar dem, nyast först. Returnerar antal sparade.

    Matcher som API:et inte har än försöks igen i ROSTER_RETRY_AGE. Steam-namn för nya spelare hämtas också,
    så att hemsidan och /nemesis inte behöver fråga API:et.
    """
    from deadlock_api import ROSTER_BATCH

    now = now or int(time.time())
    with db.connect() as c:
        ids = [r["match_id"] for r in c.execute(
            "SELECT m.match_id, MAX(m.start_time) AS start FROM matches m "
            "LEFT JOIN roster_fetched rf ON rf.match_id = m.match_id "
            "WHERE rf.match_id IS NULL OR (rf.found = 0 AND m.start_time > ? AND rf.fetched_at < ?) "
            "GROUP BY m.match_id ORDER BY start DESC LIMIT ?",
            (now - ROSTER_RETRY_AGE, now - ROSTER_RETRY_EVERY, limit),
        )]
    saved, new_players = 0, set()
    for i in range(0, len(ids), ROSTER_BATCH):
        batch = ids[i:i + ROSTER_BATCH]
        try:
            rosters = await api.match_rosters(batch)
        except Exception:
            log.exception("Matchernas spelare kunde inte hämtas")
            break
        with db.connect() as c:
            for match_id in batch:
                players = rosters.get(match_id, [])
                c.executemany(
                    "INSERT OR REPLACE INTO match_roster (match_id, account_id, team, hero_id, kills, deaths, assists) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [(match_id, p["account_id"], p["team"], p["hero_id"], p["kills"], p["deaths"], p["assists"])
                     for p in players],
                )
                c.execute("INSERT OR REPLACE INTO roster_fetched (match_id, found, fetched_at) VALUES (?, ?, ?)",
                          (match_id, 1 if players else 0, now))
                saved += bool(players)
                new_players |= {p["account_id"] for p in players}
    missing = [a for a in new_players if a not in steam_name_map(new_players)]
    for i in range(0, len(missing), 500):
        try:
            save_steam_names(await api.steam_names(missing[i:i + 500]))
        except Exception:
            log.exception("Steam-namn för motståndare misslyckades")
            break
    return saved


def _opponents(us: set[int], since: int = 0, account_id: int | None = None, our_hero: int | None = None,
               until: int | None = None):
    """Varje (motståndare, match) i våra matcher: [(account_id, hero_id, motståndaren vann, starttid)].

    `us` = medlemmarna som räknas (hemsidan: bara offentliga). `account_id` = bara den medlemmens matcher.
    `our_hero` = bara matcher där en av oss spelade den heroen (matchups). `until` = bara matcher före den tiden.
    Ett möte räknas en gång per match även om flera av oss spelade. Matcher där medlemmar spelade mot varandra
    hoppas över, och medlemmar räknas aldrig som motståndare.
    """
    members = {m["account_id"] for m in all_members()}
    def mine(r) -> bool:
        return (r["account_id"] in us and (account_id is None or r["account_id"] == account_id)
                and (our_hero is None or r["hero_id"] == our_hero))

    with db.connect() as c:
        ours = c.execute(
            "SELECT match_id, account_id, team, won, start_time, hero_id FROM matches "
            "WHERE start_time >= ? AND start_time < ? AND team IS NOT NULL",
            (since, until if until is not None else 2**62),
        ).fetchall()
        match_ids = {r["match_id"] for r in ours if mine(r)}
        roster = c.execute(
            f"SELECT match_id, account_id, team, hero_id FROM match_roster WHERE match_id IN ({','.join('?' * len(match_ids))})",
            list(match_ids),
        ).fetchall() if match_ids else []
    sides: dict[int, set[int]] = {}
    side: dict[int, tuple[int, int, int]] = {}  # match_id -> (vårt lag, vann vi, starttid)
    for r in ours:
        if r["match_id"] in match_ids:
            sides.setdefault(r["match_id"], set()).add(r["team"])
            if mine(r):
                side[r["match_id"]] = (r["team"], r["won"], r["start_time"])
    out = []
    for p in roster:
        if len(sides.get(p["match_id"], ())) > 1:
            continue  # internmatch: medlemmar på båda sidor
        team, won, start = side[p["match_id"]]
        if p["team"] != team and p["account_id"] not in members:
            out.append((p["account_id"], p["hero_id"], 0 if won else 1, start))
    return out


def _split(rows: list[dict], limit: int) -> tuple[list[dict], list[dict]]:
    """(äger oss, favoritoffer): flest vinster respektive förluster från motståndarens håll, jämna utelämnas."""
    for r in rows:
        r["losses"] = r["games"] - r["wins"]
    nemesis = sorted((r for r in rows if r["wins"] > r["losses"]),
                     key=lambda r: (-r["wins"] / r["games"], -r["wins"]))[:limit]
    victims = sorted((r for r in rows if r["losses"] > r["wins"]),
                     key=lambda r: (-r["losses"] / r["games"], -r["losses"]))[:limit]
    return nemesis, victims


def nemeses(us: set[int], since: int = 0, account_id: int | None = None,
            min_games: int = NEMESIS_MIN_GAMES, limit: int = 5, until: int | None = None) -> dict:
    """Motståndare (spelare) som slagit oss oftast och som vi slagit oftast. Se _opponents för regler.

    {nemesis: [...], victims: [...], met: antal olika motståndare}, rader {account_id, name, games, wins, losses,
    last_met, heroes: [hero_id ...]}: wins/losses från motståndarens håll. Sorterat på andel, sedan antal.
    """
    by: dict[int, dict] = {}
    for acc, hero_id, won, start in _opponents(us, since, account_id, until=until):
        s = by.setdefault(acc, {"account_id": acc, "games": 0, "wins": 0, "last_met": 0, "hero_counts": {}})
        s["games"] += 1
        s["wins"] += won
        s["last_met"] = max(s["last_met"], start)
        s["hero_counts"][hero_id] = s["hero_counts"].get(hero_id, 0) + 1
    rows = [s for s in by.values() if s["games"] >= min_games]
    names = steam_name_map(r["account_id"] for r in rows)
    for r in rows:
        r["name"] = names.get(r["account_id"])
        r["heroes"] = [h for h, _ in sorted(r.pop("hero_counts").items(), key=lambda kv: -kv[1])][:3]
    nemesis, victims = _split(rows, limit)
    return {"nemesis": nemesis, "victims": victims, "met": len(by)}


def hero_nemeses(us: set[int], since: int = 0, account_id: int | None = None,
                 min_games: int = HERO_NEMESIS_MIN_GAMES, limit: int = 5, our_hero: int | None = None,
                 until: int | None = None) -> dict:
    """Motståndarnas heroes: vilka slår oss oftast och vilka vi slår. Spelare möts sällan, heroes hela tiden.

    {nemesis, victims, all: {hero_id: rad}, met}, rader {hero_id, games, wins, losses} från motståndarens håll.
    `our_hero` = bara matcher där vi spelade den heroen (se hero_matchups).
    """
    by: dict[int, dict] = {}
    for _, hero_id, won, _ in _opponents(us, since, account_id, our_hero, until):
        s = by.setdefault(hero_id, {"hero_id": hero_id, "games": 0, "wins": 0})
        s["games"] += 1
        s["wins"] += won
    rows = [s for s in by.values() if s["games"] >= min_games]
    nemesis, victims = _split(rows, limit)
    return {"nemesis": nemesis, "victims": victims, "all": {r["hero_id"]: r for r in rows}, "met": len(by)}


def hero_matchups(us: set[int], hero_id: int, since: int = 0, account_id: int | None = None,
                  min_games: int = HERO_MATCHUP_MIN_GAMES, limit: int = 5) -> dict:
    """Vilka motståndarheroes en av våra heroes är bäst och sämst mot, ur vårt perspektiv.

    {best: [...], worst: [...], met: antal olika motståndarheroes}, rader {hero_id, games, wins, losses} där
    wins = matcher vi vann mot den heron. Sorterat på andel, sedan antal; jämna och för få möten utelämnas.
    """
    result = hero_nemeses(us, since, account_id, min_games=min_games, limit=limit, our_hero=hero_id)
    flip = lambda r: {**r, "wins": r["losses"], "losses": r["wins"]}  # noqa: E731
    return {"best": [flip(r) for r in result["victims"]], "worst": [flip(r) for r in result["nemesis"]],
            "met": result["met"]}


def cached_player(account_id: int, max_age: int = PLAYER_CACHE_TTL) -> dict | None:
    with db.connect() as c:
        row = c.execute("SELECT data, fetched_at FROM player_cache WHERE account_id = ?", (account_id,)).fetchone()
    if row and int(time.time()) - row["fetched_at"] < max_age:
        return json.loads(row["data"])
    return None


async def fetch_player(api, account_id: int, max_age: int = PLAYER_CACHE_TTL) -> dict:
    """{account_id, name, badge, matches} för vem som helst, ur cachen om den är färsk nog.

    Matchhistoriken är ett anrop (kastar fel); rank och Steam-namn är best effort.
    Matcherna filtreras som medlemmarnas (bara normal ranked/unranked), så siffrorna går att jämföra.
    """
    cached = cached_player(account_id, max_age)
    if cached is not None:
        return cached
    matches, _ = await api.match_history(account_id)
    try:
        badge = (await api.ranks([account_id])).get(account_id, 0)
    except Exception:
        log.exception("Rank för spelaruppslag misslyckades")
        badge = 0
    try:
        names = await api.steam_names([account_id])
        save_steam_names(names)
    except Exception:
        log.exception("Steam-namn för spelaruppslag misslyckades")
        names = steam_name_map([account_id])
    data = {
        "account_id": account_id, "name": names.get(account_id), "badge": badge,
        "matches": sorted(({k: m.get(k) for k in PLAYER_FIELDS} for m in matches), key=lambda m: -m["start_time"]),
    }
    with db.connect() as c:
        c.execute(
            "INSERT OR REPLACE INTO player_cache (account_id, data, fetched_at) VALUES (?, ?, ?)",
            (account_id, json.dumps(data, separators=(",", ":")), int(time.time())),
        )
    return data


def player_summary(data: dict, members: dict[int, object], recent: int = 10) -> dict:
    """Sammanfattning av ett spelaruppslag, och hur det gått mot och med `members` ({account_id: etikett}).

    Hemsidan skickar bara offentliga medlemmar, boten alla. Mot och med räknas ur vår egen matches-tabell:
    samma match_id och olika lag = motståndare, samma lag = lagkamrat (samma match_id räcker inte).
    {name, badge, total, last_played, heroes, recent: [... our_match], against: {games, wins, rows}, with: {...}}
    Vinster i against och with räknas från den uppslagna spelarens håll.
    """
    matches = data["matches"]
    games = len(matches)
    total = {k: sum(m[k] or 0 for m in matches) for k in ("kills", "deaths", "assists", "won")}
    by_hero: dict[int, dict] = {}
    for m in matches:
        h = by_hero.setdefault(m["hero_id"], {"hero_id": m["hero_id"], "games": 0, "wins": 0, "kills": 0,
                                              "deaths": 0, "assists": 0, "last_played": 0})
        h["games"] += 1
        h["wins"] += m["won"] or 0
        for k in ("kills", "deaths", "assists"):
            h[k] += m[k] or 0
        h["last_played"] = max(h["last_played"], m["start_time"] + (m["duration_s"] or 0))

    theirs = {m["match_id"]: m for m in matches if m["team"] is not None}
    against, together, ours = [], [], set()
    ids = [acc for acc in members if acc != data["account_id"]]
    if theirs and ids:
        with db.connect() as c:
            rows = c.execute(
                "SELECT match_id, account_id, team, hero_id, kills, deaths, assists, won, start_time FROM matches "
                f"WHERE team IS NOT NULL AND account_id IN ({','.join('?' * len(ids))}) ORDER BY start_time DESC",
                ids,
            ).fetchall()
        for r in rows:
            them = theirs.get(r["match_id"])
            if them is None:
                continue
            ours.add(r["match_id"])
            row = {"match_id": r["match_id"], "start_time": r["start_time"], "member": members[r["account_id"]],
                   "member_account": r["account_id"], "member_hero": r["hero_id"], "hero_id": them["hero_id"],
                   "kills": them["kills"], "deaths": them["deaths"], "assists": them["assists"], "won": them["won"]}
            (together if r["team"] == them["team"] else against).append(row)

    def side(rows):
        """En match med flera av oss räknas en gång. rows: en per (match, medlem); matches: en per match, med alla
        av oss i `us`; people: per medlem, flest möten först (vinster från den uppslagna spelarens håll)."""
        grouped: dict[int, dict] = {}
        people: dict[int, dict] = {}
        for r in rows:  # rows är nyast först
            g = grouped.setdefault(r["match_id"], {k: r[k] for k in (
                "match_id", "start_time", "hero_id", "kills", "deaths", "assists", "won")} | {"us": []})
            g["us"].append({"member": r["member"], "member_account": r["member_account"], "member_hero": r["member_hero"]})
            p = people.setdefault(r["member_account"], {"member": r["member"], "member_account": r["member_account"],
                                                        "games": 0, "wins": 0})
            p["games"] += 1
            p["wins"] += r["won"] or 0
        for g in grouped.values():
            g["us"].sort(key=lambda u: str(u["member"]))
        return {
            "games": len(grouped), "wins": sum(g["won"] or 0 for g in grouped.values()), "rows": rows,
            "matches": list(grouped.values()),
            "people": sorted(people.values(), key=lambda p: (-p["games"], p["wins"], str(p["member"]))),
        }

    return {
        "account_id": data["account_id"], "name": data.get("name"), "badge": data.get("badge") or 0,
        "total": {"games": games, "wins": total["won"], "kills": total["kills"], "deaths": total["deaths"],
                  "assists": total["assists"]},
        "last_played": max((m["start_time"] + (m["duration_s"] or 0) for m in matches), default=None),
        "heroes": sorted(by_hero.values(), key=lambda h: (-h["games"], -h["wins"])),
        "recent": [{**m, "our_match": m["match_id"] in ours} for m in matches[:recent]],
        "against": side(against), "with": side(together),
    }


# --- builds: optimal build ur global itemstatistik, och medlemmarnas sparade builds ----------------------------

def hero_slug(name: str) -> str:
    """"Mo & Krill" -> "mo-krill": heroes adresseras med namn på hemsidan och i build-länkar, inte med API:ets ID."""
    return re.sub(r"[^0-9a-zåäö]+", "-", name.lower()).strip("-")


# Rankspann för optimal build: (etikett, min_average_badge, max_average_badge), badge = tier·10 + division.
RANK_BRACKETS = {
    "alla": ("Alla ranker", None, None),
    "låg": ("Initiate–Ritualist", 11, 66),
    "mellan": ("Emissary–Phantom", 71, 96),
    "hög": ("Ascendant–Eternus", 101, 116),
}
ITEM_STATS_MAX_AGE = 86400   # global statistik rör sig långsamt: ett anrop per hero och rankspann och dygn räcker
BUILD_PHASES = ("early", "mid", "late")
PHASE_LIMITS = (600, 1200)   # snittköptid i sekunder: före 10 min early, före 20 min mid, annars late
OPTIMAL_SIZES = {"early": 6, "mid": 5, "late": 5}
OPTIMAL_PRIOR = 200          # matcher: små urval dras mot gruppens snitt (tier och fas), så att 12 matcher med 80 % inte vinner
OPTIMAL_MIN_MATCHES = 50
OPTIMAL_MIN_SHARE = 0.10     # minst en tiondel så populär som tierns mest köpta item
BUILD_MAX_ITEMS = 20         # per fas
MAX_BUILDS_PER_MEMBER = 25


def cached_item_stats(hero_id: int, bracket: str, now: int | None = None,
                      max_age: int | None = ITEM_STATS_MAX_AGE) -> list[dict] | None:
    """Itemstatistiken om den hämtats senaste dygnet (`max_age=None`: hur gammal som helst), annars None."""
    now = now or int(time.time())
    with db.connect() as c:
        row = c.execute(
            "SELECT data FROM item_stats_cache WHERE hero_id = ? AND bracket = ? AND fetched_at > ?",
            (hero_id, bracket, now - max_age if max_age is not None else 0),
        ).fetchone()
    return json.loads(row["data"]) if row else None


async def fetch_item_stats(api, hero_id: int, bracket: str, now: int | None = None, quick: bool = False) -> list[dict]:
    """Hämtar och cachar global itemstatistik för en hero och ett rankspann (ett anrop)."""
    _, low, high = RANK_BRACKETS[bracket]
    rows = await (api.item_stats(hero_id, low, high, quick=True) if quick else api.item_stats(hero_id, low, high))
    with db.connect() as c:
        c.execute(
            "INSERT INTO item_stats_cache (hero_id, bracket, data, fetched_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(hero_id, bracket) DO UPDATE SET data = excluded.data, fetched_at = excluded.fetched_at",
            (hero_id, bracket, json.dumps(rows), now or int(time.time())),
        )
    return rows


def _phase(buy_time_s: float) -> str:
    return "early" if buy_time_s < PHASE_LIMITS[0] else "mid" if buy_time_s < PHASE_LIMITS[1] else "late"


def optimal_build(rows: list[dict], items: dict[int, dict]) -> dict:
    """Bästa items per fas ur global itemstatistik för en hero.

    Winrate jämförs inom samma tier och fas: dyra items köps av lag som redan vinner, så en rå winrate gör alltid late
    game-items till de "bästa". Av samma skäl ser ett billigt item som köps sent bättre ut än det är (matchen har ju
    redan hållit i 25 minuter), så det jämförs med andra items i samma tier som också köps sent, inte med tierns
    tidiga köp. Ensamt i sin grupp får ett item edge 0: det finns inget att jämföra med. Små urval dras mot gruppens
    snitt (OPTIMAL_PRIOR), och nischade köp (under OPTIMAL_MIN_SHARE av tierns mest köpta) räknas inte. Fasen bestäms
    av snittköptiden, och ordningen i fasen av köptiden.
    {phases: {early|mid|late: [{item_id, matches, winrate, edge, buy_time_s}]}, matches, considered}
    """
    rows = [r for r in rows if r["item_id"] in items and r["matches"] > 0]
    top: dict = {}      # tier -> mest köpta itemets matcher (popularitetsspärren gäller hela tiern)
    groups: dict = {}   # (tier, fas) -> {wins, matches}: jämförelsegruppen för winrate
    for r in rows:
        tier = items[r["item_id"]].get("tier") or 0
        top[tier] = max(top.get(tier, 0), r["matches"])
        g = groups.setdefault((tier, _phase(r["avg_buy_time_s"])), {"wins": 0, "matches": 0})
        g["wins"] += r["wins"]
        g["matches"] += r["matches"]
    scored = []
    for r in rows:
        tier = items[r["item_id"]].get("tier") or 0
        g = groups[(tier, _phase(r["avg_buy_time_s"]))]
        base = g["wins"] / g["matches"]
        if r["matches"] < OPTIMAL_MIN_MATCHES or r["matches"] < OPTIMAL_MIN_SHARE * top[tier]:
            continue
        shrunk = (r["wins"] + OPTIMAL_PRIOR * base) / (r["matches"] + OPTIMAL_PRIOR)
        scored.append({"item_id": r["item_id"], "matches": r["matches"], "winrate": r["wins"] / r["matches"],
                       "edge": shrunk - base, "buy_time_s": r["avg_buy_time_s"]})
    phases = {}
    for key in BUILD_PHASES:
        pool = sorted((s for s in scored if _phase(s["buy_time_s"]) == key), key=lambda s: (-s["edge"], -s["matches"]))
        phases[key] = sorted(pool[:OPTIMAL_SIZES[key]], key=lambda s: s["buy_time_s"])
    return {"phases": phases, "matches": max((r["matches"] for r in rows), default=0), "considered": len(scored)}


class BuildError(ValueError):
    """Ogiltigt build. Meddelandet visas för användaren."""


def _find_hero(value, heroes: dict[int, dict]) -> int | None:
    value = str(value or "").strip()
    if value.isdigit() and int(value) in heroes:
        return int(value)
    return next((hid for hid, h in heroes.items() if hero_slug(h["name"]) == hero_slug(value)), None) if value else None


def parse_build(params, heroes: dict[int, dict], items: dict[int, dict]) -> dict:
    """Ett build ur en build-länks parametrar: hero (namn eller ID), e/m/l (kommaseparerade item-ID per fas), namn.

    Okända items hoppas över, dubbletter i en fas tas bort. {hero_id, name, phases: {early, mid, late}}
    """
    hero_id = _find_hero(params.get("hero"), heroes)
    if hero_id is None:
        raise BuildError("Länken saknar en hero som finns.")
    phases = {}
    for key, short in zip(BUILD_PHASES, ("e", "m", "l")):
        ids = []
        for part in str(params.get(short) or "").split(","):
            part = part.strip()
            if part.isdigit() and int(part) in items and int(part) not in ids:
                ids.append(int(part))
        phases[key] = ids[:BUILD_MAX_ITEMS]
    if not any(phases.values()):
        raise BuildError("Buildet har inga items. Ett tomt build är också ett val, men inte ett vi sparar.")
    name = " ".join(str(params.get("namn") or "").split())[:60] or f"{heroes[hero_id]['name']}-build"
    return {"hero_id": hero_id, "name": name, "phases": phases}


def build_params(build: dict, heroes: dict[int, dict]) -> dict:
    """Parametrarna till en build-länk (omvändningen av parse_build)."""
    out = {"hero": hero_slug(heroes[build["hero_id"]]["name"]) if build["hero_id"] in heroes else build["hero_id"]}
    for key, short in zip(BUILD_PHASES, ("e", "m", "l")):
        if build["phases"].get(key):
            out[short] = ",".join(str(i) for i in build["phases"][key])
    out["namn"] = build["name"]
    return out


def save_build(discord_id: int, build: dict, now: int | None = None) -> int:
    with db.connect() as c:
        if c.execute("SELECT COUNT(*) FROM builds WHERE discord_id = ?", (discord_id,)).fetchone()[0] >= MAX_BUILDS_PER_MEMBER:
            raise BuildError(f"Du har redan {MAX_BUILDS_PER_MEMBER} sparade builds. Ta bort något med /build ta-bort först.")
        return c.execute(
            "INSERT INTO builds (discord_id, hero_id, name, items, created_at) VALUES (?, ?, ?, ?, ?)",
            (discord_id, build["hero_id"], build["name"], json.dumps(build["phases"]), now or int(time.time())),
        ).lastrowid


def _build_row(r) -> dict:
    return {"id": r["id"], "discord_id": r["discord_id"], "hero_id": r["hero_id"], "name": r["name"],
            "phases": json.loads(r["items"]), "created_at": r["created_at"]}


def saved_builds(hero_id: int | None = None, discord_id: int | None = None) -> list[dict]:
    """Sparade builds, nyast först. För Discord: avslöjar vem som sparade (discord_id)."""
    where, args = [], []
    if hero_id is not None:
        where.append("hero_id = ?"), args.append(hero_id)
    if discord_id is not None:
        where.append("discord_id = ?"), args.append(discord_id)
    sql = "SELECT * FROM builds" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY created_at DESC, id DESC"
    with db.connect() as c:
        return [_build_row(r) for r in c.execute(sql, args)]


def delete_build(build_id: int, discord_id: int) -> bool:
    """Tar bort ett eget build. False om det inte finns eller är någon annans."""
    with db.connect() as c:
        return c.execute("DELETE FROM builds WHERE id = ? AND discord_id = ?", (build_id, discord_id)).rowcount > 0


def _site_build(b: dict, authors: dict[int, str]) -> dict:
    """Utan discord_id: hemsidan visar namnet bara för offentliga medlemmar, andra blir "en medlem"."""
    return {k: v for k, v in b.items() if k != "discord_id"} | {"author": authors.get(b["discord_id"])}


def _public_authors() -> dict[int, str]:
    with db.connect() as c:
        return {r["discord_id"]: r["display_name"] for r in c.execute(
            "SELECT discord_id, display_name FROM members WHERE public_stats = 1 AND display_name IS NOT NULL"
        )}


def site_builds(hero_id: int | None = None) -> list[dict]:
    authors = _public_authors()
    return [_site_build(b, authors) for b in saved_builds(hero_id)]


def site_build(build_id: int) -> dict | None:
    with db.connect() as c:
        row = c.execute("SELECT * FROM builds WHERE id = ?", (build_id,)).fetchone()
    return _site_build(_build_row(row), _public_authors()) if row else None


# --- matchhjälpen: build mot just de här fienderna, och vad varje hero brukar köpa ------------------------------

TEAM_SIZE = 6
TYPICAL_ITEMS = 5


def _cached_analytics(key: str, now: int | None = None, max_age: int | None = ITEM_STATS_MAX_AGE) -> list[dict] | None:
    now = now or int(time.time())
    with db.connect() as c:
        row = c.execute("SELECT data FROM analytics_cache WHERE key = ? AND fetched_at > ?",
                        (key, now - max_age if max_age is not None else 0)).fetchone()
    return json.loads(row["data"]) if row else None


def _store_analytics(key: str, rows: list[dict], now: int | None = None) -> list[dict]:
    with db.connect() as c:
        c.execute("INSERT INTO analytics_cache (key, data, fetched_at) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                  "data = excluded.data, fetched_at = excluded.fetched_at", (key, json.dumps(rows), now or int(time.time())))
    return rows


async def _or_stale(work, stale, timeout: float | None = None) -> list[dict]:
    """Resultatet av `work`, eller `stale()` (äldre cachade rader) om det misslyckas eller tar längre än `timeout`
    sekunder. Finns inget äldre kastas felet vidare."""
    try:
        return await asyncio.wait_for(work, timeout)
    except Exception as e:
        rows = stale()
        if rows is None:
            raise
        log.warning("Itemstatistiken kunde inte hämtas (%r), använder äldre cache", e)
        return rows


async def _general_rows(api, hero_id: int, bracket: str, now: int | None = None, timeout: float | None = None) -> list[dict]:
    """Heroens allmänna itemstatistik när någon väntar: cache, annars ett snabbt anrop, annars äldre cache."""
    cached = cached_item_stats(hero_id, bracket, now)
    if cached is not None:
        return cached
    return await _or_stale(fetch_item_stats(api, hero_id, bracket, now, quick=True),
                           lambda: cached_item_stats(hero_id, bracket, now, max_age=None), timeout)


async def _enemy_rows(api, hero_id: int, enemy_id: int, bracket: str, now: int | None = None,
                      timeout: float | None = None) -> list[dict]:
    """Heroens itemstatistik mot en enda fiende (bucket = fiendens hero_id), cachad som `matchup:hero:fiende:rankspann`.

    Aldrig alla fiender i ett anrop: det gav upprepade 504 i drift 2026-12-20. Rader som hemsidan hämtade så innan dess
    (`matchup:hero:rankspann`) används om de finns kvar, men inga nya skrivs.
    """
    full_key, key = f"matchup:{hero_id}:{bracket}", f"matchup:{hero_id}:{enemy_id}:{bracket}"
    for k in (full_key, key):
        cached = _cached_analytics(k, now)
        if cached is not None:
            return cached
    _, low, high = RANK_BRACKETS[bracket]

    async def fetch():
        return _store_analytics(key, await api.item_stats(hero_id, low, high, enemy_hero_id=enemy_id, quick=True), now)
    return await _or_stale(fetch(), lambda: _cached_analytics(key, now, max_age=None)
                           or _cached_analytics(full_key, now, max_age=None), timeout)


async def counter_rows(api, hero_id: int, enemy_id: int, bracket: str,
                       now: int | None = None) -> tuple[list[dict], list[dict]]:
    """(allmänna rader, rader mot fienden) för /counters, där någon sitter och väntar.

    Anropen ger upp snabbt; svarar API:et inte används äldre cachade rader, hur gamla de än är (itemstatistik rör sig
    långsamt). Finns inget alls kastas felet vidare.
    """
    return (await _general_rows(api, hero_id, bracket, now), await _enemy_rows(api, hero_id, enemy_id, bracket, now))


HELPER_TIMEOUT = 20   # sekunder för hela sidan: gunicorn dödar en sidvisning efter 30


async def match_helper_rows(api, hero_id: int, enemy_ids: list[int], bracket: str, typical: bool = True,
                            now: int | None = None, timeout: float = HELPER_TIMEOUT) -> dict:
    """Allt Matchhjälpen behöver, hämtat samtidigt och med en gemensam tidsgräns.

    {general, matchup, missing: [fiender utan svar], typical: rader, eller None om de inte gick att hämta}
    En fiende som API:et inte svarar om fäller inte sidan, och det som hann hämtas är cachat till nästa försök.
    Bara heroens allmänna statistik är nödvändig: saknas den (även i äldre cache) kastas felet vidare.
    """
    enemies = list(dict.fromkeys(enemy_ids))

    async def common():
        return await _or_stale(typical_item_stats(api, bracket, now),
                               lambda: _cached_analytics(f"typical:{bracket}", now, max_age=None), timeout)
    general, *vs = await asyncio.gather(
        _general_rows(api, hero_id, bracket, now, timeout),
        *(_enemy_rows(api, hero_id, e, bracket, now, timeout) for e in enemies),
        *([common()] if typical else []), return_exceptions=True)
    if isinstance(general, BaseException):
        raise general
    usual = vs.pop() if typical else []
    matchup, missing = [], []
    for enemy, rows in zip(enemies, vs):
        if isinstance(rows, BaseException):
            log.warning("Inga rader för %s mot %s: %r", hero_id, enemy, rows)
            missing.append(enemy)
        else:   # äldre rader för alla fiender innehåller även de andra: ta bara den här, så att inget räknas dubbelt
            matchup += [r for r in rows if r.get("bucket") == enemy]
    if isinstance(usual, BaseException):
        log.warning("Vad heroes brukar köpa kunde inte hämtas: %r", usual)
        usual = None
    return {"general": general, "matchup": matchup, "missing": missing, "typical": usual}


async def typical_item_stats(api, bracket: str, now: int | None = None) -> list[dict]:
    """Itemstatistik per köpande hero (bucket = hero_id), för alla heroes i ett anrop per rankspann och dygn."""
    key = f"typical:{bracket}"
    cached = _cached_analytics(key, now)
    if cached is not None:
        return cached
    _, low, high = RANK_BRACKETS[bracket]
    return _store_analytics(key, await api.item_stats(None, low, high, bucket="hero", quick=True), now)


def lineup_rows(matchup_rows: list[dict], enemy_ids: list[int]) -> list[dict]:
    """Slår ihop raderna mot de valda fienderna till en rad per item (samma form som item_stats utan bucket).

    Ett köp räknas en gång per fiende i laget, så fler fiender väger tyngre: det är meningen, buildet ska mot hela laget.
    """
    wanted = set(enemy_ids)
    out: dict[int, dict] = {}
    for r in matchup_rows:
        if r.get("bucket") not in wanted:
            continue
        o = out.setdefault(r["item_id"], {"item_id": r["item_id"], "wins": 0, "losses": 0, "matches": 0, "_t": 0.0})
        o["wins"] += r["wins"]
        o["losses"] += r["losses"]
        o["matches"] += r["matches"]
        o["_t"] += r["avg_buy_time_s"] * r["matches"]
    return [{k: v for k, v in o.items() if k != "_t"} | {"avg_buy_time_s": o["_t"] / o["matches"] if o["matches"] else 0}
            for o in out.values()]


def typical_items(rows: list[dict], hero_id: int, items: dict[int, dict], limit: int = TYPICAL_ITEMS) -> list[dict]:
    """Vad heroen brukar köpa: de mest köpta items från tier 3 och uppåt (det som formar buildet), annars alla."""
    mine = [r for r in rows if r.get("bucket") == hero_id and r["item_id"] in items and r["matches"] > 0]
    core = [r for r in mine if (items[r["item_id"]].get("tier") or 0) >= 3] or mine
    return [{"item_id": r["item_id"], "matches": r["matches"], "winrate": r["wins"] / r["matches"]}
            for r in sorted(core, key=lambda r: -r["matches"])[:limit]]


def match_suggestion(general_rows: list[dict], matchup_rows: list[dict] | None, enemy_ids: list[int],
                     items: dict[int, dict]) -> dict:
    """Build för matchen: optimal build räknat på matcher mot de valda fienderna, med det allmänna som jämförelse.

    {build, general, new: {item_id} som bara finns i matchens build, against: bool (räknat mot fienderna)}
    """
    general = optimal_build(general_rows, items)
    rows = lineup_rows(matchup_rows or [], enemy_ids) if enemy_ids else []
    build = optimal_build(rows, items) if rows else None
    if build is None or not any(build["phases"].values()):
        return {"build": general, "general": general, "new": set(), "against": False}
    before = {s["item_id"] for p in general["phases"].values() for s in p}
    now = {s["item_id"] for p in build["phases"].values() for s in p}
    return {"build": build, "general": general, "new": now - before, "against": True}


COUNTERS_PER_ENEMY = 3
COUNTER_MIN_MATCHES = 100    # köp mot just den fienden; färre än så är brus
COUNTER_MIN_SHARE = 0.03     # lägre spärr än optimal build: counters är ofta nischköp
COUNTER_MIN_LIFT = 0.01      # minst en procentenhet bättre än itemets vanliga winrate


def _pooled_winrate(rows: list[dict]) -> float:
    """Vinster delat med matcher över alla rader (köp), alltså snittet viktat efter hur ofta itemen köps."""
    matches = sum(r["matches"] for r in rows)
    return sum(r["wins"] for r in rows) / matches if matches else 0.0


def counter_items(general_rows: list[dict], matchup_rows: list[dict] | None, enemy_ids: list[int],
                  items: dict[int, dict], limit: int = COUNTERS_PER_ENEMY) -> list[dict]:
    """Counters: per fiende de items vars winrate stiger mest mot just den heroen jämfört med itemets vanliga winrate.

    Itemet jämförs med sig självt, så att dyra items (som köps av lag som redan vinner) inte ser bra ut av den
    anledningen. Matchupen i stort räknas bort: går heroen fem procentenheter sämre mot fienden går nästan alla items
    det också, så itemets förväntade winrate (`base`) flyttas lika mycket som snittet för alla köp mot fienden.
    Utan det blev listan tom för varje svår matchup och full för varje lätt (Haze mot Seven, live 2026-12-20).
    Små urval dras mot den förväntade winraten (OPTIMAL_PRIOR). Inga nya anrop: samma rader som buildet.
    [{hero_id, items: [{item_id, lift, winrate, base, matches}]}] i fiendernas ordning, fiender utan counters utelämnas.
    """
    base = {r["item_id"]: r["wins"] / r["matches"] for r in general_rows
            if r["matches"] >= OPTIMAL_MIN_MATCHES and r["item_id"] in items}
    general_avg = _pooled_winrate([r for r in general_rows if r["item_id"] in base])
    out = []
    for enemy in dict.fromkeys(enemy_ids):
        rows = [r for r in matchup_rows or [] if r.get("bucket") == enemy and r["item_id"] in base]
        if not rows:
            continue
        shift = _pooled_winrate(rows) - general_avg
        popular = max(r["matches"] for r in rows)
        found = []
        for r in rows:
            if r["matches"] < COUNTER_MIN_MATCHES or r["matches"] < COUNTER_MIN_SHARE * popular:
                continue
            usual = base[r["item_id"]] + shift
            shrunk = (r["wins"] + OPTIMAL_PRIOR * usual) / (r["matches"] + OPTIMAL_PRIOR)
            if shrunk - usual >= COUNTER_MIN_LIFT:
                found.append({"item_id": r["item_id"], "lift": shrunk - usual, "winrate": r["wins"] / r["matches"],
                              "base": usual, "matches": r["matches"]})
        if found:
            out.append({"hero_id": enemy, "items": sorted(found, key=lambda f: -f["lift"])[:limit]})
    return out
