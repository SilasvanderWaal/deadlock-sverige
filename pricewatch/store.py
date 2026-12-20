"""SQL för prisbevakningen, i botens databas (db.connect). Tabellerna står i db.SCHEMA."""
from __future__ import annotations

import json
import statistics
import time
from dataclasses import dataclass

import db

from .models import Listing, Watch

MEDIAN_DAYS = 60
DAY = 86400


def _now() -> int:
    return int(time.time())


def _watch(row) -> Watch:
    return Watch(
        id=row["id"], user_id=row["user_id"], guild_id=row["guild_id"], category=row["category"], name=row["name"],
        queries=json.loads(row["queries"]), include=json.loads(row["include_terms"]),
        exclude=json.loads(row["exclude_terms"]), max_price_used=row["max_price_used"],
        max_price_new=row["max_price_new"], product_urls=json.loads(row["product_urls"]), location=row["location"],
        paused=bool(row["paused"]), below_median_pct=row["below_median_pct"], created_at=row["created_at"],
    )


# --- bevakningar -----------------------------------------------------------------

def create_watch(w: Watch) -> int:
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO watches (user_id, guild_id, category, name, queries, include_terms, exclude_terms,"
            " max_price_used, max_price_new, product_urls, location, below_median_pct, paused, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,?)",
            (w.user_id, w.guild_id, w.category, w.name, json.dumps(w.queries), json.dumps(w.include),
             json.dumps(w.exclude), w.max_price_used, w.max_price_new, json.dumps(w.product_urls), w.location,
             w.below_median_pct, _now()),
        )
        return cur.lastrowid


def update_watch(w: Watch) -> None:
    """Sparar ändringar. Medianunderlaget nollställs: annonserna matchades mot de gamla reglerna."""
    with db.connect() as conn:
        conn.execute(
            "UPDATE watches SET category=?, name=?, queries=?, include_terms=?, exclude_terms=?, max_price_used=?,"
            " max_price_new=?, product_urls=?, location=? WHERE id=?",
            (w.category, w.name, json.dumps(w.queries), json.dumps(w.include), json.dumps(w.exclude),
             w.max_price_used, w.max_price_new, json.dumps(w.product_urls), w.location, w.id),
        )
        conn.execute("DELETE FROM watch_listings WHERE watch_id = ?", (w.id,))


def get_watch(watch_id: int) -> Watch | None:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM watches WHERE id = ?", (watch_id,)).fetchone()
    return _watch(row) if row else None


def user_watches(user_id: int) -> list[Watch]:
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM watches WHERE user_id = ? ORDER BY id", (user_id,)).fetchall()
    return [_watch(r) for r in rows]


def active_watches() -> list[Watch]:
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM watches WHERE paused = 0 ORDER BY id").fetchall()
    return [_watch(r) for r in rows]


def set_paused(watch_id: int, paused: bool) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE watches SET paused = ? WHERE id = ?", (int(paused), watch_id))


def delete_watch(watch_id: int) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM watches WHERE id = ?", (watch_id,))
        conn.execute("DELETE FROM watch_listings WHERE watch_id = ?", (watch_id,))


# --- annonser och prishistorik -------------------------------------------------------

@dataclass
class Before:
    """En annons som den såg ut före omgången. Läses en gång för alla bevakningar (se engine)."""

    prev_price: int | None
    window_min: int | None
    history_points: int


def snapshot(keys: list[str], new_low_days: int) -> dict[str, Before]:
    since = _now() - new_low_days * DAY
    out: dict[str, Before] = {}
    with db.connect() as conn:
        for key in keys:
            row = conn.execute("SELECT last_price FROM listings WHERE key = ?", (key,)).fetchone()
            window_min, points = conn.execute(
                "SELECT (SELECT MIN(price) FROM listing_prices WHERE key = ? AND ts >= ?),"
                " (SELECT COUNT(*) FROM listing_prices WHERE key = ?)",
                (key, since, key),
            ).fetchone()
            out[key] = Before(row["last_price"] if row else None, window_min, points)
    return out


def upsert_listings(listings: list[Listing]) -> None:
    """Sparar en omgångs annonser. En prispunkt bara när priset ändrats, så historiken hålls liten."""
    now = _now()
    with db.connect() as conn:
        for l in listings:
            row = conn.execute("SELECT last_price FROM listings WHERE key = ?", (l.key,)).fetchone()
            ends = int(l.ends_at.timestamp()) if l.ends_at else None
            if row is None:
                conn.execute(
                    "INSERT INTO listings (key, source, title, url, condition, auction, location, ends_at, last_price,"
                    " first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (l.key, l.source, l.title, l.url, l.condition, int(l.auction), l.location, ends, l.price, now, now),
                )
            else:
                conn.execute(
                    "UPDATE listings SET title=?, url=?, auction=?, location=?, ends_at=?, last_price=?, last_seen=?"
                    " WHERE key=?",
                    (l.title, l.url, int(l.auction), l.location, ends, l.price, now, l.key),
                )
            if l.price is not None and (row is None or row["last_price"] != l.price):
                conn.execute("INSERT INTO listing_prices (key, ts, price) VALUES (?,?,?)", (l.key, now, l.price))


def link_watch_listings(watch_id: int, keys: list[str]) -> None:
    with db.connect() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO watch_listings (watch_id, listing_key) VALUES (?, ?)", [(watch_id, k) for k in keys]
        )


def used_median(watch_id: int, exclude_key: str | None = None, days: int = MEDIAN_DAYS) -> tuple[float | None, int]:
    """Medianen av senaste priset för begagnade annonser med fast pris som matchat bevakningen (bud drar ner den)."""
    since = _now() - days * DAY
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT l.last_price FROM watch_listings wl JOIN listings l ON l.key = wl.listing_key"
            " WHERE wl.watch_id = ? AND l.condition = 'used' AND l.auction = 0 AND l.last_seen >= ?"
            " AND l.last_price IS NOT NULL AND l.key != ?",
            (watch_id, since, exclude_key or ""),
        ).fetchall()
    prices = [r[0] for r in rows]
    return (statistics.median(prices), len(prices)) if prices else (None, 0)


def lowest_seen(watch_id: int) -> tuple[int, str] | None:
    """(lägsta pris, källa) bland annonser och produktsidor som matchat bevakningen. Auktionsbud räknas inte."""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT MIN(p.price) AS price, l.source FROM watch_listings wl"
            " JOIN listings l ON l.key = wl.listing_key JOIN listing_prices p ON p.key = l.key"
            " WHERE wl.watch_id = ? AND l.auction = 0",
            (watch_id,),
        ).fetchone()
    return (row["price"], row["source"]) if row and row["price"] is not None else None


def listing_by_id(listing_id: int) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    return dict(row) if row else None


def listing_id(key: str) -> int | None:
    with db.connect() as conn:
        row = conn.execute("SELECT id FROM listings WHERE key = ?", (key,)).fetchone()
    return row["id"] if row else None


# --- DM per användare ---------------------------------------------------------------------

def alert_state(user_id: int, key: str) -> tuple[int | None, bool, bool]:
    """(lägsta aviserade pris, tystad, delad) för användaren och annonsen."""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT alerted_price, muted, shared FROM user_listing_alerts WHERE user_id = ? AND listing_key = ?",
            (user_id, key),
        ).fetchone()
    return (row["alerted_price"], bool(row["muted"]), bool(row["shared"])) if row else (None, False, False)


def mark_alerted(user_id: int, key: str, watch_id: int, price: int | None) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO user_listing_alerts (user_id, listing_key, watch_id, alerted_price, alerted_at)"
            " VALUES (?,?,?,?,?) ON CONFLICT (user_id, listing_key) DO UPDATE SET"
            " watch_id = excluded.watch_id, alerted_price = excluded.alerted_price, alerted_at = excluded.alerted_at",
            (user_id, key, watch_id, price, _now()),
        )


def mute(user_id: int, key: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO user_listing_alerts (user_id, listing_key, muted) VALUES (?,?,1)"
            " ON CONFLICT (user_id, listing_key) DO UPDATE SET muted = 1",
            (user_id, key),
        )


def mark_shared(user_id: int, key: str) -> bool:
    """True första gången, False om användaren redan delat annonsen."""
    with db.connect() as conn:
        cur = conn.execute(
            "UPDATE user_listing_alerts SET shared = 1 WHERE user_id = ? AND listing_key = ? AND shared = 0",
            (user_id, key),
        )
        return cur.rowcount == 1


def dm_blocked_notified(user_id: int) -> bool:
    with db.connect() as conn:
        return conn.execute("SELECT 1 FROM pw_dm_blocked WHERE user_id = ?", (user_id,)).fetchone() is not None


def set_dm_blocked(user_id: int, blocked: bool) -> None:
    """Påminnelsen om stängda DM skickas en gång; nollställs när ett DM går fram igen."""
    with db.connect() as conn:
        if blocked:
            conn.execute("INSERT OR IGNORE INTO pw_dm_blocked (user_id, notified_at) VALUES (?, ?)", (user_id, _now()))
        else:
            conn.execute("DELETE FROM pw_dm_blocked WHERE user_id = ?", (user_id,))


# --- källornas hälsa --------------------------------------------------------------------------

WARN_AFTER = 5  # omgångar i rad


def record_success(source: str, errors: int = 0, error: str | None = None) -> None:
    """Minst ett anrop lyckades i omgången. `errors` räknar de som ändå misslyckades (syns i status)."""
    now = _now()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO pw_source_health (source, last_success, failures, warned, total_errors, last_error,"
            " last_error_at) VALUES (?, ?, 0, 0, ?, ?, ?) ON CONFLICT (source) DO UPDATE SET"
            " last_success = excluded.last_success, failures = 0, warned = 0,"
            " total_errors = total_errors + excluded.total_errors,"
            " last_error = COALESCE(excluded.last_error, last_error),"
            " last_error_at = COALESCE(excluded.last_error_at, last_error_at)",
            (source, now, errors, error[:300] if error else None, now if error else None),
        )


def record_failure(source: str, error: str) -> bool:
    """Räknar en misslyckad omgång. True exakt när källan nått WARN_AFTER i rad (varna en gång)."""
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO pw_source_health (source, last_error, last_error_at, failures, total_errors)"
            " VALUES (?, ?, ?, 1, 1) ON CONFLICT (source) DO UPDATE SET last_error = excluded.last_error,"
            " last_error_at = excluded.last_error_at, failures = failures + 1, total_errors = total_errors + 1",
            (source, error[:300], _now()),
        )
        row = conn.execute("SELECT failures, warned FROM pw_source_health WHERE source = ?", (source,)).fetchone()
        if row["failures"] >= WARN_AFTER and not row["warned"]:
            conn.execute("UPDATE pw_source_health SET warned = 1 WHERE source = ?", (source,))
            return True
    return False


def health() -> dict[str, dict]:
    with db.connect() as conn:
        return {r["source"]: dict(r) for r in conn.execute("SELECT * FROM pw_source_health ORDER BY source")}
