"""Deadlock Wrapped: årsresumén per medlem, för hemsidan (/wrapped) och Discord (/wrapped).

Känner inte till Discord, som stats.py. Allt räknas ur tabeller boten redan fyller (matches, match_roster,
rank_history), så det blir inga API-anrop. Ett år är ett kalenderår i svensk tid. Årets resumé släpps i december.
"""
import time
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

import db
import stats

TZ = ZoneInfo("Europe/Stockholm")
RELEASE_MONTH = 12           # innan dess är förra årets resumé den senaste
MIN_TITLE_GAMES = 10         # färre matcher än så säger inget om någons personlighet
MIN_NIGHT_HOUR = 5           # matcher som startar 00:00 till 04:59 räknas som natt
MIN_MATCH_S = 600            # avbrutna matcher ska inte bli årets bästa eller värsta
MONTHS = ("januari", "februari", "mars", "april", "maj", "juni", "juli", "augusti", "september", "oktober",
          "november", "december")


def latest_year(now: int | None = None) -> int:
    """Senaste året som har en släppt resumé: i år från och med december, annars förra året."""
    today = datetime.fromtimestamp(now or time.time(), TZ)
    return today.year if today.month >= RELEASE_MONTH else today.year - 1


def bounds(year: int) -> tuple[int, int]:
    """(från, till) i unix-tid. `till` räknas inte med."""
    return int(datetime(year, 1, 1, tzinfo=TZ).timestamp()), int(datetime(year + 1, 1, 1, tzinfo=TZ).timestamp())


def is_ongoing(year: int, now: int | None = None) -> bool:
    return (now or time.time()) < bounds(year)[1]


def in_season(now: int | None = None) -> bool:
    """December och januari: då visar startsidan en länk till resumén."""
    return datetime.fromtimestamp(now or time.time(), TZ).month in (12, 1)


def day(ts: int) -> str:
    d = datetime.fromtimestamp(ts, TZ)
    return f"{d.day} {MONTHS[d.month - 1]}"


def day_span(start: int, end: int) -> str:
    a, b = day(start), day(end)
    return a if a == b else f"{a} till {b}"


def _kda(m: dict) -> float:
    return (m["kills"] + m["assists"]) / max(m["deaths"], 1)


def _partner(account_id: int, since: int, until: int, public_only: bool) -> dict | None:
    """Medlemmen man oftast spelade i samma lag som under året."""
    with db.connect() as c:
        row = c.execute(
            "SELECT mem.account_id, mem.discord_id, mem.display_name AS name, COUNT(*) AS games, SUM(me.won) AS wins "
            "FROM matches me JOIN matches o ON o.match_id = me.match_id AND o.team = me.team "
            "AND o.account_id != me.account_id JOIN members mem ON mem.account_id = o.account_id "
            "WHERE me.account_id = ? AND me.start_time >= ? AND me.start_time < ? AND me.team IS NOT NULL "
            + ("AND mem.public_stats = 1 " if public_only else "")
            + "GROUP BY o.account_id ORDER BY games DESC, wins DESC, mem.account_id LIMIT 1",
            (account_id, since, until),
        ).fetchone()
    return dict(row) if row else None


def _year_end_badge(account_id: int, until: int) -> int | None:
    with db.connect() as c:
        row = c.execute(
            "SELECT badge FROM rank_history WHERE account_id = ? AND changed_at < ? ORDER BY changed_at DESC LIMIT 1",
            (account_id, until),
        ).fetchone()
    return row["badge"] if row else None


def title(r: dict) -> dict:
    """Årets titel: {name, reason}. Den egenskap som sticker ut mest från sin gräns vinner."""
    games = r["games"]
    if games < MIN_TITLE_GAMES:
        return {"name": "Turisten", "reason": f"{games} {'match' if games == 1 else 'matcher'} på ett helt år. "
                                              "Resten av oss borde ta lärdom."}
    top, deaths = r["heroes"][0], r["deaths"] / games
    winrate, night = 100 * r["wins"] / games, 100 * r["night_games"] / games
    share = 100 * top["games"] / games
    loss = r["streaks"]["longest_loss"]
    # (hur långt över gränsen, namn, motivering). Över 1 = kvalar in.
    candidates = [
        (winrate / 55, "Carryn", f"{winrate:.0f} % winrate. Ryggen måste göra ont."),
        ((100 - winrate) / 55, "Optimisten", f"Förlorade {100 - winrate:.0f} % av matcherna och köade igen varje gång."),
        (loss / 8, "Masochisten", f"{loss} förluster i rad, och ändå blev det en match till."),
        (deaths / 8, "Feedern", f"{deaths:.1f} deaths per match. Fiendelaget hälsar och tackar."),
        (night / 25, "Nattugglan", f"{night:.0f} % av matcherna startade efter midnatt. Inget bra händer då."),
        (share / 50, "One-trick", f"{share:.0f} % av matcherna på samma hero. Det finns fler, vi har kollat."),
        (r["hero_count"] / 20, "Hero-turisten", f"{r['hero_count']} olika heroes, och ingen av dem hann bli bra."),
    ]
    score, name, reason = max(candidates, key=lambda c: c[0])
    if score < 1:
        return {"name": "Vanlig dödlig", "reason": "Inget sticker ut, varken uppåt eller nedåt. Med betoning på dödlig."}
    return {"name": name, "reason": reason}


def recap(account_id: int, year: int, public_only: bool, with_nemesis: bool = True) -> dict | None:
    """En medlems år, eller None utan matcher. `public_only` = hemsidan: privata medlemmar nämns aldrig.

    Den som anropar avgör om medlemmen själv får visas (se site_recap).
    """
    since, until = bounds(year)
    with db.connect() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT match_id, start_time, duration_s, hero_id, kills, deaths, assists, won, net_worth FROM matches "
            "WHERE account_id = ? AND start_time >= ? AND start_time < ? ORDER BY start_time, match_id",
            (account_id, since, until),
        )]
    if not rows:
        return None

    heroes: dict[int, dict] = {}
    months = [{"name": name, "games": 0, "wins": 0} for name in MONTHS]
    days: Counter = Counter()
    night_games = 0
    for m in rows:
        h = heroes.setdefault(m["hero_id"], {"hero_id": m["hero_id"], "games": 0, "wins": 0, "kills": 0, "deaths": 0,
                                             "assists": 0})
        start = datetime.fromtimestamp(m["start_time"], TZ)
        for row in (h, months[start.month - 1]):
            row["games"] += 1
            row["wins"] += m["won"]
        for k in ("kills", "deaths", "assists"):
            h[k] += m[k]
        days[start.date()] += 1
        night_games += start.hour < MIN_NIGHT_HOUR
    busiest, busiest_games = max(days.items(), key=lambda kv: (kv[1], kv[0]))

    full = [m for m in rows if m["duration_s"] >= MIN_MATCH_S]
    out = {
        "account_id": account_id, "year": year, "games": len(rows),
        **{k: sum(m[k] for m in rows) for k in ("kills", "deaths", "assists")},
        "wins": sum(m["won"] for m in rows),
        "souls": sum(m["net_worth"] for m in rows),
        "seconds": sum(m["duration_s"] for m in rows),
        "days": len(days), "night_games": night_games,
        "busiest": {"day": f"{busiest.day} {MONTHS[busiest.month - 1]}", "games": busiest_games},
        "heroes": sorted(heroes.values(), key=lambda h: (-h["games"], -h["wins"], h["hero_id"])),
        "hero_count": len(heroes), "months": months,
        "streaks": stats._runs([(m["start_time"], m["won"]) for m in rows]),
        # Samma regel som veckorapportens tragiska match: flest deaths, därefter färst kills.
        "worst": max((m for m in full if not m["won"]), key=lambda m: (m["deaths"], -m["kills"]), default=None),
        "best": max((m for m in full if m["won"]), key=lambda m: (_kda(m), m["kills"]), default=None),
        "partner": _partner(account_id, since, until, public_only),
        "badge": _year_end_badge(account_id, until),
        "nemesis": None, "victim": None, "rival": None,
    }
    out["title"] = title(out)
    if with_nemesis:
        us = set(stats.public_member_names()) if public_only else {m["account_id"] for m in stats.all_members()}
        by_hero = stats.hero_nemeses(us, since, account_id=account_id, limit=1, until=until)
        by_player = stats.nemeses(us, since, account_id=account_id, limit=1, until=until)
        out["nemesis"] = next(iter(by_hero["nemesis"]), None)
        out["victim"] = next(iter(by_hero["victims"]), None)
        out["rival"] = next(iter(by_player["nemesis"]), None)
    return out


def played(account_id: int, year: int) -> bool:
    with db.connect() as c:
        return c.execute("SELECT 1 FROM matches WHERE account_id = ? AND start_time >= ? AND start_time < ? LIMIT 1",
                         (account_id, *bounds(year))).fetchone() is not None


def records(people: list[dict]) -> list[dict]:
    """Årets rekord bland `people` (rader från recap): [{title, person, value}]."""
    if not people:
        return []
    most = max(people, key=lambda r: r["seconds"])
    out = [{"title": "Flest timmar", "person": most, "value": f"{most['seconds'] // 3600} h"}]
    cursed = max(people, key=lambda r: r["streaks"]["longest_loss"])
    if cursed["streaks"]["longest_loss"] >= 2:
        out.append({"title": "Längsta loss streak", "person": cursed,
                    "value": f"{cursed['streaks']['longest_loss']} i rad"})
    lost = [r for r in people if r["worst"]]
    if lost:
        r = max(lost, key=lambda r: (r["worst"]["deaths"], -r["worst"]["kills"]))
        w = r["worst"]
        out.append({"title": "Värsta matchen", "person": r, "value": f"{w['kills']}/{w['deaths']}/{w['assists']}"})
    blessed = max(people, key=lambda r: r["streaks"]["longest_win"])
    if blessed["streaks"]["longest_win"] >= 2:
        out.append({"title": "Längsta win streak", "person": blessed,
                    "value": f"{blessed['streaks']['longest_win']} i rad"})
    return out


def site_recap(account_id: int, year: int) -> dict | None:
    """Hemsidans resumé: None för den som inte finns eller är privat, och för år som inte släppts."""
    name = stats.public_member_names().get(account_id)
    if name is None or year > latest_year():
        return None
    r = recap(account_id, year, public_only=True)
    return {**r, "name": name} if r else None


def site_year(year: int) -> list[dict]:
    """Alla offentliga medlemmar som spelade under året, flest matcher först."""
    if year > latest_year():
        return []
    rows = [{**r, "name": name} for acc, name in stats.public_member_names().items()
            if (r := recap(acc, year, public_only=True, with_nemesis=False))]
    return sorted(rows, key=lambda r: (-r["games"], r["name"]))


def site_years() -> list[int]:
    """Släppta år med minst en match av en offentlig medlem, nyast först."""
    with db.connect() as c:
        row = c.execute("SELECT MIN(m.start_time) AS first, MAX(m.start_time) AS last FROM matches m JOIN members mem "
                        "ON mem.account_id = m.account_id AND mem.public_stats = 1").fetchone()
        if row["first"] is None:
            return []
        first, last = (datetime.fromtimestamp(row[k], TZ).year for k in ("first", "last"))
        return [y for y in range(min(last, latest_year()), first - 1, -1) if c.execute(
            "SELECT 1 FROM matches m JOIN members mem ON mem.account_id = m.account_id AND mem.public_stats = 1 "
            "WHERE m.start_time >= ? AND m.start_time < ? LIMIT 1", bounds(y)).fetchone()]
