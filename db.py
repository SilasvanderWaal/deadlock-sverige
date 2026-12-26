"""SQLite-lager. Delas med Flask-hemsidan senare (samma fil, samma schema)."""
import json
import os
import sqlite3
from contextlib import contextmanager

from config import settings

SCHEMA = """
-- Prisbevakning (/bevaka, pricewatch/). Hemsidan läser aldrig de här tabellerna.
CREATE TABLE IF NOT EXISTS watches (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          INTEGER NOT NULL,   -- Discord-id, vem som helst på servern (kräver inte /länka)
    guild_id         INTEGER,
    category         TEXT NOT NULL,      -- nyckel i pricewatch/categories.json
    name             TEXT NOT NULL,
    queries          TEXT NOT NULL,      -- JSON-lista
    include_terms    TEXT NOT NULL DEFAULT '[]',
    exclude_terms    TEXT NOT NULL DEFAULT '[]',
    max_price_used   INTEGER,
    max_price_new    INTEGER,
    product_urls     TEXT NOT NULL DEFAULT '[]',
    location         TEXT,               -- blocket_api.Location-namn; NULL = hela Sverige
    below_median_pct REAL NOT NULL DEFAULT 20,
    paused           INTEGER NOT NULL DEFAULT 0,
    created_at       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_watches_user ON watches (user_id);
CREATE TABLE IF NOT EXISTS listings (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,  -- kort id för knapparna i DM:et
    key        TEXT NOT NULL UNIQUE,                -- källa:id, t.ex. blocket:123 eller inet:https://...
    source     TEXT NOT NULL,
    title      TEXT NOT NULL,
    url        TEXT NOT NULL,
    condition  TEXT NOT NULL,   -- new / used
    auction    INTEGER NOT NULL DEFAULT 0,
    location   TEXT,
    ends_at    INTEGER,
    last_price INTEGER,
    first_seen INTEGER NOT NULL,
    last_seen  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS listing_prices (
    key   TEXT NOT NULL,
    ts    INTEGER NOT NULL,
    price INTEGER NOT NULL      -- en rad per prisändring
);
CREATE INDEX IF NOT EXISTS idx_listing_prices ON listing_prices (key, ts);
CREATE TABLE IF NOT EXISTS watch_listings (
    watch_id    INTEGER NOT NULL,   -- annonser som matchat bevakningen; underlag för medianen och lägsta sett
    listing_key TEXT NOT NULL,
    PRIMARY KEY (watch_id, listing_key)
);
CREATE TABLE IF NOT EXISTS user_listing_alerts (
    user_id       INTEGER NOT NULL,
    listing_key   TEXT NOT NULL,
    watch_id      INTEGER,
    alerted_price INTEGER,          -- lägsta pris användaren fått DM om; NULL = bara tystad
    alerted_at    INTEGER,
    muted         INTEGER NOT NULL DEFAULT 0,
    shared        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, listing_key)
);
CREATE TABLE IF NOT EXISTS pw_source_health (
    source       TEXT PRIMARY KEY,  -- blocket, tradera, prisjakt, inet, ...
    last_success INTEGER,
    last_error   TEXT,
    last_error_at INTEGER,
    failures     INTEGER NOT NULL DEFAULT 0,   -- omgångar i rad där allt misslyckades
    total_errors INTEGER NOT NULL DEFAULT 0,
    warned       INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pw_dm_blocked (
    user_id     INTEGER PRIMARY KEY,  -- användare som fått påminnelsen om stängda DM
    notified_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
    discord_id   INTEGER PRIMARY KEY,
    account_id   INTEGER NOT NULL UNIQUE,
    public_stats INTEGER NOT NULL DEFAULT 1,  -- syns på hemsidan; offentligt som standard (ägarens beslut 2026-11-28)
    visibility_set_at INTEGER,               -- när medlemmen själv valde med /synlighet; NULL = standardvalet
    linked_at    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS matches (
    match_id   INTEGER NOT NULL,
    account_id INTEGER NOT NULL,
    start_time INTEGER NOT NULL,
    hero_id    INTEGER,
    team       INTEGER,   -- player_team; NULL för rader hämtade innan kolumnen fanns
    match_mode INTEGER,   -- 1 Unranked, 4 Ranked
    kills     INTEGER NOT NULL DEFAULT 0,
    deaths     INTEGER NOT NULL DEFAULT 0,
    assists    INTEGER NOT NULL DEFAULT 0,
    won        INTEGER NOT NULL DEFAULT 0,
    duration_s INTEGER NOT NULL DEFAULT 0,
    net_worth  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (match_id, account_id)
);
CREATE INDEX IF NOT EXISTS idx_matches_time ON matches (start_time);
CREATE TABLE IF NOT EXISTS hero_totals (
    account_id INTEGER NOT NULL,
    hero_id    INTEGER NOT NULL,
    games      INTEGER NOT NULL,
    wins       INTEGER NOT NULL,
    kills      INTEGER NOT NULL DEFAULT 0,
    deaths     INTEGER NOT NULL DEFAULT 0,
    assists    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (account_id, hero_id)
);
CREATE TABLE IF NOT EXISTS profiles (
    discord_id INTEGER PRIMARY KEY,
    thread_id  INTEGER,   -- medlemmens forumpost (om PROFILE_FORUM_ID är satt)
    state      TEXT       -- senast synkade rank + mains, för att slippa onödiga uppdateringar
);
CREATE TABLE IF NOT EXISTS patches (
    link      TEXT PRIMARY KEY,   -- Steam-nyhetens länk, unik per patch
    title     TEXT NOT NULL,
    published INTEGER NOT NULL,
    body      TEXT NOT NULL,      -- Discord-markdown
    posted    INTEGER NOT NULL DEFAULT 0,  -- 1 = publicerad i PATCH_CHANNEL_ID (eller medvetet hoppad över)
    thread_id INTEGER,            -- tråden med fullständiga noter, om den finns
    impact_posted INTEGER         -- 1 = patchpåverkan publicerad
);
CREATE TABLE IF NOT EXISTS mates (
    account_id INTEGER NOT NULL,  -- medlemmen
    mate_id    INTEGER NOT NULL,  -- lagkamraten (medlem eller inte)
    games      INTEGER NOT NULL,
    wins       INTEGER NOT NULL,
    PRIMARY KEY (account_id, mate_id)
);
CREATE TABLE IF NOT EXISTS steam_names (
    account_id INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ranks (
    account_id      INTEGER PRIMARY KEY,
    badge           INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL,
    announced_badge INTEGER   -- senast annonserade badge; NULL = ingen baslinje än (annonseras inte)
);
CREATE TABLE IF NOT EXISTS scoreboard (
    period     TEXT NOT NULL,      -- 'vecka', 'månad', 'totalt'
    metric     TEXT NOT NULL,      -- API:ets sort_by, t.ex. avg_player_damage_per_match
    account_id INTEGER NOT NULL,
    value      REAL NOT NULL,
    matches    INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (period, metric, account_id)
);
CREATE TABLE IF NOT EXISTS rank_history (
    account_id INTEGER NOT NULL,
    badge      INTEGER NOT NULL,
    changed_at INTEGER NOT NULL,  -- när boten först såg denna badge (inte exakt när den ändrades i spelet)
    PRIMARY KEY (account_id, changed_at)
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,       -- t.ex. senaste veckorapportens ISO-vecka
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wallets (
    discord_id INTEGER PRIMARY KEY,
    balance    INTEGER NOT NULL      -- förbundskronor
);
CREATE TABLE IF NOT EXISTS bets (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    bettor_id    INTEGER NOT NULL,   -- discord_id
    target_id    INTEGER NOT NULL,   -- discord_id för medlemmen vars nästa match avgör
    outcome      INTEGER NOT NULL,   -- 1 vinst/över, 0 förlust/under
    stake        INTEGER NOT NULL,
    odds         REAL NOT NULL,
    placed_at    INTEGER NOT NULL,
    status       TEXT NOT NULL DEFAULT 'open',  -- open, won, lost, refunded
    match_id     INTEGER,
    settled_at   INTEGER,
    kind         TEXT NOT NULL DEFAULT 'win',   -- win, deaths, kills, length (stats.BET_MARKETS)
    line         REAL                -- över/under-linjen när vadet lades (minuter för length), NULL för win
);
CREATE INDEX IF NOT EXISTS idx_bets_status ON bets (status);
CREATE TABLE IF NOT EXISTS challenge_done (
    week       TEXT NOT NULL,        -- ISO-vecka, t.ex. 2026-W49
    challenge  TEXT NOT NULL,
    discord_id INTEGER NOT NULL,
    done_at    INTEGER NOT NULL,
    PRIMARY KEY (week, challenge, discord_id)
);
CREATE TABLE IF NOT EXISTS role_holders (
    role       TEXT NOT NULL,        -- prestationsrollens namn
    discord_id INTEGER NOT NULL,     -- sparas eftersom boten saknar medlems-intent och inte kan lista rollinnehavare
    PRIMARY KEY (role, discord_id)
);
CREATE TABLE IF NOT EXISTS heroes (
    hero_id INTEGER PRIMARY KEY,  -- hjältekatalog ur /v1/assets/heroes, så att hemsidan klarar sig utan API:et
    name    TEXT NOT NULL,
    image   TEXT,                 -- liten porträttbild (publik URL)
    color   TEXT                  -- hjältens färg, #RRGGBB
);
CREATE TABLE IF NOT EXISTS items (
    item_id INTEGER PRIMARY KEY,  -- shop-items ur /v1/assets/items, för matchsidans byggen
    name    TEXT NOT NULL,
    tier    INTEGER,
    slot    TEXT,                 -- weapon, vitality, spirit
    cost    INTEGER,
    image   TEXT
);
CREATE TABLE IF NOT EXISTS item_stats_cache (
    hero_id    INTEGER NOT NULL,     -- global itemstatistik per hero och rankspann (optimal build), högst en gång per dygn
    bracket    TEXT NOT NULL,        -- stats.RANK_BRACKETS
    data       TEXT NOT NULL,        -- JSON: DeadlockAPI.item_stats
    fetched_at INTEGER NOT NULL,
    PRIMARY KEY (hero_id, bracket)
);
CREATE TABLE IF NOT EXISTS analytics_cache (
    key        TEXT PRIMARY KEY,     -- matchhjälpen: "matchup:<hero>:<fiende>:<rankspann>" och "typical:<rankspann>"
    data       TEXT NOT NULL,        -- JSON: DeadlockAPI.item_stats med bucket
    fetched_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS builds (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    discord_id INTEGER NOT NULL,     -- vem som sparade den (/build spara), den enda som kan ta bort den
    hero_id    INTEGER NOT NULL,
    name       TEXT NOT NULL,
    items      TEXT NOT NULL,        -- JSON: {"early": [item_id], "mid": [...], "late": [...]}
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_builds_hero ON builds (hero_id);
CREATE TABLE IF NOT EXISTS player_cache (
    account_id INTEGER PRIMARY KEY,  -- spelaruppslag (/spelare på hemsidan och i Discord), för vem som helst
    data       TEXT NOT NULL,        -- JSON: {name, badge, matches: [matchhistorik som räknas]}
    fetched_at INTEGER NOT NULL      -- cachas en stund så att besök inte äter API-kvot
);
CREATE TABLE IF NOT EXISTS match_roster (
    match_id   INTEGER NOT NULL,     -- alla tolv spelare i medlemmarnas matcher (stats.refresh_rosters): driver
    account_id INTEGER NOT NULL,     -- nemesis och favoritoffer. Lagkamrater och motståndare, med lag och K/D/A.
    team       INTEGER,
    hero_id    INTEGER,
    kills      INTEGER NOT NULL DEFAULT 0,
    deaths     INTEGER NOT NULL DEFAULT 0,
    assists    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (match_id, account_id)
);
CREATE INDEX IF NOT EXISTS idx_roster_account ON match_roster (account_id);
CREATE TABLE IF NOT EXISTS roster_fetched (
    match_id   INTEGER PRIMARY KEY,  -- försökt hämta matchens spelare; found = 0 betyder att API:et inte hade den
    found      INTEGER NOT NULL,
    fetched_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS match_players (
    match_id   INTEGER NOT NULL,     -- alla spelare i matcher som hemsidan visat (ur match_cache): avgör vilka
    account_id INTEGER NOT NULL,     -- spelarsidor som finns, så att hemsidan inte blir en uppslagstjänst för alla
    PRIMARY KEY (match_id, account_id)
);
CREATE TABLE IF NOT EXISTS match_cache (
    match_id   INTEGER PRIMARY KEY,  -- hemsidans matchsida: avslutade matcher ändras inte, så de hämtas en gång
    data       TEXT NOT NULL,        -- JSON från DeadlockAPI.match_inspect
    fetched_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS match_feed (
    match_id  INTEGER NOT NULL,
    team      INTEGER NOT NULL,
    posted_at INTEGER NOT NULL,   -- ett inlägg per (match, lag): medlemmar kan ha spelat mot varandra
    PRIMARY KEY (match_id, team)
);
"""


@contextmanager
def connect():
    os.makedirs(os.path.dirname(settings.db_path) or ".", exist_ok=True)
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        # Migreringar för databaser skapade före en kolumn fanns.
        for table, column, kind in (
            ("matches", "team", "INTEGER"), ("matches", "match_mode", "INTEGER"),
            ("ranks", "announced_badge", "INTEGER"), ("patches", "impact_posted", "INTEGER"),
            ("members", "display_name", "TEXT"), ("members", "visibility_set_at", "INTEGER"),  # serverns visningsnamn, sparas vid profilsynk (för hemsidan)
            ("bets", "kind", "TEXT NOT NULL DEFAULT 'win'"), ("bets", "line", "REAL"),  # över/under-bets, 2026-12-11
        ):
            columns = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            if column not in columns:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        # Engångsmigrering 2026-11-28: offentligt blev standard (ägarens beslut). Medlemmar som länkade när privat var
        # standard görs offentliga en gång; den som därefter väljer privat med /synlighet får behålla det.
        if not conn.execute("SELECT 1 FROM meta WHERE key = 'visibility_default_public'").fetchone():
            conn.execute("UPDATE members SET public_stats = 1 WHERE visibility_set_at IS NULL")
            conn.execute("INSERT INTO meta (key, value) VALUES ('visibility_default_public', '1')")
        # Engångsrensning 2026-12-26: matchsidan tog final_stats när en spelare hade 0 kills, deaths eller assists,
        # så cachade matcher kan visa 16/1/22 i stället för 16/0/22. Matcherna hämtas om vid nästa besök.
        if not conn.execute("SELECT 1 FROM meta WHERE key = 'match_cache_zero_stats'").fetchone():
            conn.execute("DELETE FROM match_cache")
            conn.execute("INSERT INTO meta (key, value) VALUES ('match_cache_zero_stats', '1')")
        # Rankhistorikens baslinje: ranker som fanns innan historiken infördes.
        conn.execute(
            "INSERT OR IGNORE INTO rank_history (account_id, badge, changed_at) "
            "SELECT account_id, badge, updated_at FROM ranks "
            "WHERE account_id NOT IN (SELECT account_id FROM rank_history)"
        )
        # match_players infördes 2026-12-05: fyll i från matcher som cachades innan.
        for row in conn.execute(
            "SELECT match_id, data FROM match_cache WHERE match_id NOT IN (SELECT match_id FROM match_players)"
        ).fetchall():
            conn.executemany(
                "INSERT OR IGNORE INTO match_players (match_id, account_id) VALUES (?, ?)",
                [(row["match_id"], p["account_id"]) for p in json.loads(row["data"]).get("players", []) if p.get("account_id")],
            )
