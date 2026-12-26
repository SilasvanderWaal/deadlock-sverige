"""Tunn klient mot Deadlock API (https://api.deadlock-api.com/docs).

Endpoints och fältnamn är hämtade ur OpenAPI-specen. All API-kunskap bor här, liksom det enda anropet till Steam
(`resolve_vanity`, för steamcommunity.com/id/-länkar).
Kör `python scripts/probe.py <konto-id>` för att se råsvar om något inte stämmer.
"""
import asyncio
import logging
import os
import re
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import quote

import httpx

log = logging.getLogger(__name__)

BASE_URL = os.getenv("DEADLOCK_API_BASE", "https://api.deadlock-api.com")
# Anpassade Steam-länkar (/id/namn) till SteamID64. Med Steam Web API-nyckel: ResolveVanityURL (100 000 anrop/dygn),
# svar {"response": {"success": 1, "steamid": "7656..."}}, success 42 = finns inte. Utan nyckel: profil-XML, svar
# <profile><steamID64>7656...</steamID64>, okänt namn <response><error>. Steam ger 429 på XML:en efter ett fåtal
# förfrågningar, även från servern (konstaterat 2026-12-05), så nyckeln behövs i praktiken.
STEAM_RESOLVE_URL = "https://api.steampowered.com/ISteamUser/ResolveVanityURL/v1/"
STEAM_VANITY_URL = "https://steamcommunity.com/id/{name}/?xml=1"

HISTORY_PATH = "/v1/players/{account_id}/match-history"
RANK_PATH = "/v1/players/{account_id}/rank"          # {badge, rank, subrank}; badge = tier*10+subrank, 0 = orankad
RANKS_BATCH_PATH = "/v1/players/rank"                # ?account_ids=1,2,3 (en förfrågan för hela gruppen)
HERO_STATS_PATH = "/v1/players/hero-stats"           # ?account_ids=1,2,3 (hela historiken per hjälte)
STEAM_SEARCH_PATH = "/v1/players/steam-search"       # ?search_query=namn
HEROES_PATH = "/v1/assets/heroes"
MATE_STATS_PATH = "/v1/players/{account_id}/mate-stats"  # lagkamrater i hela historiken: [{mate_id, wins, matches_played, matches}]
STEAM_PROFILES_PATH = "/v1/players/steam"            # ?account_ids=1,2,3 (max 1000): [{account_id, personaname, ...}]
INGEST_STATUS_PATH = "/v1/players/{account_id}/ingest-status"  # laddar någon upp matcher för kontot? (14 dagars fönster)
ACTIVE_PATH ="/v1/matches/active"        # ?account_ids=1,2,3. OBS: bara topp 200 i spelets Watch-flik
METADATA_BULK_PATH = "/v1/matches/metadata"  # delar kvot med analytics (MB lästa); filtrera hårt
ROSTER_BATCH = 50  # matcher per anrop i match_rosters (~2,3 MB svar, ~50 MB kvot)
SCOREBOARD_PATH = "/v1/analytics/scoreboards/players"  # ett mått per anrop (~2 MB av analytics-kvoten)
ITEMS_PATH = "/v1/assets/items/by-type/upgrade"        # bara shop-items, inte abilities
# Vinster, förluster och snittköptid per item för en hero (standard: normal, ranked+unranked, senaste 30 dagarna).
# Parametrar och fält lästa ur API:ets källkod (api/src/routes/v1/analytics/item_stats.rs) 2026-12-13, inte provkört.
ITEM_STATS_PATH = "/v1/analytics/item-stats"
RANK_IMAGE_URL = BASE_URL + "/v1/assets/ranks/{tier}/{subrank}/image"  # publik PNG, går att länka direkt
PATCHES_PATH = "/v2/patches"  # de ~30 senaste Steam-nyheterna: [{title, pub_date, link, content (HTML), ...}]

# Matchhistoriken ger match_mode/game_mode som heltal. Verifierat 2026-11-27 mot /v1/matches/active, som ger
# både heltal och namn: game_mode 1 = Normal, 4 = StreetBrawl; match_mode 1 = Unranked, 4 = Ranked.
ALLOWED_GAME_MODES = {1}        # Normal
ALLOWED_MATCH_MODES = {1, 4}    # Unranked, Ranked (samma som API:ets egen standard)
MATCH_MODE_NAMES = {1: "Unranked", 4: "Ranked"}

# player_match_outcome: 0 ogiltig, 1 vinst, 2 förlust, 3 bestraffad, 4 bestraffad party, 5 ej poängsatt
# 0 är i praktiken matcher från innan fältet fanns (~2 år gamla) och 5 är fullständiga matcher som spelet inte
# poängsatte (t.ex. tidig avhoppare). Båda räknas, med resultatet härlett ur match_result (vinnande lag).
WIN = 1
SCORED = {1, 2, 3, 4}
DERIVED = {0, 5}


def _norm_match(account_id: int, m: dict) -> dict | None:
    """Plattar ut en matchrad. Returnerar None för matcher vi inte räknar (bot-matcher, träning, ej poängsatta)."""
    if m.get("game_mode") not in ALLOWED_GAME_MODES or m.get("match_mode") not in ALLOWED_MATCH_MODES:
        return None
    outcome = m.get("player_match_outcome")
    if outcome in DERIVED:
        result, team = m.get("match_result"), m.get("player_team")
        if result not in (0, 1) or team not in (0, 1):
            return None
        outcome = WIN if result == team else 2
    elif outcome not in SCORED:
        return None
    return {
        "match_id": m["match_id"],
        "account_id": account_id,
        "start_time": int(m.get("start_time") or 0),
        "hero_id": m.get("hero_id"),
        "team": m.get("player_team"),  # samma match_id räcker inte: medlemmar kan ha spelat mot varandra
        "kills": int(m.get("player_kills") or 0),
        "deaths": int(m.get("player_deaths") or 0),
        "assists": int(m.get("player_assists") or 0),
        "won": 1 if outcome == WIN else 0,
        "match_mode": m.get("match_mode"),
        "duration_s": int(m.get("match_duration_s") or 0),
        "net_worth": int(m.get("net_worth") or 0),
    }


def rank_image_url(badge: int | None) -> str | None:
    """Bild-URL för en badge (tier·10 + division), eller None för orankad."""
    if not badge:
        return None
    tier, subrank = divmod(int(badge), 10)
    if not 1 <= tier <= 11 or not 1 <= subrank <= 6:
        return None
    return RANK_IMAGE_URL.format(tier=tier, subrank=subrank)


def _team(value) -> int | None:
    """'Team1' / 1 -> 1. Bulk-metadata ger lagnamn, matchhistoriken heltal."""
    if isinstance(value, int):
        return value
    m = re.search(r"(\d+)$", str(value or ""))
    return int(m.group(1)) if m else None


# Slutstatistik som matchsidan visar (ur final_stats). Allt annat i svaret slängs innan det sparas.
INSPECT_FINAL = (
    "level", "player_damage", "player_damage_taken", "damage_mitigated", "player_healing", "self_healing",
    "teammate_healing", "player_barriering", "teammate_barriering", "boss_damage", "creep_damage", "neutral_damage",
    "self_damage", "heal_prevented", "heal_lost", "shots_hit", "shots_missed", "hero_bullets_hit",
    "hero_bullets_hit_crit", "bullet_kills", "ability_kills", "melee_kills", "headshot_kills", "creep_kills",
    "neutral_kills", "possible_creeps", "denies", "max_health", "weapon_power", "tech_power", "ability_points",
    "gold_player", "gold_player_orbs", "gold_lane_creep", "gold_lane_creep_orbs", "gold_neutral_creep",
    "gold_neutral_creep_orbs", "gold_boss", "gold_boss_orb", "gold_treasure", "gold_denied", "gold_death_loss",
)
INSPECT_CUSTOM = {  # custom_user_stats: spelets egna mätare, med namn som inte är stabila nog att lita blint på
    "Bullet Stats##HeroHitRate": "hero_hit_rate", "Bullet Stats##HeadshotRate": "headshot_rate",
    "Bullet Stats - Incoming##HitRate": "incoming_hit_rate", "Parry Miss": "parry_miss",
    "Unspent Gold Minutes": "unspent_gold_minutes", "Comeback Gold": "comeback_gold",
}
INSPECT_SERIES = ("net_worth", "kills", "deaths", "player_damage", "player_healing", "last_hits")


def _stat(p: dict, fs: dict, key: str) -> int:
    """Spelarens siffra från matchens topp, final_stats bara om den saknas helt.

    Topp-värdet stämmer med matchhistoriken och dödsloggen; final_stats kan ligga en eller två över (match
    144606392: 16/0/22 överallt utom final_stats, som säger 1 death). Med `or` blev en nolla därför final_stats.
    """
    value = p.get(key)
    return int(value if value is not None else fs.get(key) or 0)


def _inspect_match(m: dict) -> dict:
    players = []
    for p in m.get("players", []):
        fs = p.get("final_stats") or {}
        samples = sorted(p.get("stats") or [], key=lambda s: s.get("time_stamp_s") or 0)
        custom = fs.get("custom_user_stats") or {}
        players.append({
            "account_id": int(p.get("account_id") or 0),
            "slot": p.get("player_slot"),
            "team": _team(p.get("team")),
            "hero_id": p.get("hero_id"),
            "kills": _stat(p, fs, "kills"),
            "deaths": _stat(p, fs, "deaths"),
            "assists": _stat(p, fs, "assists"),
            "net_worth": _stat(p, fs, "net_worth"),
            "last_hits": int(p.get("last_hits") or 0),
            "denies": int(p.get("denies") or 0),
            "abandon_s": int(p.get("abandon_match_time_s") or 0),
            "final": {k: fs.get(k) or 0 for k in INSPECT_FINAL},
            "custom": {ours: custom[theirs] for theirs, ours in INSPECT_CUSTOM.items() if theirs in custom},
            "items": [
                {"id": it.get("item_id"), "t": int(it.get("game_time_s") or 0), "sold": int(it.get("sold_time_s") or 0)}
                for it in sorted(p.get("items") or [], key=lambda i: i.get("game_time_s") or 0)
                if it.get("item_id")
            ],
            "death_log": [
                {"t": int(d.get("game_time_s") or 0), "killer_slot": d.get("killer_player_slot"),
                 "dead_s": int(d.get("death_duration_s") or 0)}
                for d in p.get("death_details") or []
            ],
            "series": {"t": [int(s.get("time_stamp_s") or 0) for s in samples],
                       **{k: [int(s.get(k) or 0) for s in samples] for k in INSPECT_SERIES}},
        })
    return {
        "match_id": int(m["match_id"]),
        "duration_s": int(m.get("duration_s") or 0),
        "winning_team": _team(m.get("winning_team")),
        "match_mode": m.get("match_mode") or "?",
        "game_mode": m.get("game_mode") or "?",
        "not_scored": bool(m.get("not_scored")),
        "average_badge": [m.get("average_badge_team0") or 0, m.get("average_badge_team1") or 0],
        "banned_hero_ids": list(m.get("banned_hero_ids") or []),
        "objectives": sorted(
            ({"team": _team(o.get("team")), "objective": o.get("team_objective"),
              "t": int(o.get("destroyed_time_s") or 0)}
             for o in m.get("objectives") or [] if o.get("destroyed_time_s")),  # 0 = stod kvar vid matchens slut
            key=lambda o: o["t"],
        ),
        "mid_boss": [
            {"team_killed": _team(b.get("team_killed")), "team_claimed": _team(b.get("team_claimed")),
             "t": int(b.get("destroyed_time_s") or 0)}
            for b in m.get("mid_boss") or []
        ],
        "players": sorted(players, key=lambda p: (p["team"] if p["team"] is not None else 9, p["slot"] or 0)),
    }


class _HtmlToMarkdown(HTMLParser):
    """Steams nyhets-HTML (p, b, i, u, h3, ul/li, br, a, img) till Discord-markdown."""
    MARKS = {"b": "**", "strong": "**", "i": "*", "em": "*", "u": "__"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.MARKS:
            self.out.append(self.MARKS[tag])
        elif tag in ("h1", "h2", "h3", "h4"):
            self.out.append("\n\n**")
        elif tag in ("ul", "ol"):
            self.depth += 1
        elif tag == "li":
            self.out.append("\n" + "  " * max(self.depth - 1, 0) + "- ")
        elif tag in ("p", "div", "br"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.MARKS:
            self.out.append(self.MARKS[tag])
        elif tag in ("h1", "h2", "h3", "h4"):
            self.out.append("**\n")
        elif tag in ("ul", "ol"):
            self.depth = max(self.depth - 1, 0)
            self.out.append("\n")

    def handle_data(self, data):
        self.out.append(data.replace("\n", " "))

    def text(self) -> str:
        md = "".join(self.out)
        md = re.sub(r"(\*\*|__)\s*\1", "", md)  # tomma markeringar
        lines = [line.rstrip() for line in md.split("\n")]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def html_to_markdown(html: str) -> str:
    parser = _HtmlToMarkdown()
    parser.feed(html or "")
    parser.close()
    return parser.text()


class SteamBusy(Exception):
    """Steam svarade 429 på ett uppslag av en anpassad länk."""


class DeadlockAPI:
    def __init__(self, api_key: str | None = None, steam_key: str | None = None):
        self._steam_key = steam_key
        self._steam_transport = None  # testerna sätter en httpx.MockTransport
        headers = {"User-Agent": "deadlock-sverige/0.2"}
        if api_key:
            headers["X-API-KEY"] = api_key
        self._http = httpx.AsyncClient(base_url=BASE_URL, headers=headers, timeout=30)
        self._limit = asyncio.Semaphore(3)
        self._heroes: dict[int, str] | None = None
        self._items: dict[int, dict] | None = None
        self._matches: dict[int, dict] = {}  # avslutade matcher ändras inte: cacha /match-uppslag
        self._vanity: dict[str, int | None] = {}  # anpassade Steam-länkar: fråga Steam högst en gång per namn

    async def close(self) -> None:
        await self._http.aclose()

    async def resolve_vanity(self, name: str) -> int | None:
        """SteamID64 för en anpassad Steam-länk (steamcommunity.com/id/<name>), eller None om profilen saknas.

        Egen förfrågan utan vår X-API-KEY: Deadlock-nyckeln ska aldrig skickas till Steam. Med Steam-nyckel används
        ResolveVanityURL, annars profil-XML:en (hårt begränsad). Svaret cachas per namn och 429 ger SteamBusy.
        Fel nämner aldrig URL:en, eftersom den innehåller Steam-nyckeln och felen loggas.
        """
        key = name.lower()
        if key in self._vanity:
            return self._vanity[key]
        async with httpx.AsyncClient(
            timeout=10, headers={"User-Agent": "deadlock-sverige/0.2"}, transport=self._steam_transport
        ) as http:
            if self._steam_key:
                resp = await http.get(STEAM_RESOLVE_URL, params={"key": self._steam_key, "vanityurl": name, "url_type": 1})
            else:
                resp = await http.get(STEAM_VANITY_URL.format(name=quote(name, safe="")))
        if resp.status_code == 429:
            raise SteamBusy("Steam begränsar uppslag just nu")
        if resp.status_code != 200:
            raise RuntimeError(f"Steam svarade {resp.status_code} på ett länkuppslag")
        if self._steam_key:
            body = resp.json().get("response", {})
            steam64 = int(body["steamid"]) if body.get("success") == 1 and str(body.get("steamid", "")).isdigit() else None
        else:
            m = re.search(r"<steamID64>(\d{17})</steamID64>", resp.text)
            steam64 = int(m.group(1)) if m else None
        self._vanity[key] = steam64
        return steam64

    async def _get(self, path: str, params: dict | None = None, attempts: int = 4, max_wait: int = 60):
        """GET med omförsök vid 429/503/504. Kommandon som användaren väntar på ska ha låg `max_wait`."""
        for attempt in range(attempts):
            async with self._limit:
                resp = await self._http.get(path, params=params)
            if resp.status_code in (429, 503, 504):
                try:
                    wait = int(resp.headers.get("Retry-After", 2**attempt))
                except ValueError:
                    wait = 2**attempt
                wait = min(wait, max_wait)
                log.warning("API sa %s för %s, väntar %ss", resp.status_code, path, wait)
                await asyncio.sleep(wait)
                continue
            resp.raise_for_status()
            return resp.json()
        raise RuntimeError(f"API:et är upptaget: {path}")

    async def match_history(self, account_id: int) -> tuple[list[dict], set[int]]:
        """(matcher som räknas, match_id för matcher som filtrerats bort). Det senare används för att städa
        databasen, så att den alltid speglar det aktuella filtret."""
        data = await self._get(HISTORY_PATH.format(account_id=account_id))
        kept, rejected = [], set()
        for m in data:
            if "match_id" not in m:
                continue
            row = _norm_match(account_id, m)
            if row:
                kept.append(row)
            else:
                rejected.add(m["match_id"])
        return kept, rejected

    async def ranks(self, account_ids: list[int]) -> dict[int, int]:
        """{account_id: badge} för hela gruppen i ett anrop. Skyddade konton utelämnas av API:et."""
        data = await self._get(RANKS_BATCH_PATH, {"account_ids": ",".join(map(str, account_ids))})
        return {r["account_id"]: int(r.get("badge") or 0) for r in data}

    async def hero_stats(self, account_ids: list[int]) -> list[dict]:
        """Hela historiken per spelare och hjälte (standardfilter: normal, ranked+unranked)."""
        data = await self._get(HERO_STATS_PATH, {"account_ids": ",".join(map(str, account_ids))})
        return [
            {
                "account_id": r["account_id"],
                "hero_id": r["hero_id"],
                "games": int(r.get("matches_played") or 0),
                "wins": int(r.get("wins") or 0),
                "kills": int(r.get("kills") or 0),
                "deaths": int(r.get("deaths") or 0),
                "assists": int(r.get("assists") or 0),
            }
            for r in data
        ]

    async def search_players(self, name: str, limit: int = 5) -> list[dict]:
        """Sök Steam-profiler på namn. Returnerar [{account_id, name, matches_30d}]."""
        data = await self._get(STEAM_SEARCH_PATH, {"search_query": name, "limit": limit})
        return [
            {
                "account_id": r["account_id"],
                "name": r.get("personaname", "?"),
                "matches_30d": int(r.get("matches_played_last_30d") or 0),
            }
            for r in data
        ]

    async def mate_stats(self, account_id: int) -> list[dict]:
        """Alla lagkamrater (samma lag, inte motståndare) i hela historiken: [{mate_id, games, wins}]."""
        data = await self._get(MATE_STATS_PATH.format(account_id=account_id))
        return [
            {"mate_id": r["mate_id"], "games": int(r.get("matches_played") or 0), "wins": int(r.get("wins") or 0)}
            for r in data
            if "mate_id" in r
        ]

    async def steam_names(self, account_ids: list[int]) -> dict[int, str]:
        """{account_id: Steam-namn}. Bara det publika visningsnamnet sparas, inget annat ur profilen."""
        if not account_ids:
            return {}
        data = await self._get(STEAM_PROFILES_PATH, {"account_ids": ",".join(map(str, account_ids[:1000]))})
        return {r["account_id"]: r["personaname"] for r in data if r.get("personaname")}

    async def ingest_status(self, account_id: int) -> dict | None:
        """Om någon skickar in matcher för kontot (ingest-verktyget, eller en Steam-vän som kör det).

        {active, friend_active, prioritized, last_upload_at (unix eller None), window_days}.
        None om API:et inte svarar (t.ex. 503 medan uppladdarlistan laddas, eller 403 för skyddade konton).
        """
        try:
            data = await self._get(INGEST_STATUS_PATH.format(account_id=account_id), attempts=2, max_wait=3)
        except httpx.HTTPError:
            return None
        return {
            "active": bool(data.get("active")),
            "friend_active": bool(data.get("friend_active")),
            "prioritized": bool(data.get("prioritized")),
            "last_upload_at": data.get("last_upload_at"),
            "window_days": int(data.get("window_days") or 14),
        }

    async def active_matches(self, account_ids: list[int]) -> list[dict]:
        """Pågående matcher med någon av spelarna. Ser bara topp 200 i Watch-fliken, så tomt svar är normalt.

        Returnerar [{match_id, start_time, match_mode, net_worth: {team: souls}, players: [{account_id, hero_id, team}]}],
        där players bara innehåller de efterfrågade spelarna.
        """
        if not account_ids:
            return []
        wanted = set(account_ids)
        # Används av ett kommando: hellre ett snabbt "API:et svarade inte" än en minuts väntan.
        data = await self._get(ACTIVE_PATH, {"account_ids": ",".join(map(str, account_ids))}, attempts=2, max_wait=3)
        out = []
        for m in data:
            players = [
                {"account_id": p["account_id"], "hero_id": p.get("hero_id"), "team": p.get("team")}
                for p in m.get("players", [])
                if p.get("account_id") in wanted
            ]
            if not players:
                continue
            out.append({
                "match_id": m["match_id"],
                "start_time": int(m.get("start_time") or 0),
                "match_mode": m.get("match_mode_parsed") or MATCH_MODE_NAMES.get(m.get("match_mode"), "?"),
                "net_worth": {0: int(m.get("net_worth_team_0") or 0), 1: int(m.get("net_worth_team_1") or 0)},
                "players": players,
            })
        return out

    async def match_details(self, match_ids: list[int], account_ids: list[int]) -> dict[int, dict]:
        """Slutstatistik för våra spelare i givna matcher, ett anrop för alla.

        Returnerar {match_id: {duration_s, match_mode, players: {account_id: {...}}}}. Matcher som API:et inte
        hunnit analysera saknas i svaret: anroparen får vänta eller nöja sig med matchhistorikens siffror.
        """
        if not match_ids or not account_ids:
            return {}
        data = await self._get(METADATA_BULK_PATH, {
            "match_ids": ",".join(map(str, match_ids)),
            "account_ids": ",".join(map(str, account_ids)),
            "only_filtered_players": "true",
            "include_info": "true",
            "include_player_info": "true",
            "include_player_kda": "true",
            "include_player_final_stats": "true",
            "limit": len(match_ids),
        })
        out = {}
        for m in data:
            players = {}
            for p in m.get("players", []):
                fs = p.get("final_stats") or {}
                hit, missed = int(fs.get("shots_hit") or 0), int(fs.get("shots_missed") or 0)
                players[int(p["account_id"])] = {
                    "team": _team(p.get("team")),
                    "hero_id": p.get("hero_id"),
                    "kills": int(p.get("kills") or 0),
                    "deaths": int(p.get("deaths") or 0),
                    "assists": int(p.get("assists") or 0),
                    "net_worth": int(p.get("net_worth") or 0),
                    "last_hits": int(p.get("last_hits") or 0),
                    "denies": int(p.get("denies") or 0),
                    "level": int(p.get("player_level") or 0),
                    "player_damage": int(fs.get("player_damage") or 0),
                    "damage_taken": int(fs.get("player_damage_taken") or 0),
                    "healing": int(fs.get("player_healing") or 0) + int(fs.get("teammate_healing") or 0),
                    "accuracy": hit / (hit + missed) if hit + missed else None,
                }
            out[int(m["match_id"])] = {
                "duration_s": int(m.get("duration_s") or 0),
                "match_mode": m.get("match_mode") or "?",
                "players": players,
            }
        return out

    async def scoreboard(self, sort_by: str, account_ids: list[int], since: int = 0, min_matches: int = 1) -> list[dict]:
        """Spelarna rangordnade på ett mått (normal, ranked+unranked): [{account_id, value, matches}]."""
        if not account_ids:
            return []
        params = {
            "sort_by": sort_by,
            "account_ids": ",".join(map(str, account_ids)),
            "min_matches": min_matches,
            "limit": len(account_ids),
        }
        if since:
            params["min_unix_timestamp"] = since
        data = await self._get(SCOREBOARD_PATH, params)
        return [
            {"account_id": r["account_id"], "value": float(r.get("value") or 0), "matches": int(r.get("matches") or 0)}
            for r in data
        ]

    async def item_names(self) -> dict[int, dict]:
        """{item_id: {name, tier, slot}} för shop-items. Cachas för hela körningen."""
        if self._items is None:
            try:
                data = await self._get(ITEMS_PATH)
                self._items = {
                    int(i["id"]): {"name": i.get("name", "?"), "tier": i.get("item_tier"), "slot": i.get("item_slot_type")}
                    for i in data
                    if "id" in i
                }
            except Exception:
                log.exception("Kunde inte hämta items")
                return {}
        return self._items

    async def match_full(self, match_id: int) -> dict | None:
        """Hela matchen (alla tolv spelare, med slutbygge) eller None om API:et inte har den.

        {match_id, duration_s, match_mode, winning_team, players: [{account_id, team, hero_id, kills, deaths,
        assists, net_worth, last_hits, player_damage, damage_taken, healing, items: [item_id]}]}
        """
        if match_id in self._matches:
            return self._matches[match_id]
        try:
            data = await self._get(METADATA_BULK_PATH, {
                "match_ids": match_id,
                "include_info": "true",
                "include_player_info": "true",
                "include_player_kda": "true",
                "include_player_items": "true",
                "include_player_final_stats": "true",
                "limit": 1,
            })
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:  # okänd eller ännu inte analyserad match
                return None
            raise
        if not data:
            return None
        m = data[0]
        players = []
        for p in m.get("players", []):
            fs = p.get("final_stats") or {}
            # Slutbygge: köpta och inte sålda, i köpordning, utan dubbletter (uppgraderingar loggas som nya köp)
            items = []
            for it in sorted(p.get("items") or [], key=lambda i: i.get("game_time_s") or 0):
                if not it.get("sold_time_s") and it.get("item_id") not in items:
                    items.append(it.get("item_id"))
            players.append({
                "account_id": int(p["account_id"]),
                "team": _team(p.get("team")),
                "hero_id": p.get("hero_id"),
                "kills": int(p.get("kills") or 0),
                "deaths": int(p.get("deaths") or 0),
                "assists": int(p.get("assists") or 0),
                "net_worth": int(p.get("net_worth") or 0),
                "last_hits": int(p.get("last_hits") or 0),
                "player_damage": int(fs.get("player_damage") or 0),
                "damage_taken": int(fs.get("player_damage_taken") or 0),
                "healing": int(fs.get("player_healing") or 0) + int(fs.get("teammate_healing") or 0),
                "items": items,
            })
        match = {
            "match_id": int(m["match_id"]),
            "duration_s": int(m.get("duration_s") or 0),
            "match_mode": m.get("match_mode") or "?",
            "winning_team": _team(m.get("winning_team")),
            "players": players,
        }
        if len(self._matches) > 200:
            self._matches.clear()
        self._matches[match_id] = match
        return match

    async def item_catalog(self) -> list[dict]:
        """[{item_id, name, tier, slot, cost, image}] för shop-items (~2 MB, hämtas sällan)."""
        data = await self._get(ITEMS_PATH)
        return [
            {
                "item_id": int(i["id"]), "name": i.get("name") or f"Item {i['id']}", "tier": i.get("item_tier"),
                "slot": i.get("item_slot_type"), "cost": i.get("cost"),
                "image": i.get("shop_image_webp") or i.get("shop_image") or i.get("image_webp") or i.get("image"),
            }
            for i in data
            if "id" in i and i.get("shopable", True)
        ]

    async def item_stats(self, hero_id: int | None, min_badge: int | None = None, max_badge: int | None = None,
                         bucket: str | None = None, enemy_hero_id: int | None = None,
                         quick: bool = False) -> list[dict]:
        """Global itemstatistik: [{item_id, wins, losses, matches, avg_buy_time_s}] (+ bucket om `bucket` anges).

        Badge-gränserna filtrerar på matchens snittrank (båda lagen), samma kodning som `badge` (tier·10 + division).
        bucket "enemy_hero" (kräver hero_id): en rad per item och hero i motståndarlaget, så att varje köp räknas en
        gång per fiende. bucket "hero" utan hero_id: en rad per item och köpande hero.
        `enemy_hero_id`: bara matcher där den heron var fiende (`enemy_hero_ids`), raderna får den som bucket, alltså
        samma form som en bucket ur "enemy_hero". Mycket lättare för API:et än alla fiender på en gång: den frågan gav
        upprepade 504 i drift 2026-12-20, så använd inte den. `quick`: när någon väntar på svaret, ger upp efter två korta försök.
        """
        params = {"hero_id": hero_id} if hero_id else {}
        if bucket:
            params["bucket"] = bucket
        if enemy_hero_id:
            params["enemy_hero_ids"] = enemy_hero_id
        if min_badge:
            params["min_average_badge"] = min_badge
        if max_badge:
            params["max_average_badge"] = max_badge
        data = await (self._get(ITEM_STATS_PATH, params, attempts=2, max_wait=5) if quick
                      else self._get(ITEM_STATS_PATH, params))
        if enemy_hero_id:
            data = [{**r, "bucket": enemy_hero_id} for r in data or []]
            bucket = "enemy_hero"
        return [
            {
                "item_id": int(r["item_id"]), "wins": int(r.get("wins") or 0), "losses": int(r.get("losses") or 0),
                "matches": int(r.get("matches") or 0), "avg_buy_time_s": float(r.get("avg_buy_time_s") or 0),
                **({"bucket": int(r.get("bucket") or 0)} if bucket else {}),
            }
            for r in data or []
            if "item_id" in r
        ]

    async def match_rosters(self, match_ids: list[int]) -> dict[int, list[dict]]:
        """Alla spelare i matcherna: {match_id: [{account_id, team, hero_id, kills, deaths, assists}]}.

        Bulk-metadata med bara spelarinfo: ~0,36 MB lästa per match (×2,7 i kvoten, alltså ~1 MB), mätt 2026-12-05.
        Matcher som API:et inte har än saknas i svaret. Högst ROSTER_BATCH matcher per anrop.
        """
        if not match_ids:
            return {}
        data = await self._get(METADATA_BULK_PATH, {
            "match_ids": ",".join(str(m) for m in match_ids), "limit": len(match_ids),
            "include_player_info": "true", "include_player_kda": "true",
        })
        out = {}
        for m in data or []:
            players = []
            for p in m.get("players") or []:
                if not p.get("account_id"):
                    continue
                players.append({
                    "account_id": int(p["account_id"]), "team": _team(p.get("team")), "hero_id": p.get("hero_id"),
                    "kills": p.get("kills") or 0, "deaths": p.get("deaths") or 0, "assists": p.get("assists") or 0,
                })
            if players:
                out[int(m["match_id"])] = players
        return out

    async def match_inspect(self, match_id: int, attempts: int = 2, max_wait: int = 5) -> dict | None:
        """All statistik API:et har om en match, komprimerad till det hemsidans matchsida visar.

        ~0,6 MB lästa ur kvoten (tidsserierna är det mesta), ~40 kB sparat. None om API:et inte har matchen än.
        Format: se `_inspect_match`. Låga `attempts`/`max_wait` eftersom en besökare väntar.
        """
        try:
            data = await self._get(METADATA_BULK_PATH, {
                "match_ids": match_id, "limit": 1,
                "include_info": "true", "include_more_info": "true", "include_objectives": "true",
                "include_mid_boss": "true", "include_player_info": "true", "include_player_items": "true",
                "include_player_stats": "true", "include_player_final_stats": "true",
                "include_player_death_details": "true",
            }, attempts=attempts, max_wait=max_wait)
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return None
            raise
        return _inspect_match(data[0]) if data else None

    async def patches(self) -> list[dict]:
        """Senaste patcharna, nyast först: [{link, title, published (unix), body (Discord-markdown)}]."""
        data = await self._get(PATCHES_PATH)
        out = []
        for p in data:
            if not p.get("link"):
                continue
            try:
                published = int(datetime.fromisoformat(p["pub_date"].replace("Z", "+00:00")).timestamp())
            except (KeyError, ValueError, AttributeError):
                published = 0
            out.append({
                "link": p["link"],
                "title": (p.get("title") or "Namnlös patch").strip(),
                "published": published,
                "body": html_to_markdown(p.get("content", "")),
            })
        return sorted(out, key=lambda p: p["published"], reverse=True)

    async def hero_catalog(self) -> list[dict]:
        """[{hero_id, name, image, color}] för aktiva hjältar. Bilderna är publika URL:er."""
        data = await self._get(HEROES_PATH, {"only_active": "true"})
        out = []
        for h in data:
            if "id" not in h:
                continue
            images, colors = h.get("images") or {}, h.get("colors") or {}
            out.append({
                "hero_id": int(h["id"]), "name": h.get("name") or f"Hjälte {h['id']}",
                "image": images.get("icon_image_small_webp") or images.get("icon_image_small"),
                "color": colors.get("style_hex"),
            })
        return out

    async def hero_names(self) -> dict[int, str]:
        if self._heroes is None:
            try:
                data = await self._get(HEROES_PATH, {"only_active": "true"})
                self._heroes = {h["id"]: h.get("name", f"Hjälte {h['id']}") for h in data if "id" in h}
            except Exception:
                log.exception("Kunde inte hämta hjältenamn")
                return {}
        return self._heroes
