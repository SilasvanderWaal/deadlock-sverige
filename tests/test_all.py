"""Testsvit: falsk API-klient, mockade Discord-objekt och en tillfällig databas. Ingen nätverkstrafik.

Kör: python tests/test_all.py            (alla tester)
     python tests/test_all.py bet stack  (bara tester vars namn innehåller något av orden)

Den falska klienten ärver DeadlockAPI och byter bara ut `_get`, så att den riktiga parsningen av API-svaren
(filter, utfallsregler, lagnamn) testas. Svaren är förenklade kopior av riktiga svar från scripts/probe.py.
"""
import asyncio
import base64
import atexit
import inspect
import os
import shutil
import struct
import sys
import tempfile
import time
import traceback
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Måste sättas före första import av config: inställningarna läses en gång vid import, och .env skriver inte
# över variabler som redan finns. Testerna får aldrig röra den riktiga databasen.
TMP = tempfile.mkdtemp(prefix="forbund-test-")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
os.environ["DB_PATH"] = os.path.join(TMP, "test.db")
for var in ("MATCH_CHANNEL_ID", "REPORT_CHANNEL_ID", "PATCH_CHANNEL_ID", "PROFILE_FORUM_ID", "GUILD_ID"):
    os.environ[var] = ""

import db  # noqa: E402
import deadlock_api  # noqa: E402
import stats  # noqa: E402
from config import settings  # noqa: E402

assert settings.db_path.startswith(TMP), "testerna pekar på fel databas"

NOW = int(time.time())
HOUR = 3600

# Discord-id och konto-id för testmedlemmar
ALVA, BO, CLEO, DAN = 1001, 1002, 1003, 1004
ACC = {ALVA: 501, BO: 502, CLEO: 503, DAN: 504}


# --- hjälpmedel --------------------------------------------------------------

class FakeAPI(deadlock_api.DeadlockAPI):
    """Riktig parsning, falska svar. `responses` är {sökväg: svar eller funktion(params) -> svar}."""

    def __init__(self, responses: dict | None = None):
        super().__init__()
        self.responses = responses or {}
        self.calls: list[tuple[str, dict | None]] = []

    async def _get(self, path, params=None, attempts=4, max_wait=60):
        self.calls.append((path, params))
        if path not in self.responses:
            raise AssertionError(f"oväntat API-anrop: {path}")
        r = self.responses[path]
        return r(params) if callable(r) else r


def reset_db():
    if os.path.exists(settings.db_path):
        os.remove(settings.db_path)
    db.init()


def add_members(*discord_ids):
    for d in discord_ids:
        stats.link(d, ACC[d])


def add_match(discord_id, match_id, *, team=0, won=1, start=None, duration=1800, hero=1, kills=5, deaths=3,
              assists=7, net_worth=30000, mode=1):
    """Lägger en rad i matches direkt (för tester som inte gäller API-parsningen)."""
    with db.connect() as c:
        c.execute(
            "INSERT OR REPLACE INTO matches (match_id, account_id, start_time, hero_id, team, match_mode, kills, "
            "deaths, assists, won, duration_s, net_worth) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (match_id, ACC[discord_id], start if start is not None else NOW - HOUR, hero, team, mode, kills,
             deaths, assists, won, duration, net_worth),
        )


def history_row(match_id, *, outcome=1, team=0, result=None, game_mode=1, match_mode=1, start=None, hero=1):
    """En rad som /v1/players/{id}/match-history ger den."""
    return {
        "match_id": match_id, "start_time": start or NOW - HOUR, "hero_id": hero, "player_team": team,
        "match_result": team if result is None else result, "player_match_outcome": outcome,
        "game_mode": game_mode, "match_mode": match_mode, "player_kills": 4, "player_deaths": 2,
        "player_assists": 9, "match_duration_s": 1900, "net_worth": 25000,
    }


def bulk_player(discord_id, team, **kw):
    """En spelare som /v1/matches/metadata (bulk) ger den: lag som namn, statistik under final_stats."""
    return {
        "account_id": ACC[discord_id], "team": f"Team{team}", "hero_id": kw.get("hero", 2),
        "kills": kw.get("kills", 6), "deaths": kw.get("deaths", 4), "assists": kw.get("assists", 8),
        "net_worth": 31000, "last_hits": 120, "denies": 10, "player_level": 30,
        "final_stats": {"player_damage": kw.get("damage", 20000), "player_damage_taken": 15000,
                        "player_healing": 500, "teammate_healing": 0, "shots_hit": 300, "shots_missed": 700},
    }


def interaction(user_id):
    i = MagicMock()
    i.user.id = user_id
    i.user.mention = f"<@{user_id}>"
    i.response.send_message = AsyncMock()
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    return i


def sent_text(mock) -> str:
    call = mock.call_args
    return call.args[0] if call.args else call.kwargs.get("content", "")


# --- parsning och grunddata ---------------------------------------------------

def test_parse_account_id():
    assert stats.parse_account_id("1125305672") == 1125305672
    assert stats.parse_account_id(" 76561199085571400 ") == 76561199085571400 - 76561197960265728
    assert stats.parse_account_id("https://steamcommunity.com/profiles/76561199085571400/") == 1125305672
    assert stats.parse_account_id("https://steamcommunity.com/id/vanity") is None
    assert stats.parse_account_id("0") is None
    assert stats.parse_account_id("abc") is None


def test_rank_label_and_image():
    assert stats.rank_label(0) == "Unranked"
    assert stats.rank_label(None) == "Unranked"
    assert stats.rank_label(11) == "Initiate 1"
    assert stats.rank_label(36) == "Acolyte 6"
    assert stats.rank_label(116) == "Eternus 6"
    assert stats.rank_label(999) == "Okänd rank"
    assert deadlock_api.rank_image_url(0) is None
    assert deadlock_api.rank_image_url(73).endswith("/ranks/7/3/image")
    assert deadlock_api.rank_image_url(77) is None  # division 7 finns inte


def test_team_names():
    assert deadlock_api._team("Team1") == 1
    assert deadlock_api._team(0) == 0
    assert deadlock_api._team(None) is None


async def test_history_filter_and_outcomes():
    reset_db()
    add_members(ALVA)
    rows = [
        history_row(1, outcome=1),                         # vinst
        history_row(2, outcome=2),                         # förlust
        history_row(3, outcome=3),                         # bestraffad = förlust
        history_row(4, outcome=0, team=1, result=1),       # före fältet fanns: härled, vinst
        history_row(5, outcome=5, team=0, result=1),       # ej poängsatt: härled, förlust
        history_row(6, outcome=5, team=0, result=None) | {"match_result": 7},  # okänt resultat: räknas inte
        history_row(7, game_mode=4),                       # Street Brawl: räknas aldrig
        history_row(8, match_mode=2),                      # annat matchläge: räknas inte
    ]
    path = deadlock_api.HISTORY_PATH.format(account_id=ACC[ALVA])
    api = FakeAPI({path: rows})
    assert await stats.refresh_history(api, ACC[ALVA]) == 5
    with db.connect() as c:
        won = {r["match_id"]: r["won"] for r in c.execute("SELECT match_id, won FROM matches")}
    assert won == {1: 1, 2: 0, 3: 0, 4: 1, 5: 0}, won


async def test_history_removes_rows_the_filter_rejects():
    reset_db()
    add_members(ALVA)
    add_match(ALVA, 7)  # sparad av en äldre version innan Street Brawl filtrerades
    path = deadlock_api.HISTORY_PATH.format(account_id=ACC[ALVA])
    await stats.refresh_history(FakeAPI({path: [history_row(7, game_mode=4), history_row(9)]}), ACC[ALVA])
    with db.connect() as c:
        assert [r[0] for r in c.execute("SELECT match_id FROM matches")] == [9]


def test_migration_adds_columns_to_old_database():
    if os.path.exists(settings.db_path):
        os.remove(settings.db_path)
    with db.connect() as c:  # matches och ranks som de såg ut innan team, match_mode och announced_badge
        c.execute("CREATE TABLE matches (match_id INTEGER, account_id INTEGER, start_time INTEGER, hero_id INTEGER, "
                  "kills INTEGER, deaths INTEGER, assists INTEGER, won INTEGER, duration_s INTEGER, "
                  "net_worth INTEGER, PRIMARY KEY (match_id, account_id))")
        c.execute("CREATE TABLE ranks (account_id INTEGER PRIMARY KEY, badge INTEGER, updated_at INTEGER)")
        c.execute("INSERT INTO ranks VALUES (501, 42, 100)")
    db.init()
    db.init()  # ska gå att köra igen
    with db.connect() as c:
        cols = {r["name"] for r in c.execute("PRAGMA table_info(matches)")}
        assert {"team", "match_mode"} <= cols
        assert "announced_badge" in {r["name"] for r in c.execute("PRAGMA table_info(ranks)")}
        assert c.execute("SELECT badge FROM rank_history WHERE account_id = 501").fetchone()[0] == 42


def test_html_to_markdown():
    md = deadlock_api.html_to_markdown(
        "<h3>Hjältar</h3><ul><li><b>Haze</b>: skada minskad</li><li>Kelvin<br>ny förmåga</li></ul><p>Slut</p>"
    )
    assert "**Hjältar**" in md
    assert "- **Haze**: skada minskad" in md
    assert "Slut" in md
    assert "\n\n\n" not in md
    assert deadlock_api.html_to_markdown("") == ""


# --- streaks, stackar och duos -----------------------------------------------

def test_runs():
    r = stats._runs([(1, 1), (2, 1), (3, 0), (4, 0), (5, 0), (6, 1)])
    assert r["current"] == 1
    assert r["longest_win"] == 2
    assert r["longest_loss"] == 3
    assert (r["loss_from"], r["loss_to"]) == (3, 5)
    assert stats._runs([])["current"] == 0


def test_stacks_ignore_members_on_opposing_teams():
    reset_db()
    add_members(ALVA, BO, CLEO)
    for mid, won in ((10, 1), (11, 1), (12, 0)):  # Alva och Bo i samma lag
        add_match(ALVA, mid, team=0, won=won, start=NOW - mid * HOUR)
        add_match(BO, mid, team=0, won=won, start=NOW - mid * HOUR)
    add_match(CLEO, 10, team=1, won=0, start=NOW - 10 * HOUR)  # Cleo mötte dem: ingen stack
    s = stats.stacks()
    assert len(s) == 1
    assert s[0]["discord_ids"] == (ALVA, BO)
    assert (s[0]["games"], s[0]["wins"]) == (3, 2)
    assert s[0]["streak"] == 2  # match 10 och 11 är nyast, båda vinster
    assert [d["discord_id"] for d in stats.duo_partners(ACC[ALVA])] == [BO]
    assert stats.duo_partners(ACC[CLEO]) == []


# --- matchflödet -------------------------------------------------------------

def live_cog(api):
    from cogs.live import Live
    cog = Live.__new__(Live)  # utan __init__: inget bakgrundsjobb startas
    cog.bot = MagicMock()
    cog.bot.api = api
    return cog


def feed_api(bulk):
    return FakeAPI({
        deadlock_api.METADATA_BULK_PATH: bulk,
        deadlock_api.HEROES_PATH: [{"id": 1, "name": "Haze"}, {"id": 2, "name": "Kelvin"}],
    })


async def test_feed_includes_stack_members_whose_history_is_late():
    """Regression 2026-11-28: bara den medlem vars historik kom först kom med i inlägget."""
    reset_db()
    add_members(ALVA, BO, CLEO, DAN)
    add_match(ALVA, 77, team=0, won=1)  # bara Alvas historik har kommit in
    bulk = [{"match_id": 77, "duration_s": 1800, "match_mode": "Ranked", "players": [
        bulk_player(ALVA, 0), bulk_player(BO, 0), bulk_player(CLEO, 0),
        bulk_player(DAN, 1),  # motståndare: hör till ett annat inlägg
    ]}]
    channel = MagicMock(send=AsyncMock())
    await live_cog(feed_api(bulk)).post_matches(channel, list(ACC.values()))
    assert channel.send.call_count == 1
    embed = channel.send.call_args.kwargs["embed"]
    text = " ".join(f.value for f in embed.fields)
    for d in (ALVA, BO, CLEO):
        assert f"<@{d}>" in text, f"{d} saknas i inlägget"
    assert f"<@{DAN}>" not in text
    assert any(f.name == "Carry" for f in embed.fields)

    # Bos historik kommer senare: samma (match, lag) får inte postas igen
    add_match(BO, 77, team=0, won=1)
    channel.send.reset_mock()
    await live_cog(feed_api(bulk)).post_matches(channel, list(ACC.values()))
    assert channel.send.call_count == 0


async def test_feed_waits_for_details_then_posts_basic_numbers():
    reset_db()
    add_members(ALVA)
    add_match(ALVA, 80, start=NOW - 2400, duration=1800)  # slutade för 10 minuter sedan
    channel = MagicMock(send=AsyncMock())
    await live_cog(feed_api([])).post_matches(channel, [ACC[ALVA]])
    assert channel.send.call_count == 0, "ska vänta på detaljstatistik"

    add_match(ALVA, 80, start=NOW - 2 * HOUR, duration=1800)  # slutade för 1,5 timme sedan
    await live_cog(feed_api([])).post_matches(channel, [ACC[ALVA]])
    assert channel.send.call_count == 1
    assert "Detaljstatistik saknades" in channel.send.call_args.kwargs["embed"].footer.text


async def test_feed_posts_both_teams_when_members_meet():
    reset_db()
    add_members(ALVA, BO)
    add_match(ALVA, 90, team=0, won=1)
    add_match(BO, 90, team=1, won=0)
    bulk = [{"match_id": 90, "duration_s": 1800, "match_mode": "Unranked",
             "players": [bulk_player(ALVA, 0), bulk_player(BO, 1)]}]
    channel = MagicMock(send=AsyncMock())
    await live_cog(feed_api(bulk)).post_matches(channel, [ACC[ALVA], ACC[BO]])
    titles = sorted(c.kwargs["embed"].title.split(":")[0] for c in channel.send.call_args_list)
    assert titles == ["Förlust", "Vinst"]


def test_feed_skips_old_matches():
    reset_db()
    add_members(ALVA)
    add_match(ALVA, 95, start=NOW - 10 * HOUR)
    assert stats.unposted_matches() == []


def test_rank_changes_baseline_is_silent():
    reset_db()
    add_members(ALVA)
    with db.connect() as c:
        c.execute("INSERT INTO ranks (account_id, badge, updated_at) VALUES (?, 0, ?)", (ACC[ALVA], NOW))
    assert stats.rank_changes() == []  # första gången: tyst baslinje
    with db.connect() as c:
        c.execute("UPDATE ranks SET badge = 43 WHERE account_id = ?", (ACC[ALVA],))
    changes = stats.rank_changes()
    assert [(ch["old"], ch["new"]) for ch in changes] == [(0, 43)]
    from cogs.live import rank_message
    assert "Placement klar" in rank_message(changes[0])
    stats.mark_rank_announced(ACC[ALVA], 43)
    assert stats.rank_changes() == []


# --- ekonomi -----------------------------------------------------------------

def test_bets_validation_and_debit():
    reset_db()
    add_members(ALVA, BO)
    try:
        stats.place_bet(ALVA, ALVA, 0, 100)
        raise AssertionError("vad på egen förlust ska nekas")
    except stats.BetError:
        pass
    bet = stats.place_bet(ALVA, BO, 1, 100, now=NOW)
    assert bet["balance"] == stats.START_BALANCE - 100
    assert bet["odds"] == round(stats.HOUSE_MARGIN / 0.5, 2)  # för få matcher: 50/50
    for args in ((ALVA, BO, 0, 50), (ALVA, 9999, 1, 50), (BO, ALVA, 1, 10**6), (BO, ALVA, 1, 1)):
        try:
            stats.place_bet(*args, now=NOW)
            raise AssertionError(f"ska nekas: {args}")
        except stats.BetError:
            pass
    assert stats.balance(BO) == stats.START_BALANCE  # nekade vad debiteras inte


def test_bets_settle_only_on_match_started_after_bet():
    reset_db()
    add_members(ALVA, BO)
    stats.place_bet(ALVA, BO, 1, 100, now=NOW)
    add_match(BO, 1, won=1, start=NOW - 600)  # pågick redan när vadet lades
    assert stats.settle_bets(now=NOW + 60) == []
    add_match(BO, 2, won=1, start=NOW + 300)
    settled = stats.settle_bets(now=NOW + 3000)
    assert [(s["status"], s["match"]["match_id"]) for s in settled] == [("won", 2)]
    assert stats.balance(ALVA) == stats.START_BALANCE - 100 + settled[0]["payout"]
    assert stats.settle_bets(now=NOW + 4000) == []  # avgörs bara en gång


def test_bets_refund_after_expiry_and_loss():
    reset_db()
    add_members(ALVA, BO, CLEO)
    stats.place_bet(ALVA, BO, 1, 200, now=NOW)
    stats.place_bet(CLEO, ALVA, 1, 100, now=NOW)
    add_match(ALVA, 3, won=0, start=NOW + 60)
    result = {s["bettor_id"]: s["status"] for s in stats.settle_bets(now=NOW + stats.BET_EXPIRY)}
    assert result == {ALVA: "refunded", CLEO: "lost"}
    assert stats.balance(ALVA) == stats.START_BALANCE
    assert stats.balance(CLEO) == stats.START_BALANCE - 100


def test_bets_over_under_line_and_odds():
    reset_db()
    add_members(ALVA, BO)
    # Få matcher: standardlinjer och 50/50
    assert stats.bet_line(ACC[BO], "deaths", NOW) == stats.BET_MARKETS["deaths"]["default"]
    assert stats.odds_for(ACC[BO], 1, NOW, "deaths") == round(stats.HOUSE_MARGIN / 0.5, 2)
    for i, deaths in enumerate((2, 4, 6, 8, 9, 10)):
        add_match(BO, 100 + i, deaths=deaths, kills=5, duration=1800 + i, start=NOW - (i + 1) * HOUR)
    assert stats.bet_line(ACC[BO], "deaths", NOW) == 7.5  # median 7, avrundad till x.5
    assert stats.odds_for(ACC[BO], 1, NOW, "deaths") == round(stats.HOUSE_MARGIN / 0.5, 2)  # 3 av 6 över
    assert stats.bet_line(ACC[BO], "kills", NOW) == 5.5
    assert stats.odds_for(ACC[BO], 1, NOW, "kills") == round(stats.HOUSE_MARGIN / 0.25, 2)  # aldrig över: golvet
    assert stats.odds_for(ACC[BO], 0, NOW, "kills") == round(stats.HOUSE_MARGIN / 0.75, 2)  # alltid under: taket
    assert stats.bet_line(ACC[BO], "length", NOW) == 30.5
    assert stats.bet_line(ACC[BO], "win", NOW) is None
    assert [m["kind"] for m in stats.bet_menu(ACC[BO], NOW)] == ["win", "deaths", "kills", "length"]
    assert stats.bet_text("deaths", 1, 7.5) == "över 7.5 deaths"
    assert stats.bet_text("kills", 0, 5.5) == "under 5.5 kills"
    assert stats.bet_text("length", 0, 30.5) == "kort match (under 30.5 min)"
    assert stats.bet_text("win", 0, None) == "förlust"


def test_bets_self_restrictions_per_market():
    reset_db()
    add_members(ALVA)
    for kind, outcome in (("deaths", 1), ("kills", 0), ("win", 0)):
        try:
            stats.place_bet(ALVA, ALVA, outcome, 50, now=NOW, kind=kind)
            raise AssertionError(f"ska nekas: {kind} {outcome}")
        except stats.BetError:
            pass
    for kind, outcome in (("deaths", 0), ("kills", 1), ("length", 1), ("win", 1)):
        stats.place_bet(ALVA, ALVA, outcome, 50, now=NOW, kind=kind)
    assert stats.balance(ALVA) == stats.START_BALANCE - 200


def test_bets_over_under_settle_and_one_open_per_market():
    reset_db()
    add_members(ALVA, BO)
    deaths = stats.place_bet(ALVA, BO, 1, 100, now=NOW, kind="deaths")
    assert deaths["line"] == 6.5
    stats.place_bet(ALVA, BO, 0, 100, now=NOW, kind="kills")
    stats.place_bet(ALVA, BO, 1, 100, now=NOW, kind="length")
    stats.place_bet(ALVA, BO, 1, 100, now=NOW)  # vinst/förlust bredvid: en öppen per marknad
    try:
        stats.place_bet(ALVA, BO, 0, 100, now=NOW, kind="deaths")
        raise AssertionError("två öppna deaths-bets på samma person ska nekas")
    except stats.BetError:
        pass
    add_match(BO, 7, won=0, kills=2, deaths=9, duration=25 * 60, start=NOW + 60)
    result = {s["kind"]: s["status"] for s in stats.settle_bets(now=NOW + 3000)}
    assert result == {"deaths": "won", "kills": "won", "length": "lost", "win": "lost"}
    payout = round(100 * deaths["odds"]) * 2  # deaths och kills, båda 50/50 utan historik
    assert stats.balance(ALVA) == stats.START_BALANCE - 400 + payout


def test_bets_length_refunded_without_duration():
    reset_db()
    add_members(ALVA, BO)
    stats.place_bet(ALVA, BO, 0, 100, now=NOW, kind="length")
    add_match(BO, 8, duration=0, start=NOW + 60)
    settled = stats.settle_bets(now=NOW + 120)
    assert [(s["status"], s["match"]["match_id"]) for s in settled] == [("refunded", 8)]
    assert stats.balance(ALVA) == stats.START_BALANCE


def test_bets_migration_keeps_old_bets_as_win_bets():
    if os.path.exists(settings.db_path):
        os.remove(settings.db_path)
    with db.connect() as c:  # bets som tabellen såg ut före över/under
        c.execute("CREATE TABLE bets (id INTEGER PRIMARY KEY AUTOINCREMENT, bettor_id INTEGER NOT NULL, "
                  "target_id INTEGER NOT NULL, outcome INTEGER NOT NULL, stake INTEGER NOT NULL, odds REAL NOT NULL, "
                  "placed_at INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'open', match_id INTEGER, settled_at INTEGER)")
        c.execute(f"INSERT INTO bets (bettor_id, target_id, outcome, stake, odds, placed_at) VALUES ({ALVA}, {BO}, 1, 100, 2.0, {NOW})")
    db.init()
    add_members(ALVA, BO)
    add_match(BO, 9, won=1, start=NOW + 60)
    settled = stats.settle_bets(now=NOW + 120)
    assert [(s["kind"], s["status"], s["payout"]) for s in settled] == [("win", "won", 200)]


def test_bet_commands_show_lines():
    reset_db()
    add_members(ALVA, BO)
    from cogs.economy import Economy
    cog = Economy.__new__(Economy)
    cog.bot = MagicMock()
    member = MagicMock()
    member.id, member.mention, member.display_name = BO, f"<@{BO}>", "Bo"
    i = interaction(ALVA)
    asyncio.run(Economy.bet.callback(cog, i, member, "under deaths", 100))
    assert "under 6.5 deaths" in sent_text(i.response.send_message)
    i = interaction(ALVA)
    asyncio.run(Economy.odds.callback(cog, i, member))
    fields = {f.name: f.value for f in i.response.send_message.call_args.kwargs["embed"].fields}
    assert fields["Deaths"] == "Linje 6.5: över 1.90 · under 1.90"
    assert fields["Matchlängd"].startswith("Linje 30.5 min")
    i = interaction(ALVA)
    asyncio.run(Economy.open_bets.callback(cog, i))
    assert "under 6.5 deaths för <@1002>" in i.response.send_message.call_args.kwargs["embed"].description


def test_info_posts_go_to_their_own_channels():
    import channels
    from cogs.economy import Economy
    from cogs.reports import Reports

    original = channels.settings
    try:
        channels.settings = MagicMock(report_channel_id=None, match_channel_id=None, awards_channel_id=None,
                                      bets_channel_id=None, achievements_channel_id=None)
        assert channels.channel_id(channels.BETS) is None, "ingen kanal alls: inget postas"
        channels.settings.match_channel_id = 1
        assert channels.channel_id(channels.AWARDS) == 1, "reserv: matchkanalen"
        channels.settings.report_channel_id = 2
        assert {k: channels.channel_id(k) for k in channels._OWN} == dict.fromkeys(channels._OWN, 2)
        channels.settings.awards_channel_id, channels.settings.bets_channel_id = 3, 4
        channels.settings.achievements_channel_id = 5
        assert [channels.channel_id(k) for k in (channels.REPORTS, channels.AWARDS, channels.BETS, channels.ACHIEVEMENTS)] == [2, 3, 4, 5]

        posted = {}
        bot = MagicMock()
        bot.get_channel.side_effect = lambda cid: posted.setdefault(cid, MagicMock(id=cid))

        # Rapportjobbet: veckorapport och patchpåverkan i rapportkanalen, awards i sin egen
        reports = Reports.__new__(Reports)
        reports.bot = bot
        seen = []
        for name in ("_maybe_weekly", "_maybe_impact", "_maybe_awards"):
            setattr(reports, name, AsyncMock(side_effect=lambda ch, n=name: seen.append((n, ch.id))))
        asyncio.run(Reports.report_loop.coro(reports))
        assert seen == [("_maybe_weekly", 2), ("_maybe_impact", 2), ("_maybe_awards", 3)]

        # Ekonomijobbet: bets och utmaningar i bets-kanalen, prestationsroller i achievements-kanalen
        economy = Economy.__new__(Economy)
        economy.bot = bot
        economy._settle = AsyncMock()
        economy._weekly = AsyncMock()
        economy._challenges = AsyncMock()
        asyncio.run(Economy.economy_loop.coro(economy))
        assert economy._settle.call_args.args[0].id == 4
        assert [c.id for c in economy._weekly.call_args.args] == [4, 5]
        assert economy._challenges.call_args.args[0].id == 4
    finally:
        channels.settings = original


def test_weekly_awards_posted_once_on_monday():
    import cogs.reports as reports_module
    from cogs.reports import Reports
    reset_db()
    add_members(ALVA, BO)
    with db.connect() as c:
        c.execute("INSERT INTO scoreboard (period, metric, account_id, value, matches, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                  ("vecka", stats.AWARDS[0][0], ACC[ALVA], 12345, 6, NOW))
    channel = MagicMock(send=AsyncMock())
    reports = Reports.__new__(Reports)
    from datetime import datetime
    monday = datetime(2026, 11, 30, 9, 30, tzinfo=reports_module.TZ)
    real_datetime = reports_module.datetime
    reports_module.datetime = MagicMock(now=lambda tz=None: monday)
    try:
        asyncio.run(reports._maybe_awards(channel))
        asyncio.run(reports._maybe_awards(channel))
    finally:
        reports_module.datetime = real_datetime
    assert channel.send.await_count == 1, "en gång per vecka, även efter omstart"
    embed = channel.send.call_args.kwargs["embed"]
    assert embed.title == "Veckans awards" and f"<@{ALVA}>" in embed.fields[0].value
    assert embed.fields[0].value.startswith(f"*{stats.AWARD_BLURBS[stats.AWARDS[0][0]]}*")
    assert set(stats.AWARD_BLURBS) == {m for m, _, _ in stats.AWARDS}, "varje award har en beskrivning"


def test_changelog_posts_only_new_entries():
    import changelog
    from cogs.changelog import Changelog
    text = """# Nytt

Inledning som inte är en post.

## 2026-12-07: Tredje
- c

## 2026-12-06: Andra
- b

## 2026-12-05: Första
- a
"""
    entries = changelog.parse(text)
    assert [(e["date"], e["title"], e["body"]) for e in entries] == [
        ("2026-12-07", "Tredje", "- c"), ("2026-12-06", "Andra", "- b"), ("2026-12-05", "Första", "- a")]
    assert all(changelog.parse(Path(changelog.PATH).read_text(encoding="utf-8"))), "riktiga CHANGELOG.md går att läsa"

    reset_db()
    channel = MagicMock(send=AsyncMock())
    cog = Changelog.__new__(Changelog)
    cog.bot = MagicMock()
    cog.bot.get_channel.return_value = channel
    real_load, real_settings = changelog.load, sys.modules["cogs.changelog"].settings
    sys.modules["cogs.changelog"].settings = MagicMock(changelog_channel_id=42)
    try:
        changelog.load = lambda: entries[2:]
        assert asyncio.run(cog.post_new()) == 1, "första gången: bara senaste posten"
        changelog.load = lambda: entries
        assert asyncio.run(cog.post_new()) == 2
        assert [c.kwargs["embed"].title for c in channel.send.call_args_list] == ["Första", "Andra", "Tredje"], "äldst först"
        assert asyncio.run(cog.post_new()) == 0, "inget postas två gånger"
        sys.modules["cogs.changelog"].settings = MagicMock(changelog_channel_id=None)
        changelog.load = lambda: changelog.parse("## 2026-12-08: Fjärde\n- d\n") + entries
        assert asyncio.run(cog.post_new()) == 0, "utan kanal postas inget"
    finally:
        changelog.load, sys.modules["cogs.changelog"].settings = real_load, real_settings


def test_monday_preview_changes_nothing_and_flags_missing_permissions():
    import channels
    from datetime import datetime
    import cogs.preview as preview_module
    from cogs.economy import Economy
    from cogs.preview import Preview, batches, next_report
    from cogs.reports import TZ

    # Nästa utskick: måndag 09:00, eller samma måndag om den inte har passerat
    assert next_report(datetime(2026, 12, 5, 12, tzinfo=TZ)) == datetime(2026, 12, 7, 9, tzinfo=TZ)
    assert next_report(datetime(2026, 12, 7, 8, tzinfo=TZ)) == datetime(2026, 12, 7, 9, tzinfo=TZ)
    assert next_report(datetime(2026, 12, 7, 10, tzinfo=TZ)) == datetime(2026, 12, 14, 9, tzinfo=TZ)

    reset_db()
    add_members(ALVA, BO)
    for i in range(6):
        add_match(ALVA, 900 + i, won=1, kills=10, deaths=1, start=NOW - (i + 1) * HOUR)
    with db.connect() as c:
        c.execute("INSERT INTO scoreboard (period, metric, account_id, value, matches, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                  ("vecka", stats.AWARDS[0][0], ACC[ALVA], 12345, 6, NOW))
    balances = (stats.balance(ALVA), stats.balance(BO))

    ok_perms = MagicMock(send_messages=True, embed_links=True, view_channel=True)
    no_perms = MagicMock(send_messages=False, embed_links=True, view_channel=True)
    chans = {2: MagicMock(permissions_for=lambda me: ok_perms), 3: MagicMock(permissions_for=lambda me: no_perms)}
    chans[2].name, chans[3].name = "rapporter", "awards"
    guild = MagicMock(roles=[])
    guild.get_channel.side_effect = lambda cid: chans.get(cid)
    guild.me.guild_permissions.manage_roles = True

    bot = MagicMock()
    bot.api = FakeAPI({deadlock_api.HEROES_PATH: [{"id": 1, "name": "Haze"}]})
    economy = Economy.__new__(Economy)
    economy.bot = bot
    bot.get_cog.return_value = economy
    cog = Preview.__new__(Preview)
    cog.bot = bot
    interaction = MagicMock(guild=guild)
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    original = channels.settings
    channels.settings = MagicMock(report_channel_id=2, match_channel_id=None, awards_channel_id=3,
                                  bets_channel_id=None, achievements_channel_id=None)
    try:
        asyncio.run(Preview.preview_monday.callback(cog, interaction))
    finally:
        channels.settings = original

    sent = [e for call in interaction.followup.send.call_args_list for e in call.kwargs["embeds"]]
    assert all(call.kwargs["ephemeral"] for call in interaction.followup.send.call_args_list), "bara för den som frågar"
    head = sent[0].description
    assert "Det finns saker att fixa" in head and "saknar Send Messages" in head, "awards-kanalen saknar behörighet"
    assert "(reserv, `BETS_CHANNEL_ID` saknas)" in head
    titles = [e.title for e in sent]
    assert "Veckans awards" in titles and "Veckans roller" in titles and any(t and t.startswith("Veckans utmaningar") for t in titles)
    assert any(e.author.name == "Förhandsvisning · #awards" for e in sent)
    roles = next(e for e in sent if e.title == "Veckans roller").description
    assert f"**Veckans MVP**: <@{ALVA}>, bäst K/D, 10.00 på 6 matcher" in roles, "varför man fick rollen"
    assert f"**Unstoppable**: <@{ALVA}>, 6 vinster i rad" in roles
    assert "**Tiltad**: ingen den här veckan" in roles

    # Ingenting har hänt på riktigt
    assert (stats.balance(ALVA), stats.balance(BO)) == balances, "ingen veckopeng"
    assert stats.get_meta("weekly_report") is None and stats.get_meta("awards_week") is None
    assert stats.get_meta("roles_week") is None and all(not stats.role_holders(n) for n in stats.ACHIEVEMENT_ROLES)
    assert not guild.create_role.called

    big = [discord_embed(4000) for _ in range(3)]
    assert [len(b) for b in batches(big)] == [1, 1, 1], "6000 tecken per meddelande"


def discord_embed(chars):
    import discord
    return discord.Embed(description="x" * chars)


X, Y, W = 7001, 7002, 7003  # motståndare utanför servern


def add_roster(match_id, *players):
    """players: (account_id, team)."""
    with db.connect() as c:
        c.executemany("INSERT INTO match_roster (match_id, account_id, team, hero_id) VALUES (?, ?, ?, 1)",
                      [(match_id, a, t) for a, t in players])


def setup_nemesis():
    reset_db()
    add_members(ALVA, BO, CLEO)
    add_match(ALVA, 1, team=0, won=0, start=NOW - 9 * HOUR); add_roster(1, (ACC[ALVA], 0), (X, 1), (Y, 1), (W, 0))
    add_match(ALVA, 2, team=0, won=0, start=NOW - 8 * HOUR); add_match(BO, 2, team=0, won=0, start=NOW - 8 * HOUR)
    add_roster(2, (ACC[ALVA], 0), (ACC[BO], 0), (X, 1))      # duo: X räknas en gång
    add_match(ALVA, 3, team=0, won=1, start=NOW - 7 * HOUR); add_roster(3, (ACC[ALVA], 0), (X, 1), (W, 1))
    add_match(BO, 4, team=1, won=0, start=NOW - 6 * HOUR); add_roster(4, (ACC[BO], 1), (X, 0), (W, 0))
    add_match(ALVA, 5, team=0, won=1, start=NOW - 5 * HOUR); add_match(CLEO, 5, team=1, won=0, start=NOW - 5 * HOUR)
    add_roster(5, (ACC[ALVA], 0), (ACC[CLEO], 1), (X, 1))   # internmatch: räknas inte
    add_match(ALVA, 6, team=0, won=1, start=NOW - 4 * HOUR); add_roster(6, (ACC[ALVA], 0), (W, 1))
    add_match(ALVA, 7, team=0, won=1, start=NOW - 3 * HOUR); add_roster(7, (ACC[ALVA], 0), (W, 1))


def test_nemesis_counts_each_match_once_and_skips_internal_games():
    setup_nemesis()
    us = {ACC[ALVA], ACC[BO], ACC[CLEO]}
    result = stats.nemeses(us)
    x = next(r for r in result["nemesis"] if r["account_id"] == X)
    assert (x["games"], x["wins"], x["losses"]) == (4, 3, 1), "match 1, 2 (en gång), 3 och 4; inte internmatch 5"
    assert [r["account_id"] for r in result["victims"]] == [W], "W: lagkamrat i match 1, motståndare i 3, 4, 6 och 7"
    assert result["victims"][0]["losses"] == 3
    assert all(r["account_id"] not in us for r in result["nemesis"] + result["victims"])

    alva = stats.nemeses(us, account_id=ACC[ALVA])
    assert [(r["account_id"], r["games"], r["wins"]) for r in alva["nemesis"]] == [(X, 3, 2)], "match 1, 2 och 3"
    assert stats.nemeses(us, min_games=5)["nemesis"] == []
    assert stats.nemeses(us, since=NOW - 3.5 * HOUR)["victims"] == [], "perioden gäller"

    heroes = stats.hero_nemeses(us)
    assert [(r["hero_id"], r["games"], r["wins"]) for r in heroes["nemesis"]] == [(1, 9, 5)]
    mine = stats.hero_nemeses(us, account_id=ACC[ALVA])
    assert [(r["hero_id"], r["games"], r["losses"]) for r in mine["victims"]] == [(1, 7, 4)], "Alvas matcher 1, 2, 3, 6, 7"
    assert stats.hero_nemeses(us, min_games=10)["nemesis"] == []


def test_hero_matchups_best_and_worst_against():
    """Haze (1) mot Wraith (2) och Seven (3). Bara matcher där vi spelade Haze räknas."""
    reset_db()
    add_members(ALVA, BO, CLEO)

    def game(match_id, who, hero, won, *opponents, start=None, team=0):
        for d in who:
            add_match(d, match_id, team=team, won=won, hero=hero, start=start)
        with db.connect() as c:
            c.executemany("INSERT INTO match_roster (match_id, account_id, team, hero_id) VALUES (?, ?, ?, ?)",
                          [(match_id, ACC[d], team, hero) for d in who]
                          + [(match_id, 900 + i, 1 - team, h) for i, h in enumerate(opponents)])

    for i in range(3):
        game(20 + i, [ALVA], 1, 1, 2, 3)                # Haze slår Wraith (och Seven) tre gånger
    game(23, [BO], 1, 0, 2)                             # Bos Haze förlorar mot Wraith
    for i in range(4):
        game(30 + i, [ALVA], 1, 0, 3)                   # och Seven slår Haze fyra gånger
    for i in range(3):
        game(40 + i, [ALVA], 5, 0, 2)                   # annan hero: räknas inte för Haze
    game(45, [ALVA], 1, 1, 3)                           # internmatch: räknas inte
    add_match(CLEO, 45, team=1, won=0, hero=3)

    us = {ACC[ALVA], ACC[BO], ACC[CLEO]}
    result = stats.hero_matchups(us, 1)
    assert [(r["hero_id"], r["games"], r["wins"], r["losses"]) for r in result["best"]] == [(2, 4, 3, 1)]
    assert [(r["hero_id"], r["games"], r["wins"], r["losses"]) for r in result["worst"]] == [(3, 7, 3, 4)]
    alva = stats.hero_matchups(us, 1, account_id=ACC[ALVA])
    assert [(r["hero_id"], r["games"], r["wins"]) for r in alva["best"]] == [(2, 3, 3)], "bara Alvas matcher"
    assert stats.hero_matchups(us, 1, min_games=5)["best"] == []
    assert [(r["hero_id"], r["games"]) for r in stats.hero_matchups(us, 5)["worst"]] == [(2, 3)]

    with db.connect() as c:
        c.executemany("INSERT INTO heroes (hero_id, name, image, color) VALUES (?, ?, NULL, NULL)",
                      [(1, "Haze"), (2, "Wraith"), (3, "Seven")])
    html = site_client().get("/hero/haze").get_data(as_text=True)
    assert "Bäst mot" in html and "Sämst mot" in html
    assert "vann 3 av 4 möten" in html and "förlorade 4 av 7 möten" in html and "/hero/seven" in html

    from cogs.deep import Deep
    cog = Deep.__new__(Deep)
    cog.bot = MagicMock()
    cog.bot.api = FakeAPI({deadlock_api.HEROES_PATH: [{"id": 1, "name": "Haze"}, {"id": 2, "name": "Wraith"},
                                                      {"id": 3, "name": "Seven"}]})
    interaction = MagicMock()
    interaction.response.send_message = AsyncMock()
    asyncio.run(Deep.hero.callback(cog, interaction, "Haze", None, "totalt"))
    fields = {f.name: f.value for f in interaction.response.send_message.call_args.kwargs["embed"].fields}
    assert fields["Bäst mot"] == "**Wraith** 75 % (3/4)" and fields["Sämst mot"] == "**Seven** 57 % (4/7)"


def test_refresh_rosters_fetches_missing_and_retries_young_matches():
    reset_db()
    add_members(ALVA)
    add_match(ALVA, 10, start=NOW - HOUR)
    add_match(ALVA, 11, start=NOW - 10 * 86400)

    class API:
        calls, names = [], []
        async def match_rosters(self, ids):
            self.calls.append(list(ids))
            return {10: [{"account_id": X, "team": 1, "hero_id": 2, "kills": 1, "deaths": 2, "assists": 3},
                         {"account_id": ACC[ALVA], "team": 0, "hero_id": 1, "kills": 0, "deaths": 0, "assists": 0}]}
        async def steam_names(self, ids):
            self.names.append(sorted(ids))
            return {X: "Fienden"}
    api = API()
    assert asyncio.run(stats.refresh_rosters(api, now=NOW)) == 1
    assert api.calls == [[10, 11]], "nyast först, ett anrop"
    assert stats.steam_name_map([X]) == {X: "Fienden"}
    assert asyncio.run(stats.refresh_rosters(api, now=NOW + 60)) == 0 and len(api.calls) == 1, "11 är för gammal för nytt försök"
    add_match(ALVA, 12, start=NOW)
    asyncio.run(stats.refresh_rosters(api, now=NOW + 120))
    assert api.calls[-1] == [12]
    asyncio.run(stats.refresh_rosters(api, now=NOW + 2 * HOUR))
    assert api.calls[-1] == [12], "API:et saknade 12: nytt försök efter en timme, medan matchen är ung"
    assert stats.site_player_allowed(X), "motståndare ur match_roster får spelarsida"


def test_nemesis_on_site_and_in_discord():
    setup_nemesis()
    stats.save_steam_names({X: "Ärkefienden", W: "Slagpåsen"})
    stats.set_display_name(ALVA, "Alva Akt")
    html = site_client().get(f"/medlem/{ACC[ALVA]}").get_data(as_text=True)
    assert "Äger Alva Akt" in html and "Ärkefienden" in html and f"/spelare/{X}" in html
    assert "Favoritoffer" in html and "Slagpåsen" in html
    with db.connect() as c:
        c.execute("INSERT INTO heroes (hero_id, name, image, color) VALUES (1, 'Haze', NULL, NULL)")
    hero_page = site_client().get("/hero/haze").get_data(as_text=True)
    assert "Mot oss har Haze vunnit 5 av 9" in hero_page

    stats.set_public(CLEO, False)
    from cogs.social import Social
    cog = Social.__new__(Social)
    cog.bot = MagicMock()
    cog.bot.api = FakeAPI({deadlock_api.HEROES_PATH: [{"id": 1, "name": "Haze"}]})
    interaction = MagicMock()
    interaction.response.send_message = AsyncMock()
    asyncio.run(Social.nemesis.callback(cog, interaction, None, "totalt"))
    embed = interaction.response.send_message.call_args.kwargs["embed"]
    fields = {f.name: f.value for f in embed.fields}
    assert fields["Spelare som äger oss"] == "**Ärkefienden** vann 3 av 4, oftast som Haze"
    assert fields["Favoritoffer"] == "**Slagpåsen** förlorade 3 av 4, oftast som Haze", "W vann match 4 mot Bo"
    assert fields["Heroes som äger oss"] == "**Haze** 56 % (5/9)", "varje motståndare i varje match: 9 möten med Haze"


def test_challenges_list_every_member():
    """Regression 2026-11-28: bara de fem med mest framsteg visades."""
    reset_db()
    many = {d: 600 + d for d in range(2001, 2009)}  # åtta medlemmar
    ACC.update(many)
    try:
        add_members(*many)
        from cogs.economy import Economy, week_bounds
        week, since, until = week_bounds()
        embed = Economy.challenges_embed(None, week, since, until)
        assert len(embed.fields) == stats.CHALLENGES_PER_WEEK
        for field in embed.fields:
            for d in many:
                assert f"<@{d}>" in field.value, f"{d} saknas i '{field.name}'"
            assert len(field.value) <= 1024
    finally:
        for d in many:
            ACC.pop(d)


def test_challenges_are_stable_per_week():
    assert stats.week_challenges("2026-W48") == stats.week_challenges("2026-W48")
    assert len(set(stats.week_challenges("2026-W48"))) == stats.CHALLENGES_PER_WEEK


def test_challenges_paid_once():
    reset_db()
    add_members(ALVA)
    from cogs.economy import week_bounds
    week, since, until = week_bounds()
    for i in range(20):
        add_match(ALVA, 300 + i, won=1, start=since + 60 * i, hero=i % 4, kills=20)
    first = stats.award_challenges(week, since, until)
    assert first, "Alva borde ha klarat minst en utmaning"
    assert stats.award_challenges(week, since, until) == []
    assert stats.balance(ALVA) == stats.START_BALANCE + sum(a["reward"] for a in first)


def test_feeder_is_deaths_per_match_not_total():
    reset_db()
    add_members(ALVA, BO, CLEO)
    for i in range(30):  # spelar mest: flest deaths totalt (180), men bara 6 per match
        add_match(ALVA, 500 + i, deaths=6)
    for i in range(5):   # färre matcher, 11 per match
        add_match(BO, 600 + i, deaths=11)
    for i in range(2):   # 20 per match, men för få matcher för att räknas
        add_match(CLEO, 700 + i, deaths=20)
    rows = stats.gravediggers(0)
    assert [r["discord_id"] for r in rows] == [BO, ALVA]
    assert rows[0]["avg_deaths"] == 11
    assert stats.achievement_winners(0)["Feeder"] == BO


def test_role_holders_follow_renamed_roles():
    reset_db()
    with db.connect() as c:  # sparat av en äldre version, under rollens gamla namn
        c.execute("INSERT INTO role_holders (role, discord_id) VALUES ('Gravgrävare', ?)", (ALVA,))
    assert stats.role_holders("Feeder") == [ALVA], "gamla innehavare måste hittas så att rollen kan tas tillbaka"
    stats.set_role_holder("Feeder", BO)
    assert stats.role_holders("Feeder") == [BO]
    assert stats.role_holders("Gravgrävare") == [], "raden under det gamla namnet ska vara borta"


# --- kommandon med mockad Discord -------------------------------------------

async def test_visibility_command():
    reset_db()
    add_members(ALVA)
    from cogs.members import Members
    cog = Members.__new__(Members)
    run = Members.visibility.callback

    i = interaction(ALVA)
    await run(cog, i, None)
    assert "**offentlig**" in sent_text(i.response.send_message), "offentligt är standard"
    assert i.response.send_message.call_args.kwargs["ephemeral"] is True

    await run(cog, interaction(ALVA), "privat")
    assert stats.public_members() == []
    i = interaction(ALVA)
    await run(cog, i, None)
    assert "**privat**" in sent_text(i.response.send_message)

    await run(cog, interaction(ALVA), "offentlig")
    assert [r["discord_id"] for r in stats.public_members()] == [ALVA]

    i = interaction(BO)  # har inte länkat
    await run(cog, i, "offentlig")
    assert "inte länkat" in sent_text(i.response.send_message)
    assert stats.get_public(BO) is None


def test_new_members_are_public_and_choice_is_recorded():
    reset_db()
    add_members(ALVA)
    assert stats.get_public(ALVA) is True
    with db.connect() as c:
        assert c.execute("SELECT visibility_set_at FROM members").fetchone()[0] is None  # standard, inget eget val
    stats.set_public(ALVA, False)
    with db.connect() as c:
        assert c.execute("SELECT visibility_set_at FROM members").fetchone()[0] is not None


def test_migration_makes_old_members_public_once():
    reset_db()
    add_members(ALVA, BO)
    with db.connect() as c:  # som före 2026-11-28: privat standard, inget registrerat val
        c.execute("UPDATE members SET public_stats = 0, visibility_set_at = NULL")
        c.execute("DELETE FROM meta WHERE key = 'visibility_default_public'")
    db.init()
    assert stats.get_public(ALVA) is True and stats.get_public(BO) is True
    stats.set_public(BO, False)
    db.init()  # en omstart får inte göra ett eget val ogjort
    assert stats.get_public(BO) is False


def test_relink_keeps_private_choice():
    reset_db()
    add_members(ALVA)
    stats.set_public(ALVA, False)
    stats.link(ALVA, 777)  # ny länkning får inte göra en privat akt offentlig igen
    assert stats.get_account(ALVA) == 777
    assert stats.get_public(ALVA) is False


async def test_profile_sync_runs_after_every_new_match():
    """Fingeravtrycket ska ändras av varje ny match, inte bara när vinstprocenten flyttar en hel procentenhet."""
    import profile_sync
    reset_db()
    add_members(ALVA)
    for i in range(200):
        add_match(ALVA, 400 + i, won=i % 2, start=NOW - (300 - i) * HOUR)
    bot = MagicMock()
    bot.api = FakeAPI({deadlock_api.HEROES_PATH: [{"id": 1, "name": "Haze"}]})
    member = MagicMock(id=ALVA, display_name="Alva", roles=[])
    assert await profile_sync.sync_member(bot, MagicMock(), member), "första gången ska synka"
    assert await profile_sync.sync_member(bot, MagicMock(), member) == [], "oförändrad: ingen synk"
    add_match(ALVA, 999, won=0, start=NOW)  # 100/200 och 100/201 avrundas båda till 50 %: gamla jämförelsen missade den
    assert await profile_sync.sync_member(bot, MagicMock(), member), "ny match ska alltid synka"


async def test_full_forum_drops_hero_tags_nobody_mains():
    """20 taggar fulla av gamla mains: nya mains ska få plats, och taggar som inte är heroes rörs inte."""
    import discord
    import profile_sync
    reset_db()
    add_members(ALVA, BO)
    add_match(ALVA, 1, hero=1)   # Alva: Haze
    add_match(BO, 2, hero=3)     # Bo: Wraith (redan tagg)
    heroes = {i: f"Hero{i}" for i in range(4, 30)} | {1: "Haze", 3: "Wraith"}

    class Tag:
        def __init__(self, name):
            self.name = name
    old = [Tag(f"Hero{i}") for i in range(4, 22)]               # 18 gamla mains som ingen har längre
    forum = MagicMock(spec=discord.ForumChannel)
    forum.available_tags = old + [Tag("Wraith"), Tag("Regler")]  # 20: fullt
    forum.edit = AsyncMock(side_effect=lambda available_tags, reason: setattr(forum, "available_tags", available_tags))
    forum.create_tag = AsyncMock(side_effect=lambda name, reason: Tag(name))

    tags, missing = await profile_sync._tags_for(forum, ["Haze"], heroes)
    assert missing == [] and [t.name for t in tags] == ["Haze"]
    kept = [t.name for t in forum.edit.call_args.kwargs["available_tags"]]
    assert kept == ["Wraith", "Regler"], "Bos main och taggen som inte är en hero ska stå kvar"

    forum.edit.reset_mock()
    await profile_sync._tags_for(forum, ["Haze"], heroes)
    assert not forum.edit.called, "inget rensas när det inte behövs"


def test_profile_post_title_lists_all_mains():
    import profile_sync
    assert profile_sync.post_title("Delta", ["Bebop", "Seven", "Venator"]) == "Delta · Bebop, Seven, Venator"
    assert profile_sync.post_title("Delta", []) == "Delta"
    long = profile_sync.post_title("x" * 120, ["Bebop", "Seven", "Venator"])
    assert len(long) <= 100 and long.startswith("x" * 60 + " · Bebop"), "namnet kortas, inte första main"


async def test_only_first_main_is_tagged_and_other_hero_tags_go():
    """Tio medlemmar med tre mains var tog slut på 20 taggar: bara första main taggas, resten står i titeln."""
    import discord
    import profile_sync
    reset_db()
    add_members(ALVA, BO)
    for i, hero in enumerate((1, 1, 2, 3)):  # Alva: Haze (2), Lash, Wraith
        add_match(ALVA, 10 + i, hero=hero)
    add_match(BO, 20, hero=2)                # Bo: Lash
    heroes = {1: "Haze", 2: "Lash", 3: "Wraith"}

    class Tag:
        def __init__(self, name):
            self.name = name
    forum = MagicMock(spec=discord.ForumChannel)
    forum.available_tags = [Tag("Haze"), Tag("Lash"), Tag("Wraith"), Tag("Regler")]
    forum.edit = AsyncMock(side_effect=lambda available_tags, reason: setattr(forum, "available_tags", available_tags))
    forum.create_tag = AsyncMock(side_effect=lambda name, reason: Tag(name))

    tags, missing = await profile_sync._tags_for(forum, ["Haze"], heroes)
    assert [t.name for t in tags] == ["Haze"] and missing == []
    assert [t.name for t in forum.available_tags] == ["Haze", "Lash", "Regler"], \
        "Wraith är bara Alvas tredje main: bort. Lash är Bos första: kvar. Regler är ingen hero: kvar."


async def test_profile_with_missing_tags_is_retried():
    import profile_sync
    reset_db()
    add_members(ALVA)
    add_match(ALVA, 1)
    bot = MagicMock()
    bot.api = FakeAPI({deadlock_api.HEROES_PATH: [{"id": 1, "name": "Haze"}]})
    member = MagicMock(id=ALVA, display_name="Alva", roles=[])
    real_post, real_forum = profile_sync._sync_profile_post, profile_sync.settings
    profile_sync.settings = MagicMock(profile_forum_id=1)
    try:
        profile_sync._sync_profile_post = AsyncMock(return_value=("Profilpost: uppdaterad", 77, True))
        assert await profile_sync.sync_member(bot, MagicMock(), member)
        assert await profile_sync.sync_member(bot, MagicMock(), member), "saknad tagg: försök igen"
        profile_sync._sync_profile_post = AsyncMock(return_value=("Profilpost: uppdaterad", 77, False))
        assert await profile_sync.sync_member(bot, MagicMock(), member)
        assert await profile_sync.sync_member(bot, MagicMock(), member) == [], "alla taggar på plats: klart"
    finally:
        profile_sync._sync_profile_post, profile_sync.settings = real_post, real_forum


async def test_feed_loop_syncs_profiles_only_for_members_with_new_matches():
    import profile_sync
    from cogs import live
    reset_db()
    add_members(ALVA, BO)
    add_match(BO, 1, start=NOW - 5 * HOUR)
    api = FakeAPI({
        deadlock_api.HISTORY_PATH.format(account_id=ACC[ALVA]): [history_row(50, start=NOW - 5 * HOUR)],
        deadlock_api.HISTORY_PATH.format(account_id=ACC[BO]): [history_row(1, start=NOW - 5 * HOUR)],
        deadlock_api.RANKS_BATCH_PATH: [{"account_id": ACC[ALVA], "badge": 0}, {"account_id": ACC[BO], "badge": 0}],
        deadlock_api.METADATA_BULK_PATH: [],
        deadlock_api.HEROES_PATH: [],
    })
    cog = live_cog(api)
    cog.bot.get_channel.return_value = MagicMock(send=AsyncMock())
    synced = []
    real_sync, real_sleep = profile_sync.sync_by_id, live.asyncio.sleep
    profile_sync.sync_by_id = AsyncMock(side_effect=lambda bot, guild, d: synced.append(d))
    live.asyncio.sleep = AsyncMock()
    try:
        await live.Live.feed_loop.coro(cog)
        assert synced == [ALVA], synced  # Bo hade inget nytt

        synced.clear()
        with db.connect() as c:  # Bo kalibrerad: rankändring ska också uppdatera posten
            c.execute("UPDATE ranks SET badge = 21 WHERE account_id = ?", (ACC[BO],))
        api.responses[deadlock_api.RANKS_BATCH_PATH] = [{"account_id": ACC[ALVA], "badge": 0},
                                                        {"account_id": ACC[BO], "badge": 21}]
        await live.Live.feed_loop.coro(cog)
        assert synced == [BO], synced
    finally:
        profile_sync.sync_by_id, live.asyncio.sleep = real_sync, real_sleep


# --- hemsidan ------------------------------------------------------------------

def site_client():
    from web.app import app
    app.testing = True
    return app.test_client()


def setup_site():
    """Alva och Bo är offentliga (standard), Cleo har valt privat. Alla tre har spelat i samma lag."""
    reset_db()
    add_members(ALVA, BO, CLEO)
    for d, name in ((ALVA, "Alva Akt"), (BO, "Bo Byrå"), (CLEO, "Cleo Hemlig")):
        stats.set_display_name(d, name)
    stats.set_public(CLEO, False)
    for d in (ALVA, BO, CLEO):
        add_match(d, 600, team=0, won=1, hero=1)
        add_match(d, 601, team=0, won=0, hero=2, start=NOW - 2 * HOUR)
    with db.connect() as c:
        c.execute("INSERT INTO heroes (hero_id, name, image, color) VALUES (1, 'Haze', NULL, '#AA3355')")


def test_front_page_recent_matches_group_stacks():
    setup_site()
    add_match(ALVA, 700, team=0, won=1, start=NOW + HOUR)   # Alva och Bo mot varandra: två rader
    add_match(BO, 700, team=1, won=0, start=NOW + HOUR)
    recent = stats.site_recent_matches()
    assert [(g["match_id"], g["won"]) for g in recent] == [(700, 1), (700, 0), (600, 1), (601, 0)]
    stack = recent[2]
    assert sorted(p["account_id"] for p in stack["players"]) == [ACC[ALVA], ACC[BO]], "Cleo är privat"
    assert len(stats.site_recent_matches(limit=1)) == 1

    assert [g["match_id"] for g in stats.site_recent_matches(limit=2, offset=2)] == [600, 601]

    client = site_client()
    front = client.get("/").get_data(as_text=True)
    assert 'class="nav__cta" href="/matcher"' in front, "knappen i headern"
    assert "/match/700" not in front, "startsidan ser ut som förut"
    page = client.get("/matcher")
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "/match/700" in html and "Cleo" not in html
    assert html.count('class="feed__carry"') == 2, "carry bara i stackar (match 600 och 601), inte i solomatcherna"
    assert "Ni tillsammans" in html and "Äldre" not in html
    assert client.get("/matcher?sida=9").status_code == 404
    assert client.get("/matcher?sida=skräp").status_code == 200


def test_hero_pages():
    """setup_site: Alva, Bo och Cleo (privat) har spelat Haze (600) och hero 2 (601)."""
    setup_site()
    with db.connect() as c:
        c.execute("INSERT INTO heroes (hero_id, name, image, color) VALUES (2, 'Mo & Krill', NULL, NULL)")
        c.execute("INSERT INTO heroes (hero_id, name, image, color) VALUES (3, 'Wraith', NULL, NULL)")
    from web.app import hero_slug
    assert hero_slug("Mo & Krill") == "mo-krill" and hero_slug("Haze") == "haze"

    played = {h["hero_id"]: h for h in stats.site_heroes()}
    assert played[1]["players"] == 2 and played[1]["games"] == 2, "Cleo är privat och räknas inte"
    data = stats.site_hero(1)
    assert sorted(p["account_id"] for p in data["players"]) == [ACC[ALVA], ACC[BO]]
    assert {g["account_id"] for g in data["recent"]} == {ACC[ALVA], ACC[BO]}

    client = site_client()
    overview = client.get("/heroes").get_data(as_text=True)
    assert "/hero/haze" in overview and "/hero/mo-krill" in overview
    assert "Ingen har rört dessa" in overview and "Wraith" in overview
    page = client.get("/hero/haze")
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "Alva Akt" in html and "Bo Byrå" in html and "Cleo" not in html
    assert "/match/600" in html
    assert client.get("/hero/1").status_code == 301 and client.get("/hero/1").headers["Location"].endswith("/hero/haze")
    assert client.get("/hero/finns-inte").status_code == 404
    assert "Ingen här spelar Wraith" in client.get("/hero/wraith").get_data(as_text=True)
    member = client.get(f"/medlem/{ACC[ALVA]}").get_data(as_text=True)
    assert 'class="hero hero--link" href="/hero/haze"' in member, "hero-ikonerna länkar till heroens sida"
    assert 'href="/heroes"' in member, "Heroes i menyn"


def test_site_hides_members_who_chose_private():
    setup_site()
    assert sorted(m["account_id"] for m in stats.site_members()) == [ACC[ALVA], ACC[BO]]
    assert stats.site_member(ACC[CLEO]) is None
    assert [p["account_id"] for p in stats.site_member(ACC[ALVA])["partners"]] == [ACC[BO]]

    client = site_client()
    pages = [client.get(f"/?period={p}") for p in ("vecka", "månad", "totalt", "skräp")]
    pages.append(client.get(f"/medlem/{ACC[ALVA]}"))
    for r in pages:
        assert r.status_code == 200
        html = r.get_data(as_text=True)
        assert "Cleo Hemlig" not in html and str(ACC[CLEO]) not in html, "sekretessbelagd medlem syns"
    assert "Alva Akt" in pages[0].get_data(as_text=True)
    front = client.get("/").get_data(as_text=True)
    assert '<p class="eyebrow">All time</p>' in front, "startsidan visar samma period som medlemssidan"
    assert "Bo Byrå" in pages[-1].get_data(as_text=True)  # offentlig lagkamrat

    # Sekretessbelagd och obefintlig akt ger samma svar
    hidden, missing = client.get(f"/medlem/{ACC[CLEO]}"), client.get("/medlem/123")
    assert hidden.status_code == missing.status_code == 404
    assert hidden.get_data() == missing.get_data()


def test_site_member_page_content():
    setup_site()
    html = site_client().get(f"/medlem/{ACC[ALVA]}").get_data(as_text=True)
    assert "Haze" in html              # hjälte ur katalogen
    assert "Hero #2" in html           # hero som saknas i katalogen
    assert "Unranked" in html
    assert "5/3/7" in html             # add_match standard: 5 kills, 3 deaths, 7 assists


def test_site_escapes_names():
    setup_site()
    stats.set_display_name(ALVA, "<script>alert(1)</script>")
    html = site_client().get("/").get_data(as_text=True)
    assert "<script>alert(1)" not in html
    assert "&lt;script&gt;" in html


def test_site_empty_register():
    reset_db()
    add_members(ALVA)
    stats.set_public(ALVA, False)  # den enda medlemmen har valt privat
    r = site_client().get("/")
    assert r.status_code == 200
    assert "Här var det tomt" in r.get_data(as_text=True)


async def test_hero_catalog_fetched_once_per_day():
    reset_db()
    api = FakeAPI({deadlock_api.HEROES_PATH: [
        {"id": 1, "name": "Infernus", "images": {"icon_image_small_webp": "https://x/inferno_sm.webp"},
         "colors": {"style_hex": "#C93C26"}},
        {"name": "saknar id"},
    ]})
    await stats.refresh_heroes(api)
    await stats.refresh_heroes(api)
    assert len(api.calls) == 1
    assert stats.hero_catalog() == {1: {"hero_id": 1, "name": "Infernus", "image": "https://x/inferno_sm.webp",
                                        "color": "#C93C26"}}


async def test_profile_sync_saves_display_name():
    import profile_sync
    reset_db()
    add_members(ALVA)
    bot = MagicMock()
    bot.api = FakeAPI({deadlock_api.HEROES_PATH: []})
    await profile_sync.sync_member(bot, MagicMock(), MagicMock(id=ALVA, display_name="Alva", roles=[]))
    with db.connect() as c:
        assert c.execute("SELECT display_name FROM members WHERE discord_id = ?", (ALVA,)).fetchone()[0] == "Alva"


def raw_match(match_id=600):
    """Ett förenklat svar från /v1/matches/metadata med alla tillval: Alva, Bo och Cleo i lag 0 mot tre okända."""
    def player(slot, team, account_id, hero, kills, deaths, death_log=()):
        return {
            "account_id": account_id, "player_slot": slot, "team": f"Team{team}", "hero_id": hero,
            "kills": kills, "deaths": deaths, "assists": 3, "net_worth": 20000 + slot, "last_hits": 100, "denies": 2,
            "items": [{"item_id": 900, "game_time_s": 60, "sold_time_s": 0},
                      {"item_id": 901, "game_time_s": 120, "sold_time_s": 600},
                      {"item_id": 55, "game_time_s": 30, "sold_time_s": 0}],  # förmåga: inte ett shop-item
            "death_details": [{"game_time_s": 100, "killer_player_slot": k, "death_duration_s": 20} for k in death_log],
            "final_stats": {"player_damage": 10000 * slot, "shots_hit": 30, "shots_missed": 70, "level": 30,
                            "hero_bullets_hit": 20, "hero_bullets_hit_crit": 5, "gold_player": 5000,
                            "custom_user_stats": {"Bullet Stats##HeroHitRate": 34, "Unspent Gold Minutes": 9000}},
            "stats": [{"time_stamp_s": 600, "net_worth": 5000 + 1000 * (team == 0), "kills": 1},
                      {"time_stamp_s": 1800, "net_worth": 20000 + slot, "kills": kills}],
        }
    return {
        "match_id": match_id, "duration_s": 1800, "winning_team": "Team0", "match_mode": "Ranked",
        "game_mode": "Normal", "average_badge_team0": 0, "average_badge_team1": 0, "banned_hero_ids": [7],
        "objectives": [{"team": "Team1", "team_objective": "Tier1Lane4", "destroyed_time_s": 700},
                       {"team": "Team0", "team_objective": "Core", "destroyed_time_s": 0}],  # stod kvar
        "players": [
            player(1, 0, ACC[ALVA], 1, 10, 1, death_log=[7]),
            player(2, 0, ACC[BO], 2, 5, 2),
            player(3, 0, ACC[CLEO], 3, 4, 3),
            player(7, 1, 88001, 4, 2, 8, death_log=[1, 1, 2]),
            player(8, 1, 88002, 5, 1, 6),
            player(9, 1, 88003, 6, 0, 5),
        ],
    }


def test_inspect_zero_is_not_final_stats():
    # Match 144606392: 0 deaths överallt utom i final_stats, som sa 1. En nolla ska stå kvar.
    raw = raw_match()
    raw["players"][5]["final_stats"].update(kills=1, deaths=6, assists=4)
    del raw["players"][4]["deaths"]                       # saknas fältet helt tas final_stats
    raw["players"][4]["final_stats"]["deaths"] = 9
    players = deadlock_api._inspect_match(raw)["players"]
    assert (players[5]["kills"], players[5]["deaths"], players[5]["assists"]) == (0, 5, 3)
    assert players[4]["deaths"] == 9


def test_inspect_parsing_and_view():
    from web import match_view
    data = deadlock_api._inspect_match(raw_match())
    assert [o["objective"] for o in data["objectives"]] == ["Tier1Lane4"]  # tid 0 = stod kvar
    alva = data["players"][0]
    assert alva["team"] == 0 and alva["custom"]["hero_hit_rate"] == 34 and alva["final"]["level"] == 30

    items = {900: {"name": "Kula", "tier": 1, "slot": "weapon", "cost": 500, "image": None},
             901: {"name": "Sköld", "tier": 1, "slot": "vitality", "cost": 500, "image": None}}
    v = match_view.build(data, {ACC[ALVA]: {"name": "Alva"}}, {1: {"name": "Haze", "image": None, "color": None}}, items)
    alva = v["players"][0]
    assert [i["name"] for i in alva["build"]] == ["Kula"]            # såld och förmåga utelämnade
    assert [i["info"]["name"] for i in alva["purchases"]] == ["Kula", "Sköld"]
    assert alva["accuracy"] == 30 and alva["headshot"] == 25
    assert alva["unspent"] == 300                                     # 9000 souls-minuter / 30 minuter
    assert alva["participation"] == round(100 * 13 / 19)              # (10 + 3) / lagets 19 kills
    assert v["teams"][0]["total"]["objectives"] == 1                  # lag 0 fällde lag 1:s Guardian
    assert v["objectives"][0]["label"] == "Guardian, lane 1"
    # Dödsregistret: Alva (slot 1) dödade fiende i slot 7 två gånger, Bo en gång
    rows = {r["killer"]["slot"]: r["cells"] for r in v["matrices"][0]["rows"]}
    assert rows[1][0] == 2 and rows[2][0] == 1
    assert v["verdict"].startswith("Vinst.")
    assert v["chart"]["points"][-1]["diff"] == (20001 + 20002 + 20003) - (20007 + 20008 + 20009)
    # Build-koden: sålda items är med (köpordningen), förmågor inte, och inga namn eller konto-ID
    build = decode_build(alva["build_code"])
    # Samma fält som en kod som bevisligen går att klistra in: build-ID 0xFFFFFFFF, hero, namn, kategorier
    assert sorted(build) == [1, 2, 5, 10] and build[1] == [0xFFFFFFFF] and build[2] == [1]
    cats = build[10][0]
    assert cats[2] == [b"Build notes", b"Early game (0\xe2\x80\x9310 min)"] and cats[1] == [[], [900, 901]]
    assert cats[3][0].startswith("Köpordningen från match".encode()) and cats[5] == [163.0, 163.0]
    assert b"Alva" not in base64.b64decode(alva["build_code"])
    assert str(ACC[ALVA]).encode() not in base64.b64decode(alva["build_code"])
    # Bara samtyckta får namn
    assert alva["name"] == "Alva" and v["players"][1]["name"] is None and v["players"][1]["member"] is None


def _proto(data: bytes) -> dict:
    """Minimal protobuf-läsare för testerna: {fält: [värden]}, inbäddade meddelanden som bytes."""
    out, i = {}, 0
    def varint():
        nonlocal i
        n = shift = 0
        while True:
            b = data[i]; i += 1
            n |= (b & 0x7F) << shift; shift += 7
            if not b & 0x80:
                return n
    while i < len(data):
        key = varint()
        if key & 7 == 0:
            value = varint()
        elif key & 7 == 5:
            value = struct.unpack("<f", data[i:i + 4])[0]; i += 4
        elif key & 7 == 2:
            n = varint(); value = data[i:i + n]; i += n
        else:
            raise ValueError(f"oväntad wire-typ {key & 7}")
        out.setdefault(key >> 3, []).append(value)
    return out


def decode_build(code: str) -> dict:
    """Avkodar en build-kod: {fält: [värden]}, med fält 10 som [{1: [[item_id ...] per kategori], 2: [namn], 5: [höjd]}]."""
    frame = base64.b64decode(code, validate=True)
    assert frame[:4] == b"\x28\xb5\x2f\xfd", "inte en zstd-ram"
    try:  # Python 3.14+: kontrollera ramen mot en riktig zstd-avkodare
        from compression import zstd
        msg = zstd.decompress(frame)
    except ImportError:
        size_bytes = 1 if frame[4] == 0x20 else 4
        msg = frame[5 + size_bytes + 3:]
    top = _proto(msg)
    cats = [_proto(c) for c in _proto(top[10][0])[1]]
    top[10] = [{1: [[_proto(m)[1][0] for m in c.get(1, [])] for c in cats], 2: [c[2][0] for c in cats],
                3: [c.get(3, [b""])[0] for c in cats], 5: [c[5][0] for c in cats]}]
    return top


def test_build_code_phases_and_limits():
    from web import build_code
    buys = [{"id": 1, "t": 30}, {"id": 2, "t": 650}, {"id": 1, "t": 700}, {"id": 3, "t": 1500}, {"id": 4, "t": 100}]
    assert [ids for _, ids in build_code.phases(buys)] == [[1, 4], [2, 1], [3]]
    big = [{"id": 4_000_000_000 - i, "t": 1300} for i in range(300)]  # stort men under 16 000 byte: stort meddelande
    code = build_code.encode(5, "Test", "", build_code.phases(big))
    b = decode_build(code)
    assert b[2] == [5] and len(b[10][0][1][0]) == 300
    assert b[10][0][5] == [163.0 + 120.0 * 24], "höjd: 163 för första raden, 120 per extra rad om 12 items"
    assert build_code.encode(5, "Test", "", []) is None, "inga items: ingen knapp"
    assert build_code.encode(0, "Test", "", [("x", [1])]) is None, "okänd hero: ingen knapp"
    huge = [("x" * 100, list(range(3_000_000_000, 3_000_003_000)))]
    assert build_code.encode(5, "Test", "", huge) is None, "över spelets gräns på 16 000 byte"


def match_site(monkey_responses):
    """Hemsidan med falsk API-klient. Returnerar (klient, api-anrop)."""
    import web.app as web_app
    calls = []

    class Fake(FakeAPI):
        def __init__(self, *a, **kw):
            super().__init__(monkey_responses)
            self.calls = calls
    original = web_app.DeadlockAPI
    web_app.DeadlockAPI = Fake
    return site_client(), calls, lambda: setattr(web_app, "DeadlockAPI", original)


def test_match_page_privacy_and_cache():
    setup_site()  # Alva och Bo offentliga, Cleo inte; alla tre spelade match 600 och 601
    def steam(params):
        asked = {int(a) for a in params["account_ids"].split(",")}
        assert ACC[CLEO] not in asked, "privat medlems namn ska inte ens efterfrågas"
        return [{"account_id": a, "personaname": f"Fiende {a}"} for a in asked]
    client, calls, restore = match_site({
        deadlock_api.METADATA_BULK_PATH: [raw_match()],
        deadlock_api.ITEMS_PATH: [{"id": 900, "name": "Kula", "item_slot_type": "weapon", "shopable": True}],
        deadlock_api.STEAM_PROFILES_PATH: steam,
    })
    try:
        r = client.get("/match/600")
        assert r.status_code == 200
        html = r.get_data(as_text=True)
        assert "Alva Akt" in html and "Bo Byrå" in html
        assert "Cleo Hemlig" not in html and str(ACC[CLEO]) not in html, "sekretessbelagd medlem syns"
        # Ägarens beslut 2026-12-05: övriga spelare visas med namn och länk till spelarsidan
        assert "Fiende 88001" in html and "/spelare/88001" in html
        assert "Vinst. Ingen vet riktigt hur" in html
        assert html.count("class=\"copy-build\"") == 6, "en Kopiera build-knapp per spelare"
        assert len(calls) == 3  # item-katalog + matchen + Steam-namn

        client.get("/match/600")
        assert len(calls) == 3, "andra besöket ska komma ur cachen, även namnen"

        # Ingen samtyckt medlem spelade: ingen sida och inget API-anrop
        add_match(CLEO, 700)
        assert client.get("/match/700").status_code == 404
        assert client.get("/match/999999").status_code == 404
        assert len(calls) == 3
    finally:
        restore()


def player_history(params=None):
    """Matchhistorik för främlingen 88001: mötte Alva och Bo i match 600 (de i lag 0, främlingen i lag 1, förlust),
    spelade med Alva i match 650 (samma lag, vinst) och en match utan oss."""
    return [history_row(600, team=1, result=0, outcome=2, hero=3),
            history_row(650, team=0, outcome=1, hero=3, start=NOW - 3 * HOUR),
            history_row(660, team=0, outcome=1, hero=4, start=NOW - 4 * HOUR)]


def test_player_summary_against_and_with():
    setup_site()
    add_match(ALVA, 650, team=0, won=1, start=NOW - 3 * HOUR)
    api = FakeAPI({
        deadlock_api.HISTORY_PATH.format(account_id=88001): player_history,
        deadlock_api.RANKS_BATCH_PATH: [{"account_id": 88001, "badge": 72}],
        deadlock_api.STEAM_PROFILES_PATH: [{"account_id": 88001, "personaname": "Fienden"}],
    })
    data = asyncio.run(stats.fetch_player(api, 88001))
    assert data["name"] == "Fienden" and data["badge"] == 72 and len(data["matches"]) == 3
    assert len(api.calls) == 3
    asyncio.run(stats.fetch_player(api, 88001))
    assert len(api.calls) == 3, "andra uppslaget ska komma ur cachen"

    s = stats.player_summary(data, stats.public_member_names())
    assert s["total"]["games"] == 3 and s["total"]["wins"] == 2
    # Match 600: Alva och Bo i samma lag mot främlingen räknas som EN match; Cleo (privat) är inte med
    assert s["against"]["games"] == 1 and s["against"]["wins"] == 0
    assert sorted(r["member"] for r in s["against"]["rows"]) == ["Alva Akt", "Bo Byrå"]
    # En rad per match med alla av oss i den, och per person: Alva och Bo har mött främlingen en gång var
    assert [(g["match_id"], sorted(u["member"] for u in g["us"])) for g in s["against"]["matches"]] == \
        [(600, ["Alva Akt", "Bo Byrå"])]
    assert [(p["member"], p["games"], p["wins"]) for p in s["against"]["people"]] == [("Alva Akt", 1, 0), ("Bo Byrå", 1, 0)]
    assert s["with"]["games"] == 1 and s["with"]["wins"] == 1
    assert [m["our_match"] for m in s["recent"]] == [True, True, False]

    # Boten skickar alla medlemmar, även den privata
    every = {r["account_id"]: r["discord_id"] for r in stats.all_members()}
    assert len(stats.player_summary(data, every)["against"]["rows"]) == 3


def test_player_page_only_for_players_from_shown_matches():
    setup_site()
    client, calls, restore = match_site({
        deadlock_api.METADATA_BULK_PATH: [raw_match()],
        deadlock_api.ITEMS_PATH: [{"id": 900, "name": "Kula", "item_slot_type": "weapon", "shopable": True}],
        deadlock_api.STEAM_PROFILES_PATH: lambda p: [{"account_id": int(a), "personaname": f"Fiende {a}"}
                                                     for a in p["account_ids"].split(",")],
        deadlock_api.HISTORY_PATH.format(account_id=88001): player_history,
        deadlock_api.RANKS_BATCH_PATH: [{"account_id": 88001, "badge": 0}],
    })
    try:
        assert client.get("/spelare/88001").status_code == 404, "ingen sida innan matchen visats"
        assert calls == [], "ett nekat uppslag ska inte kosta API-kvot"
        client.get("/match/600")
        r = client.get("/spelare/88001")
        html = r.get_data(as_text=True)
        assert r.status_code == 200 and "Fiende 88001" in html
        assert "Ni har mött Fiende 88001 1 gång" in html and "Alva Akt" in html
        mot_oss = html[html.index("<h2>Mot oss</h2>"):html.index("</section>", html.index("<h2>Mot oss</h2>"))]
        assert mot_oss.count('class="match match--') == 1, "en rad per match, inte en per medlem"
        assert "Alva Akt, Bo Byrå" in mot_oss and "versus-people" in mot_oss
        assert "Cleo Hemlig" not in html
        assert client.get(f"/spelare/{ACC[CLEO]}").status_code == 404, "privat medlem: ingen spelarsida"
        r = client.get(f"/spelare/{ACC[ALVA]}")
        assert r.status_code == 302 and r.headers["Location"].endswith(f"/medlem/{ACC[ALVA]}")
        assert client.get("/spelare/123456").status_code == 404, "godtyckliga konton går inte att slå upp"
    finally:
        restore()


# --- items och builds -------------------------------------------------------------

def add_items(*rows):
    """(item_id, namn, tier, slot, cost)"""
    with db.connect() as c:
        c.executemany("INSERT INTO items (item_id, name, tier, slot, cost, image) VALUES (?, ?, ?, ?, ?, NULL)", rows)


def stat(item_id, wins, matches, buy):
    return {"item_id": item_id, "wins": wins, "losses": matches - wins, "matches": matches, "avg_buy_time_s": buy}


def test_optimal_build_compares_within_tier():
    items = {i: {"item_id": i, "tier": t, "name": str(i)} for i, t in
             ((1, 1), (2, 1), (3, 1), (4, 1), (10, 4), (11, 4), (12, 4))}
    rows = [
        stat(1, 520, 1000, 120),    # tier 1, 52 %: bäst i sin tier
        stat(2, 480, 1000, 200),    # tier 1, 48 %: sämre än snittet
        stat(3, 16, 20, 150),       # 80 % på 20 matcher: för få, räknas inte
        stat(4, 70, 90, 100),       # under en tiondel av tierns mest köpta: nisch, räknas inte
        stat(10, 640, 1000, 1500),  # tier 4, 64 %: rå winrate högst av alla, men snittet i tier 4
        stat(11, 700, 1000, 1700),  # tier 4, 70 %: bäst i sin tier
        stat(12, 580, 1000, 1600),
        stat(99, 999, 1000, 100),   # okänt item (inte i katalogen)
    ]
    result = stats.optimal_build(rows, items)
    early, late = result["phases"]["early"], result["phases"]["late"]
    assert [s["item_id"] for s in early] == [1, 2], "ordning efter köptid"
    assert early[0]["edge"] > 0 > early[1]["edge"]
    assert {s["item_id"] for s in late} == {10, 11, 12} and result["phases"]["mid"] == []
    best = max(late, key=lambda s: s["edge"])
    assert best["item_id"] == 11 and abs(best["winrate"] - 0.7) < 1e-9
    assert result["considered"] == 5
    stats.OPTIMAL_SIZES["late"], old = 1, stats.OPTIMAL_SIZES["late"]
    try:
        assert [s["item_id"] for s in stats.optimal_build(rows, items)["phases"]["late"]] == [11]
    finally:
        stats.OPTIMAL_SIZES["late"] = old


def test_optimal_build_compares_within_tier_and_phase():
    """Ett billigt item som köps sent jämförs med andra sena köp i samma tier, inte med tierns tidiga köp."""
    items = {i: {"item_id": i, "tier": t, "name": str(i)} for i, t in ((1, 2), (2, 2), (3, 2), (4, 2), (5, 1))}
    rows = [
        stat(1, 500, 1000, 300),    # tier 2, tidigt, 50 %
        stat(2, 500, 1000, 400),
        stat(3, 580, 1000, 1500),   # tier 2, sent, 58 %: såg ut som +6 pp mot hela tiern
        stat(4, 540, 1000, 1600),   # tier 2, sent, 54 %: under de andra sena köpen
        stat(5, 600, 1000, 1400),   # ensam i tier 1 sent: inget att jämföra med
    ]
    late = {s["item_id"]: s for s in stats.optimal_build(rows, items)["phases"]["late"]}
    assert late[3]["edge"] > 0 > late[4]["edge"]
    assert late[3]["edge"] < 0.02, "jämförs med sena köp (56 %), inte med hela tiern (53 %)"
    assert abs(late[5]["edge"]) < 1e-9


def test_parse_build_and_params_round_trip():
    heroes = {1: {"name": "Haze"}, 7: {"name": "Mo & Krill"}}
    items = {900: {}, 901: {}, 902: {}}
    b = stats.parse_build({"hero": "mo-krill", "e": "900,900,abc,5", "l": "902,901", "namn": "  glas   kanon "},
                          heroes, items)
    assert b == {"hero_id": 7, "name": "glas kanon", "phases": {"early": [900], "mid": [], "late": [902, 901]}}
    assert stats.build_params(b, heroes) == {"hero": "mo-krill", "e": "900", "l": "902,901", "namn": "glas kanon"}
    assert stats.parse_build(stats.build_params(b, heroes), heroes, items) == b
    assert stats.parse_build({"hero": "1", "m": "901"}, heroes, items)["name"] == "Haze-build"
    for bad in ({"hero": "nobody", "e": "900"}, {"hero": "haze"}, {"hero": "haze", "e": "5,6"}):
        try:
            stats.parse_build(bad, heroes, items)
            raise AssertionError(f"ska nekas: {bad}")
        except stats.BuildError:
            pass


def test_saved_builds_owner_limit_and_privacy():
    setup_site()  # Alva och Bo offentliga, Cleo privat
    add_items((900, "Kula", 1, "weapon", 500))
    build = {"hero_id": 1, "name": "A", "phases": {"early": [900], "mid": [], "late": []}}
    a = stats.save_build(ALVA, build, now=NOW)
    c = stats.save_build(CLEO, {**build, "name": "C"}, now=NOW + 1)
    assert [b["id"] for b in stats.saved_builds()] == [c, a]
    assert [b["id"] for b in stats.saved_builds(discord_id=ALVA)] == [a]
    site = {b["name"]: b for b in stats.site_builds()}
    assert site["A"]["author"] == "Alva Akt" and site["C"]["author"] is None, "privat medlem syns inte med namn"
    assert "discord_id" not in site["A"]
    assert stats.delete_build(a, BO) is False, "bara den som sparade får ta bort"
    assert stats.delete_build(a, ALVA) is True and stats.site_build(a) is None
    old, stats.MAX_BUILDS_PER_MEMBER = stats.MAX_BUILDS_PER_MEMBER, 1
    try:
        stats.save_build(CLEO, build)
        raise AssertionError("taket ska gälla")
    except stats.BuildError:
        pass
    finally:
        stats.MAX_BUILDS_PER_MEMBER = old


def test_item_stats_fetched_once_per_day():
    reset_db()
    api = FakeAPI({deadlock_api.ITEM_STATS_PATH: [
        {"item_id": 900, "bucket": 0, "wins": 6, "losses": 4, "matches": 10, "avg_buy_time_s": 321.5, "players": 9},
    ]})
    rows = asyncio.run(stats.fetch_item_stats(api, 1, "hög", now=NOW))
    assert rows == [{"item_id": 900, "wins": 6, "losses": 4, "matches": 10, "avg_buy_time_s": 321.5}]
    assert api.calls == [(deadlock_api.ITEM_STATS_PATH, {"hero_id": 1, "min_average_badge": 101, "max_average_badge": 116})]
    assert stats.cached_item_stats(1, "hög", now=NOW + 60) == rows
    assert stats.cached_item_stats(1, "alla", now=NOW + 60) is None
    assert stats.cached_item_stats(1, "hög", now=NOW + stats.ITEM_STATS_MAX_AGE + 1) is None
    asyncio.run(stats.fetch_item_stats(api, 2, "alla", now=NOW))
    assert api.calls[-1] == (deadlock_api.ITEM_STATS_PATH, {"hero_id": 2})


def test_build_pages():
    setup_site()
    add_items((900, "Kula", 1, "weapon", 500), (901, "Sköld", 2, "vitality", 1250), (902, "Glas", 4, "spirit", 6200))
    client, calls, restore = match_site({deadlock_api.ITEM_STATS_PATH: [
        stat(900, 520, 1000, 120), stat(901, 500, 1000, 700), stat(902, 600, 1000, 1500),
    ]})
    try:
        assert "Kula" in client.get("/items").get_data(as_text=True)
        assert client.get("/builds/ny?hero=haze&e=900").status_code == 200
        r = client.get("/build?hero=haze&e=900&m=901&namn=Test")
        html = r.get_data(as_text=True)
        assert r.status_code == 200 and "Test" in html and "Kopiera build" in html and "/build-spara länk:" in html
        assert "1 750" in html, "kostnad i souls"
        assert client.get("/build?hero=haze").status_code == 400
        build_id = stats.save_build(BO, stats.parse_build({"hero": "haze", "l": "902", "namn": "Bos"},
                                                          stats.hero_catalog(), stats.item_catalog()))
        page = client.get(f"/build/{build_id}").get_data(as_text=True)
        assert "Sparat av Bo Byrå" in page and "/build-spara" not in page
        assert "Bos" in client.get("/builds?hero=haze").get_data(as_text=True)
        assert client.get("/build/999").status_code == 404
        assert client.get("/builds/optimal?hero=Haze").headers["Location"].endswith("/builds/optimal/haze")
        opt = client.get("/builds/optimal/haze?rank=hög").get_data(as_text=True)
        assert "Optimal build · Ascendant–Eternus" in opt and "Glas" in opt and "Kopiera build" in opt
        client.get("/builds/optimal/haze?rank=hög")
        assert len(calls) == 1, "andra besöket ur cachen"
        assert client.get("/builds/optimal/nobody").status_code == 404
    finally:
        restore()


def mstat(item_id, enemy, wins, matches, buy):
    return {**stat(item_id, wins, matches, buy), "bucket": enemy}


def test_match_suggestion_against_lineup():
    items = {i: {"item_id": i, "tier": 1, "name": str(i)} for i in (1, 2, 3)}
    general = [stat(1, 550, 1000, 100), stat(2, 500, 1000, 110), stat(3, 450, 1000, 120)]
    matchup = [  # mot fiende 20 och 21 vänder det: item 3 vinner, item 1 förlorar
        mstat(1, 20, 400, 1000, 100), mstat(3, 20, 650, 1000, 200),
        mstat(1, 21, 450, 1000, 120), mstat(3, 21, 600, 1000, 100), mstat(2, 21, 500, 1000, 110),
        mstat(1, 99, 900, 1000, 100),   # fiende som inte är med i matchen
    ]
    rows = {r["item_id"]: r for r in stats.lineup_rows(matchup, [20, 21])}
    assert rows[1]["matches"] == 2000 and rows[1]["wins"] == 850 and rows[1]["avg_buy_time_s"] == 110
    assert rows[3]["avg_buy_time_s"] == 150 and rows[2]["matches"] == 1000
    old = stats.OPTIMAL_SIZES["early"]
    stats.OPTIMAL_SIZES["early"] = 1
    try:
        s = stats.match_suggestion(general, matchup, [20, 21], items)
        assert s["against"] and [x["item_id"] for x in s["build"]["phases"]["early"]] == [3] and s["new"] == {3}
        assert [x["item_id"] for x in s["general"]["phases"]["early"]] == [1]
        fallback = stats.match_suggestion(general, matchup, [77], items)  # ingen data mot fienden
        assert not fallback["against"] and fallback["build"] == fallback["general"]
        assert not stats.match_suggestion(general, None, [], items)["against"]
    finally:
        stats.OPTIMAL_SIZES["early"] = old


def test_counter_items_lift_against_enemy():
    items = {i: {"item_id": i, "tier": 2} for i in (1, 2, 3, 4, 5, 6)}
    general = [stat(1, 500, 1000, 100), stat(2, 500, 1000, 100), stat(3, 600, 1000, 100),
               stat(4, 500, 1000, 100), stat(5, 20, 40, 100), stat(6, 1400, 3000, 100)]
    matchup = [
        mstat(1, 20, 650, 1000, 100),   # +15 pp före krympning: tydlig counter
        mstat(2, 20, 80, 100, 100),     # 80 % på 100 matcher: krymps till 60 %, alltså +10 pp
        mstat(3, 20, 600, 1000, 100),   # samma som vanligt: ingen counter
        mstat(4, 20, 60, 90, 100),      # för få matcher
        mstat(5, 20, 900, 1000, 100),   # saknar vanlig winrate (för få matcher allmänt)
        mstat(6, 20, 1205, 3000, 100),  # vanligt köp som går sämre: snittet mot fiende 20 blir 50 %, som allmänt
        mstat(1, 21, 400, 1000, 100),   # sämre mot fiende 21
        mstat(1, 99, 900, 1000, 100),   # fiende som inte är med
    ]
    found = stats.counter_items(general, matchup, [20, 21, 20], items)
    assert [c["hero_id"] for c in found] == [20], "fiende utan counters utelämnas, dubbletter räknas en gång"
    picks = found[0]["items"]
    assert [p["item_id"] for p in picks] == [1, 2]
    assert round(picks[0]["lift"], 3) == 0.125 and picks[0]["winrate"] == 0.65 and picks[0]["base"] == 0.5
    assert round(picks[1]["lift"], 3) == 0.1
    assert stats.counter_items(general, None, [20], items) == []
    assert len(stats.counter_items(general, matchup, [20], items, limit=1)[0]["items"]) == 1


def test_counter_items_ignore_the_matchup_itself():
    """Mot en fiende där heroen förlorar går allt sämre; counters är det som går minst sämre än väntat."""
    items = {i: {"item_id": i, "tier": 2} for i in (1, 2, 3)}
    general = [stat(1, 5000, 10000, 100), stat(2, 5000, 10000, 100), stat(3, 5000, 10000, 100)]
    hard = [mstat(1, 20, 4000, 10000, 100), mstat(2, 20, 4000, 10000, 100), mstat(3, 20, 4600, 10000, 100)]
    found = stats.counter_items(general, hard, [20], items)
    assert [p["item_id"] for p in found[0]["items"]] == [3], "46 % när snittet mot fienden är 42 %"
    assert round(found[0]["items"][0]["base"], 2) == 0.42
    easy = [mstat(i, 21, 6000, 10000, 100) for i in (1, 2, 3)]
    assert stats.counter_items(general, easy, [21], items) == [], "lätt matchup gör inte allt till counters"


def test_typical_items_prefers_core_items():
    items = {1: {"tier": 1}, 3: {"tier": 3}, 4: {"tier": 4}, 5: {"tier": 4}}
    rows = [mstat(1, 7, 900, 9000, 100), mstat(3, 7, 50, 100, 900), mstat(4, 7, 300, 500, 1500),
            mstat(5, 8, 500, 900, 1500), mstat(42, 7, 9, 10, 1)]
    assert [t["item_id"] for t in stats.typical_items(rows, 7, items)] == [4, 3], "tier 3+ före billiga items"
    assert [t["item_id"] for t in stats.typical_items(rows, 9, items)] == []


def test_match_helper_page():
    setup_site()
    with db.connect() as c:
        c.execute("INSERT INTO heroes (hero_id, name) VALUES (2, 'Seven'), (3, 'Mo & Krill')")
    add_items((900, "Kula", 1, "weapon", 500), (901, "Sköld", 1, "vitality", 500), (902, "Glas", 4, "spirit", 6200))
    def item_stats(params):
        assert params.get("bucket") != "enemy_hero", "aldrig alla fiender på en gång: det gav 504"
        if params.get("enemy_hero_ids"):
            assert params["hero_id"] == 1 and params["enemy_hero_ids"] == 2
            return [stat(901, 700, 1000, 100), stat(900, 400, 1000, 100), stat(902, 500, 1000, 1500)]
        if params.get("bucket") == "hero":
            assert "hero_id" not in params
            return [mstat(902, 2, 500, 1000, 1500), mstat(900, 3, 500, 1000, 100)]
        return [stat(900, 600, 1000, 100), stat(901, 450, 1000, 120), stat(902, 500, 1000, 1500)]
    client, calls, restore = match_site({deadlock_api.ITEM_STATS_PATH: item_stats})
    try:
        empty = client.get("/matchhjalp")
        assert empty.status_code == 200 and calls == [], "tom sida kostar inget"
        page = empty.get_data(as_text=True)
        assert 'class="picker__hero" type="button" data-slug="haze"' in page, "hero-väljaren med ikoner"
        assert page.count('<select name="fiende">') == stats.TEAM_SIZE, "listorna finns kvar som formulärets fält"
        url = "/matchhjalp?du=haze&fiende=seven&fiende=&fiende=okand&lag=mo-krill&lag=haze"
        html = client.get(url).get_data(as_text=True)
        assert "Haze mot 1 fiende" in html and "Mot laget" in html and "Kopiera build" in html
        assert "Fienderna brukar köpa" in html and "Ditt lag brukar köpa" in html
        counters = html.split("<h2>Counters</h2>")[1].split("</section>")[0]
        assert "Sköld" in counters and "+19 pp" in counters and "Kula" not in counters and "Glas" not in counters
        assert len(calls) == 3
        client.get(url)
        assert len(calls) == 3, "allt cachat ett dygn"
        plain = client.get("/matchhjalp?du=haze").get_data(as_text=True)
        assert "Inga fiender valda" in plain and len(calls) == 3 and "<h2>Counters</h2>" not in plain
    finally:
        restore()


def test_match_helper_survives_a_busy_api():
    """En fiende utan svar fäller inte sidan, och bara det som saknas hämtas nästa gång."""
    setup_site()
    with db.connect() as c:
        c.execute("INSERT INTO heroes (hero_id, name) VALUES (2, 'Seven'), (3, 'Mo & Krill')")
    add_items((900, "Kula", 1, "weapon", 500), (901, "Sköld", 1, "vitality", 500))
    down = {3, "hero"}   # fiender och buckets som API:et inte svarar om just nu
    def item_stats(params):
        if "general" in down or params.get("enemy_hero_ids") in down or params.get("bucket") in down:
            raise RuntimeError("API:et är upptaget")
        if params.get("enemy_hero_ids"):
            return [stat(901, 700, 1000, 100), stat(900, 400, 1000, 100)]
        if params.get("bucket") == "hero":
            return [mstat(900, 2, 500, 1000, 100)]
        return [stat(900, 600, 1000, 100), stat(901, 450, 1000, 120)]
    client, calls, restore = match_site({deadlock_api.ITEM_STATS_PATH: item_stats})
    url = "/matchhjalp?du=haze&fiende=seven&fiende=mo-krill"
    try:
        html = client.get(url).get_data(as_text=True)
        assert "Haze mot 1 fiende" in html and "Sköld" in html.split("<h2>Counters</h2>")[1]
        assert "hann inte svara om Mo &amp; Krill, så den räknas inte med" in html
        assert "vad heroes brukar köpa. Ladda om" in html and "Fienderna brukar köpa" not in html
        assert len(calls) == 4
        only = client.get("/matchhjalp?du=haze&fiende=mo-krill").get_data(as_text=True)
        assert "Utan siffror mot fienderna" in only and "<h2>Counters</h2>" not in only and "Kopiera build" in only
        down.clear()
        before = len(calls)
        html = client.get(url).get_data(as_text=True)
        assert "Haze mot 2 fiender" in html and "hann inte svara" not in html and "Fienderna brukar köpa" in html
        assert len(calls) == before + 2, "bara fienden och det vanliga som saknades"
        down.update({2, 3, "hero", "general"})
        with db.connect() as c:   # allt är för gammalt, och API:et svarar inte alls
            c.execute("UPDATE analytics_cache SET fetched_at = 1")
            c.execute("UPDATE item_stats_cache SET fetched_at = 1")
        html = client.get(url).get_data(as_text=True)
        assert "Haze mot 2 fiender" in html and "Fienderna brukar köpa" in html, "äldre cache är bättre än inget"
        assert "Deadlock API svarade inte" in client.get("/matchhjalp?du=seven").get_data(as_text=True)
    finally:
        restore()


def test_match_helper_rows_share_one_deadline():
    """En fiende som hänger kostar högst tidsgränsen, och det som hann svara finns kvar."""
    setup_site()

    class Slow(FakeAPI):
        async def _get(self, path, params=None, attempts=4, max_wait=60):
            assert (attempts, max_wait) == (2, 5), "snabba försök när någon väntar"
            if params.get("enemy_hero_ids") in (3, 4):
                await asyncio.sleep(30)
            return [stat(900, 600, 1000, 100)]
    started = time.monotonic()
    data = asyncio.run(stats.match_helper_rows(Slow(), 1, [2, 3, 4, 2], "alla", typical=False, now=NOW, timeout=0.2))
    assert time.monotonic() - started < 5
    assert data["missing"] == [3, 4] and [r["bucket"] for r in data["matchup"]] == [2] and data["typical"] == []
    # Gamla rader för alla fiender (före 2026-12-26) räknas en gång per fiende, inte en gång per anrop.
    stats._store_analytics("matchup:1:hög", [mstat(900, 2, 1, 2, 3), mstat(900, 3, 1, 2, 3)], now=NOW)
    data = asyncio.run(stats.match_helper_rows(Slow(), 1, [2, 3], "hög", typical=False, now=NOW, timeout=0.2))
    assert len(data["matchup"]) == 2 and data["missing"] == []


def test_build_commands():
    setup_site()
    add_items((900, "Kula", 1, "weapon", 500))
    from cogs.builds import Builds, link_params
    assert link_params("http://x:8000/build?hero=haze&e=900&namn=a+b") == {"hero": "haze", "e": "900", "namn": "a b"}
    cog = Builds.__new__(Builds)
    cog.bot = MagicMock()
    cog.bot.api = FakeAPI({deadlock_api.HEROES_PATH: [{"id": 1, "name": "Haze"}]})
    i = interaction(ALVA)
    asyncio.run(Builds.save.callback(cog, i, "http://x:8000/build?hero=haze&e=900", "Glaskanon"))
    assert "Sparat: **Glaskanon**" in sent_text(i.response.send_message)
    i = interaction(ALVA)
    asyncio.run(Builds.save.callback(cog, i, "http://x:8000/build?hero=haze", None))
    assert i.response.send_message.call_args.kwargs.get("ephemeral") is True
    i = interaction(BO)
    asyncio.run(Builds.list_builds.callback(cog, i, "Haze", None))
    assert "Glaskanon" in i.response.send_message.call_args.kwargs["embed"].description
    build_id = stats.saved_builds()[0]["id"]
    i = interaction(BO)
    asyncio.run(Builds.delete.callback(cog, i, build_id))
    assert "Andras builds" in sent_text(i.response.send_message) and stats.saved_builds()
    i = interaction(ALVA)
    asyncio.run(Builds.delete.callback(cog, i, build_id))
    assert stats.saved_builds() == []


def test_counters_command():
    setup_site()
    with db.connect() as c:
        c.execute("INSERT INTO heroes (hero_id, name) VALUES (2, 'Seven')")
    add_items((900, "Kula", 1, "weapon", 500), (901, "Sköld", 1, "vitality", 500), (902, "Glas", 4, "spirit", 6200))
    def item_stats(params):
        assert "bucket" not in params, "bara den valda fienden, inte alla fiender på en gång"
        if params.get("enemy_hero_ids") == 2:   # API:et svarar utan bucket när man filtrerar på fiende
            return [stat(901, 7000, 10000, 100), stat(900, 4000, 10000, 100), stat(902, 500, 1000, 1500)]
        if params.get("enemy_hero_ids"):
            return []
        return [stat(900, 600, 1000, 100), stat(901, 450, 1000, 120), stat(902, 500, 1000, 1500)]
    from cogs.builds import Builds
    cog = Builds.__new__(Builds)
    cog.bot = MagicMock()
    cog.bot.api = FakeAPI({deadlock_api.ITEM_STATS_PATH: item_stats})
    i = interaction(ALVA)
    asyncio.run(Builds.counters.callback(cog, i, "Haze", "Seven", None))
    embed = i.followup.send.call_args.kwargs["embed"]
    assert embed.title == "Counters mot Seven som Haze"
    assert "**Sköld** +21 pp · 70 % mot Seven, väntat 48 % · 10 000 matcher" in embed.description
    assert "Kula" not in embed.description and "Glas" not in embed.description
    assert len(cog.bot.api.calls) == 2
    i = interaction(ALVA)
    asyncio.run(Builds.counters.callback(cog, i, "Haze", "Seven", None))
    assert len(cog.bot.api.calls) == 2, "cachat ett dygn, samma cache som hemsidan"
    i = interaction(ALVA)
    asyncio.run(Builds.counters.callback(cog, i, "Haze", "Okänd", None))
    assert "Ingen hero heter Okänd" in sent_text(i.response.send_message) and len(cog.bot.api.calls) == 2
    i = interaction(ALVA)
    asyncio.run(Builds.counters.callback(cog, i, "Seven", "Haze", None))  # inga matchup-rader för Seven mot Haze
    assert "Inget item sticker ut" in i.followup.send.call_args.kwargs["embed"].description


def test_counter_rows_survive_a_busy_api():
    """504 från API:et: snabbt uppgivet, äldre cache används, och Matchhjälpens rader återanvänds."""
    setup_site()
    general = [stat(900, 600, 1000, 100)]
    vs = [stat(900, 700, 1000, 100)]
    ok = FakeAPI({deadlock_api.ITEM_STATS_PATH: lambda p: vs if p.get("enemy_hero_ids") else general})
    g, m = asyncio.run(stats.counter_rows(ok, 1, 2, "alla", now=NOW))
    assert g == general and m[0]["bucket"] == 2 and len(ok.calls) == 2

    class Busy(FakeAPI):
        async def _get(self, path, params=None, attempts=4, max_wait=60):
            self.calls.append((path, attempts, max_wait))
            raise RuntimeError("API:et är upptaget")
    busy = Busy()
    later = NOW + 3 * stats.ITEM_STATS_MAX_AGE
    g, m = asyncio.run(stats.counter_rows(busy, 1, 2, "alla", now=later))
    assert g == general and m[0]["wins"] == 700, "gammal cache är bättre än inget"
    assert busy.calls and all(c[1:] == (2, 5) for c in busy.calls), "ger upp snabbt när någon väntar"
    try:
        asyncio.run(stats.counter_rows(busy, 1, 3, "alla", now=later))
        raise AssertionError("ingen cache för fiende 3: felet ska fram")
    except RuntimeError:
        pass
    stats._store_analytics("matchup:1:alla", [mstat(900, 3, 100, 1000, 100)], now=later)
    asyncio.run(stats.fetch_item_stats(ok, 1, "alla", now=later))
    nothing = FakeAPI()   # varje anrop vore ett fel
    g, m = asyncio.run(stats.counter_rows(nothing, 1, 3, "alla", now=later + 60))
    assert m[0]["bucket"] == 3 and nothing.calls == [], "Matchhjälpens färska rader för alla fiender räcker"


def test_resolve_account_handles_vanity_links():
    class Steam:
        asked = []
        async def resolve_vanity(self, name):
            self.asked.append(name)
            return 76561198210694789 if name == "Deltahackzz" else None
    api = Steam()
    run = lambda text: asyncio.run(stats.resolve_account(api, text))
    assert run("https://steamcommunity.com/id/Deltahackzz/") == 76561198210694789 - stats.STEAM64_BASE
    assert run("steamcommunity.com/id/Deltahackzz") == 76561198210694789 - stats.STEAM64_BASE
    assert run("https://steamcommunity.com/id/finnsinte/") is None
    assert run("https://steamcommunity.com/profiles/76561198210694789") == 250429061
    assert run("Margus") is None and stats.vanity_name("Margus") is None, "vanligt namn: namnsökning, inte Steam"
    assert api.asked == ["Deltahackzz", "Deltahackzz", "finnsinte"], "Steam frågas bara för /id/-länkar"


def test_resolve_vanity_with_steam_key_never_leaks_key():
    import httpx
    seen = []

    def steam(request):
        seen.append(request)
        name = request.url.params.get("vanityurl")
        if name == "trottel":
            return httpx.Response(429)
        if name == "trasig":
            return httpx.Response(500)
        found = {"success": 1, "steamid": "76561198210694789"} if name == "Deltahackzz" else {"success": 42}
        return httpx.Response(200, json={"response": found})

    async def run():
        api = deadlock_api.DeadlockAPI("deadlock-nyckel", steam_key="hemlig-steam-nyckel")
        api._steam_transport = httpx.MockTransport(steam)
        try:
            assert await api.resolve_vanity("Deltahackzz") == 76561198210694789
            assert await api.resolve_vanity("deltahackzz") == 76561198210694789  # ur cachen
            assert await api.resolve_vanity("finnsinte") is None
            try:
                await api.resolve_vanity("trottel")
                raise AssertionError("429 ska ge SteamBusy")
            except deadlock_api.SteamBusy:
                pass
            try:
                await api.resolve_vanity("trasig")
                raise AssertionError("500 ska ge fel")
            except RuntimeError as e:
                assert "hemlig" not in str(e), "Steam-nyckeln får inte hamna i felmeddelandet (det loggas)"
        finally:
            await api.close()
    asyncio.run(run())
    assert len(seen) == 4, "samma namn ska bara slås upp en gång"
    assert all(r.url.host == "api.steampowered.com" for r in seen)
    assert all("x-api-key" not in r.headers for r in seen), "Deadlock-nyckeln får aldrig skickas till Steam"


def test_commands_only_in_command_channel():
    import discord
    from command_channel import redirect_text
    CMD, OTHER, THREAD = 500, 501, 502

    def inter(channel_id, *, parent=None, guild=True, mod=False, kind=discord.InteractionType.application_command):
        i = MagicMock()
        i.guild = MagicMock() if guild else None
        i.type = kind
        i.channel_id = channel_id
        i.channel = MagicMock(parent_id=parent)
        i.permissions.manage_messages = mod
        return i

    assert redirect_text(inter(OTHER), None) is None, "ingen kommandokanal: överallt"
    assert redirect_text(inter(CMD), CMD) is None
    assert redirect_text(inter(THREAD, parent=CMD), CMD) is None, "trådar i kommandokanalen"
    assert redirect_text(inter(OTHER, guild=False), CMD) is None, "direktmeddelanden"
    assert redirect_text(inter(OTHER, mod=True), CMD) is None, "moderatorer, t.ex. /matchdata publicera"
    assert redirect_text(inter(OTHER, kind=discord.InteractionType.autocomplete), CMD) is None
    assert f"<#{CMD}>" in redirect_text(inter(OTHER), CMD)
    assert redirect_text(inter(THREAD, parent=OTHER), CMD) is not None, "tråd i fel kanal"

    import bot as bot_module
    i = inter(OTHER)
    i.response.send_message = AsyncMock()
    original = bot_module.settings
    bot_module.settings = MagicMock(command_channel_id=CMD)
    try:
        tree = bot_module.ForbundTree.__new__(bot_module.ForbundTree)
        assert asyncio.run(tree.interaction_check(i)) is False
        assert i.response.send_message.call_args.kwargs["ephemeral"] is True
        assert f"<#{CMD}>" in i.response.send_message.call_args.args[0]
        assert asyncio.run(tree.interaction_check(inter(CMD))) is True
    finally:
        bot_module.settings = original


def test_player_command_in_discord():
    setup_site()
    add_match(ALVA, 650, team=0, won=1, start=NOW - 3 * HOUR)
    from cogs.deep import player_embed
    api = FakeAPI({
        deadlock_api.HISTORY_PATH.format(account_id=88001): player_history,
        deadlock_api.RANKS_BATCH_PATH: [{"account_id": 88001, "badge": 72}],
        deadlock_api.STEAM_PROFILES_PATH: [{"account_id": 88001, "personaname": "Fienden"}],
    })
    data = asyncio.run(stats.fetch_player(api, 88001))
    members = {r["account_id"]: r["discord_id"] for r in stats.all_members()}
    embed = player_embed(stats.player_summary(data, members), {1: "Haze"})
    fields = {f.name: f.value for f in embed.fields}
    assert embed.title == "Fienden" and "3 (2 V / 1 F)" == fields["Matcher"]
    assert f"<@{CLEO}>" in fields["Mot oss"], "i Discord syns alla medlemmar, även de som valt privat på hemsidan"
    match_lines = [line for line in fields["Mot oss"].splitlines() if line.startswith(("V ·", "F ·"))]
    assert len(match_lines) == 1 and match_lines[0].count("<@") == 3, "match 600 på en rad med alla tre"
    assert fields["Med oss"] == "1 match i samma lag, 1 vinst."


def test_match_page_pending_when_api_lacks_match():
    setup_site()
    with db.connect() as c:  # item-katalogen finns redan: bara matchanropet ska göras
        c.execute("INSERT INTO items (item_id, name) VALUES (900, 'Kula')")
    client, calls, restore = match_site({deadlock_api.METADATA_BULK_PATH: []})
    try:
        r = client.get("/match/601")
        html = r.get_data(as_text=True)
        assert r.status_code == 200 and "inte analyserad" in html
        assert "Alva Akt" in html and "Cleo Hemlig" not in html
        client.get("/match/601")
        assert len(calls) == 2, "en saknad match ska inte cachas: nytt försök vid nästa besök"
    finally:
        restore()


def test_member_page_links_to_matches():
    setup_site()
    html = site_client().get(f"/medlem/{ACC[ALVA]}").get_data(as_text=True)
    assert 'href="/match/600"' in html and 'href="/match/601"' in html


def test_help_sections_cover_every_cog():
    """En ny cog utan rubrik i help.SECTIONS hamnar under "Övrigt"."""
    import importlib
    from discord.ext import commands
    from cogs import help as help_cog
    named = {cog for cog, _ in help_cog.SECTIONS} | help_cog.HIDDEN
    found = set()
    for path in sorted((ROOT / "cogs").glob("*.py")):
        if path.stem == "__init__":
            continue
        module = importlib.import_module(f"cogs.{path.stem}")
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if issubclass(obj, commands.Cog) and obj.__module__ == module.__name__:
                found.add(obj.__cog_name__)
    missing = found - named
    assert not missing, f"saknar rubrik i help.SECTIONS: {missing}"


def local_ts(*args) -> int:
    import wrapped
    from datetime import datetime
    return int(datetime(*args, tzinfo=wrapped.TZ).timestamp())


def setup_wrapped():
    """Alva och Bo offentliga, Cleo privat. Matcher 2025, runt nyår och i januari 2026."""
    setup_site()
    with db.connect() as c:
        c.execute("DELETE FROM matches")
    add_match(ALVA, 1, won=1, start=local_ts(2024, 12, 31, 23, 59), deaths=40)          # förra året
    add_match(ALVA, 2, won=1, start=local_ts(2025, 1, 1, 0, 0), kills=20, deaths=1)     # första sekunden, natt
    add_match(ALVA, 3, won=0, start=local_ts(2025, 3, 1, 20), deaths=9, hero=2)
    add_match(ALVA, 4, won=0, start=local_ts(2025, 3, 2, 20), deaths=14, kills=1)
    add_match(ALVA, 5, won=0, start=local_ts(2025, 3, 2, 21), deaths=14, kills=6)
    add_match(ALVA, 6, won=0, start=local_ts(2025, 3, 3, 21), deaths=30, duration=300)  # avbruten: inte värst
    add_match(ALVA, 7, won=1, start=local_ts(2026, 1, 1, 0, 0), deaths=50)              # nästa år
    for mid in (3, 4):
        add_match(CLEO, mid, won=0, start=local_ts(2025, 3, mid - 2, 20))
    add_match(BO, 4, won=0, start=local_ts(2025, 3, 2, 20))


def test_wrapped_counts_only_the_calendar_year():
    import wrapped
    setup_wrapped()
    r = wrapped.recap(ACC[ALVA], 2025, public_only=False)
    assert (r["games"], r["wins"], r["night_games"], r["days"]) == (5, 1, 1, 4)
    assert [m["games"] for m in r["months"]] == [1, 0, 4] + [0] * 9
    assert r["worst"]["match_id"] == 4 and r["best"]["match_id"] == 2
    assert r["streaks"]["longest_loss"] == 4
    assert wrapped.day_span(r["streaks"]["loss_from"], r["streaks"]["loss_to"]) == "1 mars till 3 mars"
    assert r["busiest"] == {"day": "2 mars", "games": 2} and r["heroes"][0]["hero_id"] == 1
    assert r["title"]["name"] == "Turisten", "för få matcher för en riktig titel"
    assert r["partner"]["discord_id"] == CLEO, "i Discord räknas alla"
    assert wrapped.recap(ACC[ALVA], 2025, public_only=True)["partner"]["discord_id"] == BO, "Cleo är privat"
    assert wrapped.recap(ACC[BO], 2023, public_only=False) is None


def test_wrapped_nemesis_stays_within_the_year():
    import wrapped
    setup_wrapped()
    for mid in (1, 2, 3, 4, 5, 6, 7):
        add_roster(mid, (X, 1))
    r = wrapped.recap(ACC[ALVA], 2025, public_only=True)
    assert (r["nemesis"]["wins"], r["nemesis"]["games"]) == (4, 5)
    assert (r["rival"]["account_id"], r["rival"]["games"]) == (X, 5)


def test_wrapped_release_and_title():
    import wrapped
    assert wrapped.latest_year(local_ts(2026, 11, 30, 23, 59)) == 2025
    assert wrapped.latest_year(local_ts(2026, 12, 1)) == 2026
    assert wrapped.latest_year(local_ts(2027, 1, 1)) == 2026
    assert wrapped.in_season(local_ts(2027, 1, 31)) and not wrapped.in_season(local_ts(2027, 2, 1))
    base = {"games": 100, "wins": 50, "deaths": 500, "night_games": 0, "hero_count": 5, "streaks": {"longest_loss": 3},
            "heroes": [{"games": 30}]}
    assert wrapped.title(base)["name"] == "Vanlig dödlig"
    assert wrapped.title({**base, "night_games": 60})["name"] == "Nattugglan"
    assert wrapped.title({**base, "night_games": 30, "deaths": 1400})["name"] == "Feedern"


def test_wrapped_site_hides_private_members_and_future_years():
    setup_wrapped()
    client = site_client()
    page = client.get(f"/wrapped/2025/{ACC[ALVA]}")
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "Alva Akt" in html and "Bo Byrå" in html and "/match/4" in html
    assert "Cleo" not in html
    overview = client.get("/wrapped/2025").get_data(as_text=True)
    assert "Alva Akt" in overview and "Bo Byrå" in overview and "Cleo" not in overview
    assert client.get("/wrapped").status_code == 302
    for path in (f"/wrapped/2025/{ACC[CLEO]}", "/wrapped/2025/999", "/wrapped/2023", "/wrapped/2999",
                 f"/wrapped/2999/{ACC[ALVA]}", "/wrapped/0", f"/wrapped/99999/{ACC[ALVA]}"):
        assert client.get(path).status_code == 404, path


def test_wrapped_command():
    from cogs.wrapped import Wrapped
    setup_wrapped()
    cog = Wrapped.__new__(Wrapped)
    cog.bot = MagicMock()
    cog.bot.api = FakeAPI({deadlock_api.HEROES_PATH: [{"id": 1, "name": "Haze"}]})
    i = interaction(ALVA)
    i.user.display_name = "Alva"
    asyncio.run(Wrapped.show.callback(cog, i, None, 2025))
    fields = {f.name: f.value for f in i.response.send_message.call_args.kwargs["embed"].fields}
    assert fields["Längsta loss streak"] == "4 i rad, 1 mars till 3 mars"
    assert "**Haze**: 4 matcher" in fields["Mest spelade hero"] and "Match 4" in fields["Värsta matchen"]
    asyncio.run(Wrapped.show.callback(cog, i, None, 2100))
    assert "släpps i december 2100" in sent_text(i.response.send_message)
    asyncio.run(Wrapped.show.callback(cog, i, None, 2023))
    assert "inte en enda match 2023" in sent_text(i.response.send_message)


def test_no_discord_in_stats_layer():
    """stats.py och db.py ska kunna importeras av Flask-hemsidan utan discord."""
    for name in ("stats.py", "db.py", "wrapped.py"):
        source = (ROOT / name).read_text()
        assert "import discord" not in source and "from discord" not in source, name


# Prisbevakningens tester ligger i en egen fil men körs här, med samma tillfälliga databas (bara test_-funktionerna
# hämtas, så att filernas hjälpnamn inte krockar).
import test_pricewatch as _pricewatch_tests  # noqa: E402

globals().update({n: f for n, f in vars(_pricewatch_tests).items() if n.startswith("test_")})


# --- körning -----------------------------------------------------------------

def main(filters: list[str]) -> int:
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    if filters:
        tests = [(n, f) for n, f in tests if any(word in n for word in filters)]
    failed = 0
    for name, fn in tests:
        try:
            result = fn()
            if inspect.iscoroutine(result):
                asyncio.run(result)
            print(f"ok    {name}")
        except Exception:
            failed += 1
            print(f"FEL   {name}")
            traceback.print_exc()
    print(f"\n{len(tests) - failed} av {len(tests)} gick igenom.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
