"""Hemsidan: medlemsstatistik. Offentligt som standard, utom för den som valt privat via /synlighet.

Läser databasen genom `stats.site_*`, som filtrerar på members.public_stats i SQL (offentligt som standard). API-anrop:
matchsidan hämtar en match första gången någon öppnar den (och item-katalogen om boten inte hunnit hämta den) och
Steam-namn för spelare som saknar namn; spelarsidan hämtar en spelares historik högst en gång i timmen. Allt cachas.
Använd aldrig `stats.all_members()` eller rankningarna för boten här: de tar inte hänsyn till den som valt privat.

Andra spelare än medlemmar (motståndare, lagkamrater utanför servern) visas med namn och egen sida: ägarens beslut
2026-12-05. Medlemmar som valt privat visas fortfarande bara som sin hero.

Utveckling: flask --app web.app run --debug   (från projektroten)
Drift:      gunicorn -b 0.0.0.0:8000 web.app:app   (se docker-compose.yml)
"""
import asyncio
import logging
import re
import sys
import time
from pathlib import Path

from flask import Flask, abort, redirect, render_template, request, url_for

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db  # noqa: E402
import stats  # noqa: E402
from deadlock_api import MATCH_MODE_NAMES, DeadlockAPI, rank_image_url  # noqa: E402
from web import match_view  # noqa: E402

log = logging.getLogger(__name__)

PERIODS = {"vecka": "Senaste veckan", "månad": "Senaste 30 dagarna", "totalt": "All time"}
DEFAULT_PERIOD = "månad"


def rel_time(ts: int | None, now: int | None = None) -> str:
    """Unix-tid till "för 3 timmar sedan"."""
    if not ts:
        return "aldrig"
    delta = max((now or int(time.time())) - int(ts), 0)
    for size, one, many in ((86400 * 365, "år", "år"), (86400 * 30, "månad", "månader"), (86400 * 7, "vecka", "veckor"),
                            (86400, "dag", "dagar"), (3600, "timme", "timmar"), (60, "minut", "minuter")):
        if delta >= size:
            n = delta // size
            return f"för {n} {one if n == 1 else many} sedan"
    return "nyss"


MATCHES_PER_PAGE = 25


def hero_slug(name: str) -> str:
    """"Mo & Krill" -> "mo-krill": heroes adresseras med namn på hemsidan, inte med API:ets ID."""
    return re.sub(r"[^0-9a-zåäö]+", "-", name.lower()).strip("-")


def match_row(g: dict) -> dict:
    """Snabbstatistik för en rad i matchlistan: lagets K/D/A, souls per minut och vem som bar (flest kills + assists)."""
    minutes = max(g["duration_s"], 60) / 60
    players = [{**p, "spm": round(p["net_worth"] / minutes)} for p in g["players"]]
    team = {k: sum(p[k] for p in players) for k in ("kills", "deaths", "assists")}
    carry = max(players, key=lambda p: (p["kills"] + p["assists"], -p["deaths"])) if len(players) > 1 else None
    return {**g, "players": players, "team": team, "carry": carry["account_id"] if carry else None}


def rates(row: dict) -> dict:
    """Lägger till vinstprocent, K/D och KDA. Kvoter visas bara från MIN_GAMES_RATE matcher, som i boten."""
    games = row["games"]
    enough = games >= stats.MIN_GAMES_RATE
    return {
        **row,
        "losses": games - row["wins"],
        "winrate": round(100 * row["wins"] / games) if games else None,
        "kd": row["kills"] / max(row["deaths"], 1) if games else None,
        "kda": (row["kills"] + row["assists"]) / max(row["deaths"], 1) if games else None,
        "rated": enough,
    }


def toplists(members: list[dict]) -> list[dict]:
    rated = [m for m in members if m["rated"]]
    played = [m for m in members if m["games"]]
    lists = [
        ("Högst winrate", "Vinner mer än de förlorar. Ovanligt.", sorted(rated, key=lambda m: (-m["winrate"], -m["games"])),
         lambda m: f"{m['winrate']} %"),
        ("Bäst K/D", "Dödar mer än de dör", sorted(rated, key=lambda m: (-m["kd"], -m["games"])),
         lambda m: f"{m['kd']:.2f}"),
        ("Flest matcher", "Någon borde kolla hur de mår", sorted(played, key=lambda m: (-m["games"], -m["wins"])),
         lambda m: str(m["games"])),
        # Per match, inte totalt: totalen vinner alltid den som spelar mest.
        ("Feeder", "Flest deaths per match. Fiendelaget tackar",
         sorted(rated, key=lambda m: (-m["deaths"] / m["games"], -m["games"])),
         lambda m: f"{m['deaths'] / m['games']:.1f}/match"),
    ]
    return [{"title": t, "subtitle": s, "rows": [(m, fmt(m)) for m in rows[:3]]} for t, s, rows, fmt in lists]


def fetch_match(match_id: int) -> tuple[dict | None, str | None]:
    """(matchdata, felorsak). Hämtar från API:et och cachar. Körs bara för matcher som en offentlig medlem spelat."""
    async def run():
        api = DeadlockAPI()
        try:
            if not stats.item_catalog():
                await stats.refresh_items(api, force=True)
            return await api.match_inspect(match_id)
        finally:
            await api.close()
    try:
        data = asyncio.run(run())
    except Exception:
        log.exception("Matchhämtning misslyckades för %s", match_id)
        return None, "error"
    if data is None:
        return None, "pending"
    stats.cache_match(match_id, data)
    return data, None


def run_api(work):
    """Kör `work(api)` mot en ny API-klient. Hemsidan är synkron, API-klienten asynkron."""
    async def run():
        api = DeadlockAPI()
        try:
            return await work(api)
        finally:
            await api.close()
    return asyncio.run(run())


def player_names(account_ids: list[int]) -> dict[int, str]:
    """Steam-namn ur databasen; de som saknas hämtas i ett anrop (best effort) och sparas."""
    names = stats.steam_name_map(account_ids)
    missing = [a for a in account_ids if a not in names]
    if missing:
        try:
            fetched = run_api(lambda api: api.steam_names(missing))
        except Exception:
            log.exception("Steam-namn till matchsidan misslyckades")
            fetched = {}
        stats.save_steam_names(fetched)
        names.update(fetched)
    return names


def create_app() -> Flask:
    app = Flask(__name__)
    app.json.ensure_ascii = False
    db.init()  # skapar saknade tabeller och kolumner om hemsidan startar före boten

    app.jinja_env.filters["rel_time"] = rel_time
    app.jinja_env.filters["clock"] = lambda s: f"{int(s) // 60}:{int(s) % 60:02d}"
    app.jinja_env.filters["short"] = match_view.short

    @app.context_processor
    def helpers():
        heroes = stats.hero_catalog()
        return {
            "rank_label": stats.rank_label,
            "rank_image": rank_image_url,
            "hero": lambda hid: heroes.get(hid) or {"name": f"Hero #{hid}", "image": None, "color": None},
            "hero_url": lambda hid: url_for("hero", slug=hero_slug(heroes[hid]["name"])) if hid in heroes else None,
            "mode_name": lambda m: MATCH_MODE_NAMES.get(m, "Match"),
            "member_name": lambda m: m.get("name") or "Namnlös spelare",
            "min_games": stats.MIN_GAMES_RATE,
            "nemesis_min": stats.NEMESIS_MIN_GAMES,
            "hero_nemesis_min": stats.HERO_NEMESIS_MIN_GAMES,
        }

    @app.get("/")
    def index():
        period = request.args.get("period", DEFAULT_PERIOD)
        if period not in PERIODS:
            period = DEFAULT_PERIOD
        members = [rates(m) for m in stats.site_members(stats.since_ts(period))]
        return render_template(
            "index.html", members=members, toplists=toplists(members), period=period, periods=PERIODS,
            totals={k: sum(m[k] for m in members) for k in ("games", "wins", "kills", "deaths")},
        )

    @app.get("/matcher")
    def matches():
        page = max(1, request.args.get("sida", 1, type=int) or 1)
        rows = stats.site_recent_matches(limit=MATCHES_PER_PAGE + 1, offset=(page - 1) * MATCHES_PER_PAGE)
        games = [match_row(g) for g in rows[:MATCHES_PER_PAGE]]
        if page > 1 and not games:
            abort(404)
        return render_template("matches.html", games=games, page=page, has_next=len(rows) > MATCHES_PER_PAGE)

    @app.get("/heroes")
    def heroes():
        period = request.args.get("period", "totalt")
        if period not in PERIODS:
            period = "totalt"
        catalog = stats.hero_catalog()
        played = [rates(h) for h in stats.site_heroes(stats.since_ts(period)) if h["hero_id"] in catalog]
        seen = {h["hero_id"] for h in played}
        unplayed = sorted((h for h in catalog.values() if h["hero_id"] not in seen), key=lambda h: h["name"])
        return render_template("heroes.html", played=played, unplayed=unplayed, period=period, periods=PERIODS)

    @app.get("/hero/<slug>")
    def hero(slug: str):
        catalog = stats.hero_catalog()
        if slug.isdigit() and int(slug) in catalog:  # gamla eller handskrivna länkar med ID
            return redirect(url_for("hero", slug=hero_slug(catalog[int(slug)]["name"])), 301)
        info = next((h for h in catalog.values() if hero_slug(h["name"]) == slug), None)
        if info is None:
            abort(404)
        period = request.args.get("period", "totalt")
        if period not in PERIODS:
            period = "totalt"
        since, public = stats.since_ts(period), set(stats.public_member_names())
        data = stats.site_hero(info["hero_id"], since)
        against = stats.hero_nemeses(public, since)["all"].get(info["hero_id"])
        matchups = stats.hero_matchups(public, info["hero_id"], since)
        players = [rates(p) for p in data["players"]]
        total = rates({k: sum(p[k] for p in players) for k in ("games", "wins", "kills", "deaths", "assists")})
        return render_template("hero.html", info=info, players=players, recent=data["recent"], total=total, against=against,
                               matchups=matchups, matchup_min=stats.HERO_MATCHUP_MIN_GAMES, period=period, periods=PERIODS)

    @app.get("/medlem/<int:account_id>")
    def member(account_id: int):
        m = stats.site_member(account_id)
        if m is None:
            abort(404)  # finns inte eller är privat: samma svar, så att ingen kan pröva sig fram
        m["total"] = rates(m["total"])
        m["week"] = rates(m["week"])
        m["heroes"] = [rates(h) for h in m["heroes"]]
        m["partners"] = [rates({**p, "kills": 0, "deaths": 0, "assists": 0}) for p in m["partners"]]
        public = set(stats.public_member_names())
        m["nemesis"] = stats.nemeses(public, account_id=account_id, limit=5)
        m["hero_nemesis"] = stats.hero_nemeses(public, account_id=account_id, limit=5)
        return render_template("member.html", m=m)

    @app.get("/match/<int:match_id>")
    def match(match_id: int):
        info = stats.site_match(match_id)
        if info is None:
            abort(404)  # ingen offentlig medlem spelade: sidan är ingen allmän matchtjänst
        data, problem = info["cached"], None
        if data is None:
            data, problem = fetch_match(match_id)
        if data is None:
            return render_template("match_pending.html", info=info, problem=problem), 200
        private = stats.private_member_accounts()
        others = [p["account_id"] for p in data["players"]
                  if p["account_id"] and p["account_id"] not in info["public"] and p["account_id"] not in private]
        view = match_view.build(data, info["public"], stats.hero_catalog(), stats.item_catalog(),
                                names=player_names(others), hidden=private)
        return render_template("match.html", v=view, info=info)

    @app.get("/spelare/<int:account_id>")
    def player(account_id: int):
        if account_id in stats.public_member_names():
            return redirect(url_for("member", account_id=account_id))
        if not stats.site_player_allowed(account_id):
            abort(404)  # bara spelare ur matcher som hemsidan visat; privata medlemmar aldrig
        try:
            data = stats.cached_player(account_id) or run_api(lambda api: stats.fetch_player(api, account_id))
        except Exception:
            log.exception("Spelaruppslag misslyckades för %s", account_id)
            return render_template("player.html", p=None, account_id=account_id), 200
        p = stats.player_summary(data, stats.public_member_names())
        p["total"] = rates(p["total"])
        p["heroes"] = [rates(h) for h in p["heroes"]]
        return render_template("player.html", p=p, account_id=account_id)

    @app.errorhandler(404)
    def not_found(_):
        return render_template("404.html"), 404

    return app


app = create_app()
