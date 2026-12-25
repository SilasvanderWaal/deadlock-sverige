"""Tester för prisbevakningen (/bevaka). Körs av tests/test_all.py, som sätter upp en tillfällig databas först.

Inga nätverksanrop: källorna byts mot FakeSources, och produktsidorna läses ur tests/fixtures/pricewatch
(förenklade kopior av riktiga sidor). Prototypens tester (pricewatch.zip) är portade hit, med nya för delade
sökningar, DM per användare, modalens fält och kategorierna.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx

import db
from config import settings
from pricewatch import store
from pricewatch.categories import CATEGORIES, shop_for
from pricewatch.engine import Engine, mark_sent, normalize_query, plan_marketplaces
from pricewatch.fetchers import FetchError, fetch_page, parse_price
from pricewatch.fetchers.blocket import parse_docs
from pricewatch.fetchers.product_page import parse_product_page
from pricewatch.fetchers.tradera import parse_items
from pricewatch.matching import matches, normalize, watch_matches
from pricewatch.models import Listing, Watch
from pricewatch.parsing import (
    ParseError, format_targets, format_terms, parse_queries, parse_targets, parse_terms, parse_urls,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "pricewatch"
NOW = datetime.now(timezone.utc)
ANNA, BERTIL, CECILIA, DAVID = 2001, 2002, 2003, 2004


# --- hjälpmedel ----------------------------------------------------------------------------

def pw_reset():
    if os.path.exists(settings.db_path):
        os.remove(settings.db_path)
    db.init()


def add_watch(user, category, name, queries, terms="", targets="", urls="", location=None) -> Watch:
    include, exclude = parse_terms(terms)
    used, new = parse_targets(targets)
    ok, _ = parse_urls(urls)
    w = Watch(id=0, user_id=user, guild_id=1, category=category, name=name, queries=parse_queries(queries),
              include=include, exclude=exclude, max_price_used=used, max_price_new=new, product_urls=ok,
              location=location)
    w.id = store.create_watch(w)
    return w


def ad(id, price, title="RTX 3080 10GB", source="blocket", auction=False, ends_at=None, location="Karlstad"):
    return Listing(source, str(id), title, price, f"https://x/{source}/{id}", "used", location=location,
                   auction=auction, ends_at=ends_at)


class FakeSources:
    """Samma tre metoder som engine.Sources. Svaren är {(fråga, underkategori/kategori-id): [annonser]}."""

    def __init__(self, blocket=None, tradera=None, products=None, tradera_enabled=False, fail=()):
        self.b = blocket or {}
        self.t = tradera or {}
        self.p = products or {}
        self.tradera_enabled = tradera_enabled
        self.fail = set(fail)
        self.calls: list[tuple] = []

    async def blocket(self, query, sub_category, location):
        self.calls.append(("blocket", query, sub_category, location))
        if "blocket" in self.fail:
            raise RuntimeError("Blocket bytte endpoint igen")
        return list(self.b.get((query, sub_category), []))

    async def tradera(self, query, category_id):
        self.calls.append(("tradera", query, category_id))
        if "tradera" in self.fail:
            raise RuntimeError("Tradera 503")
        return list(self.t.get((query, category_id), []))

    async def product(self, url):
        self.calls.append(("product", url))
        r = self.p.get(url)
        return r() if callable(r) else r


async def _no_sleep(_):
    return None


def engine(sources) -> Engine:
    return Engine(sources, sleep=_no_sleep)


def by_user(alerts):
    out = {}
    for a in alerts:
        out.setdefault(a.user_id, []).append(a)
    return out


def send_all(alerts):
    for a in alerts:
        mark_sent(a)


# --- matchning (prototypen) -------------------------------------------------------------------

def test_pw_normalize():
    assert normalize("RTX3080Ti") == "rtx 3080 ti"
    assert normalize("rtx-3080 TI!") == "rtx 3080 ti"
    assert normalize_query("  RTX   4070 Super ") == "rtx 4070 super"


def test_pw_matching_rules():
    assert matches("ASUS TUF RTX 3080 OC", ["3080"], ["ti"])
    assert not matches("RTX3080Ti Founders", ["3080"], ["ti"])
    assert matches("Optimal RTX 3080", ["3080"], ["ti"])  # "ti" inuti ett ord räknas inte
    assert matches("Kingston DDR5 2x16 6000", ["ddr5", "32 gb|2x16"], [])
    assert not matches("RTX 3080 defekt", ["3080"], ["defekt"])
    assert matches("re:3080 grafikkort 3080", ["re:3080"], []) is True  # "re:" är bara text nu, inget regex
    assert not matches("RTX 3080", ["re:.*"], [])


def test_pw_query_words_required_without_include():
    w = Watch(0, 1, 1, "datordelar", "4070", ["rtx 4070", "4070 super"])
    cat = CATEGORIES["datordelar"]
    assert watch_matches("MSI RTX 4070 Ventus", w, cat)
    assert watch_matches("Gigabyte 4070 Super Eagle", w, cat)  # andra sökningens ord räcker
    assert not watch_matches("Grafikkort 4070", w, cat)  # "rtx" saknas, och "super" saknas
    assert not watch_matches("RTX 4060 till salu", w, cat)


def test_pw_parse_price():
    assert parse_price("8 990,00 kr") == 8990
    assert parse_price("8\u00a0990:-") == 8990
    assert parse_price("1.299,50") == 1300
    assert parse_price("4990.00") == 4990
    assert parse_price("8.990") == 8990
    assert parse_price(3499) == 3499
    assert parse_price("ring för pris") is None


# --- modalens fält ----------------------------------------------------------------------------

def test_pw_modal_parsers():
    assert parse_terms("4070, super, -ti, -dator") == (["4070", "super"], ["ti", "dator"])
    assert parse_terms("32gb | 2x16,  -Ti ,,") == (["32gb|2x16"], ["Ti"])
    assert parse_terms("") == ([], [])
    assert parse_terms("-, |, --x") == ([], ["x"])
    assert parse_queries("rtx 4070 super, RTX 4070 SUPER, 4070s") == ["rtx 4070 super", "4070s"]
    for bad in ("", " , "):
        try:
            parse_queries(bad)
            raise AssertionError("tomma sökord ska nekas")
        except ParseError:
            pass

    assert parse_targets("begagnat 4500, nytt 5990") == (4500, 5990)
    assert parse_targets("4500") == (4500, 4500)
    assert parse_targets("4 500 kr") == (4500, 4500)
    assert parse_targets("nytt: 5.990:-") == (None, 5990)
    assert parse_targets("beg 4,5k") == (4500, None)
    assert parse_targets("used 3000; new 4000") == (3000, 4000)
    assert parse_targets("") == (None, None)
    for bad in ("hej", "4500, 5000", "begagnat", "0"):
        try:
            parse_targets(bad)
            raise AssertionError(f"{bad!r} ska nekas")
        except ParseError:
            pass

    ok, rejected = parse_urls(
        "https://www.prisjakt.nu/produkt.php?p=1\n<https://www.komplett.se/product/2#specs>\n"
        "http://www.inet.se/produkt/3\nhttps://evil.example/inet.se\nhttps://inet.se.evil.example/x\n"
        "https://192.168.1.1/admin")
    assert ok == ["https://www.prisjakt.nu/produkt.php?p=1", "https://www.komplett.se/product/2"]
    assert len(rejected) == 4  # http, fel värd, lurad värd, intern adress

    assert format_terms(["4070", "a|b"], ["ti"]) == "4070, a|b, -ti"
    assert parse_terms(format_terms(["4070", "a|b"], ["ti"])) == (["4070", "a|b"], ["ti"])
    assert format_targets(4500, 4500) == "4500"
    assert parse_targets(format_targets(4500, 5990)) == (4500, 5990)
    assert parse_targets(format_targets(None, 5990)) == (None, 5990)


def test_pw_shop_allowlist():
    assert shop_for("https://www.webhallen.com/se/product/1")[0] == "webhallen.com"
    assert shop_for("https://prisjakt.nu/produkt.php?p=1")
    assert not shop_for("https://www.prisjakt.nu:8080/x")
    assert not shop_for("https://user:pw@www.inet.se/x")
    assert not shop_for("ftp://www.inet.se/x")
    assert not shop_for("https://notinet.se/x")


# --- fyndregler via motorn (prototypen) ------------------------------------------------------------

async def test_pw_used_under_target_alerts_once_then_on_drop():
    pw_reset()
    add_watch(ANNA, "datordelar", "3080", "rtx 3080", terms="3080, -ti", targets="begagnat 4000")
    src = FakeSources({("rtx 3080", "DATORER"): [ad(1, 3800)]})
    e = engine(src)
    alerts = await e.run_marketplaces()
    assert len(alerts) == 1 and "under ditt mål" in alerts[0].deals[0].reason
    send_all(alerts)
    assert await e.run_marketplaces() == []  # samma pris, ingen upprepning
    src.b[("rtx 3080", "DATORER")] = [ad(1, 3500)]  # säljaren sänkte
    alerts = await e.run_marketplaces()
    assert len(alerts) == 1 and "sänkt från 3 800 kr" in alerts[0].deals[0].reason


async def test_pw_excluded_titles_ignored():
    pw_reset()
    add_watch(ANNA, "datordelar", "3080", "rtx 3080", terms="3080, -ti", targets="4000")
    src = FakeSources({("rtx 3080", "DATORER"): [
        ad(1, 2000, "RTX 3080 Ti"), ad(2, 2000, "Söker RTX 3080, köpes"), ad(3, 2000, "RTX 3080 trasig"),
        ad(4, 2000, "Speldator med RTX 3080"),  # kategorins exclude: hela datorer hör inte till Datordelar
    ]})
    assert await engine(src).run_marketplaces() == []


async def test_pw_below_median():
    pw_reset()
    add_watch(ANNA, "datordelar", "g", "rtx 3080", terms="3080")
    ads = [ad(i, p) for i, p in enumerate([5000, 5200, 5400, 5100, 4900, 5300])]
    src = FakeSources({("rtx 3080", "DATORER"): ads})
    e = engine(src)
    assert await e.run_marketplaces() == []
    src.b[("rtx 3080", "DATORER")] = ads + [ad(99, 3900)]
    alerts = await e.run_marketplaces()
    assert len(alerts) == 1 and "under medianen" in alerts[0].deals[0].reason
    assert alerts[0].listing.source_id == "99"


async def test_pw_median_needs_five_samples():
    pw_reset()
    add_watch(ANNA, "datordelar", "g", "rtx 3080", terms="3080")
    src = FakeSources({("rtx 3080", "DATORER"): [ad(i, 5000) for i in range(4)] + [ad(99, 2000)]})
    assert await engine(src).run_marketplaces() == []  # fyra andra annonser räcker inte


async def test_pw_auction_only_when_ending_soon():
    pw_reset()
    add_watch(ANNA, "datordelar", "3080", "rtx 3080", terms="3080", targets="4000")
    later, soon = NOW + timedelta(days=3), NOW + timedelta(hours=2)
    src = FakeSources(tradera={("rtx 3080", 12): [ad(1, 1500, source="tradera", auction=True, ends_at=later)]},
                      tradera_enabled=True)
    e = engine(src)
    assert await e.run_marketplaces() == []
    src.t[("rtx 3080", 12)] = [ad(1, 1600, source="tradera", auction=True, ends_at=soon)]
    alerts = await e.run_marketplaces()
    assert len(alerts) == 1 and "Auktion" in alerts[0].deals[0].reason
    send_all(alerts)
    src.t[("rtx 3080", 12)] = [ad(1, 1700, source="tradera", auction=True, ends_at=soon)]
    assert await e.run_marketplaces() == []  # bara en gång per auktion


async def test_pw_new_low_without_target():
    pw_reset()
    url = "https://www.prisjakt.nu/produkt.php?p=1"
    add_watch(ANNA, "datordelar", "n", "rtx 4070", urls=url)
    price = {"p": 6200}
    src = FakeSources(products={url: lambda: Listing("prisjakt", url, "RTX 4070", price["p"], url, "new")})
    e = engine(src)
    for p in (6200, 6100):
        price["p"] = p
        assert await e.run_products() == []
    price["p"] = 5900
    alerts = await e.run_products()
    assert len(alerts) == 1 and "lägsta priset på länge" in alerts[0].deals[0].reason


async def test_pw_used_target_caps_median_rule():
    pw_reset()
    add_watch(ANNA, "datordelar", "m", "rtx 3080", terms="3080", targets="begagnat 3000")
    src = FakeSources(blocket={("rtx 3080", "DATORER"): [ad(i, 6000) for i in range(6)]})
    e = engine(src)
    assert await e.run_marketplaces() == []
    src.b[("rtx 3080", "DATORER")] = [ad(99, 4000)]  # 33 % under medianen men över målet
    assert await e.run_marketplaces() == []


async def test_pw_auctions_excluded_from_median():
    pw_reset()
    w = add_watch(ANNA, "datordelar", "g", "rtx 3080", terms="3080")
    later = NOW + timedelta(days=3)
    src = FakeSources(tradera={("rtx 3080", 12): [
        ad(i, 100 + i, source="tradera", auction=True, ends_at=later) for i in range(10)]}, tradera_enabled=True)
    await engine(src).run_marketplaces()
    assert store.used_median(w.id) == (None, 0)


async def test_pw_new_price_target_and_new_low():
    pw_reset()
    url = "https://www.prisjakt.nu/produkt.php?p=1"
    add_watch(ANNA, "datordelar", "n", "rtx 4070", targets="nytt 5000", urls=url)
    price = {"p": 6200}
    src = FakeSources(products={url: lambda: Listing("prisjakt", url, "RTX 4070", price["p"], url, "new")})
    e = engine(src)
    assert await e.run_products() == []
    price["p"] = 6100
    assert await e.run_products() == []
    price["p"] = 5900  # lägsta på länge men över målet: målet är ett tak
    assert await e.run_products() == []
    price["p"] = 4990
    alerts = await e.run_products()
    assert len(alerts) == 1 and "under ditt mål" in alerts[0].deals[0].reason


async def test_pw_out_of_stock_never_alerts():
    pw_reset()
    url = "https://www.inet.se/produkt/1"
    add_watch(ANNA, "datordelar", "n", "rtx 4070", targets="nytt 9000", urls=url)
    src = FakeSources(products={url: Listing("inet", url, "RTX 4070", None, url, "new", extra={"in_stock": False})})
    assert await engine(src).run_products() == []


# --- delade sökningar och DM per användare -------------------------------------------------------------

async def test_pw_shared_query_dedupe():
    """Belastningen växer med antalet olika sökningar, inte med antalet användare."""
    pw_reset()
    add_watch(ANNA, "datordelar", "a", "RTX 4070", targets="5000")
    add_watch(BERTIL, "datordelar", "b", "rtx  4070", targets="5000")  # skiftläge och mellanslag spelar ingen roll
    add_watch(CECILIA, "datordelar", "c", "rtx 4070, rtx 4070", targets="5000")
    src = FakeSources({("rtx 4070", "DATORER"): [ad(1, 4500, "MSI RTX 4070 Ventus")]},
                      {("rtx 4070", 12): [ad(7, 4400, "RTX 4070 Founders", source="tradera")]}, tradera_enabled=True)
    alerts = await engine(src).run_marketplaces()
    assert sorted(src.calls) == [("blocket", "rtx 4070", "DATORER", None), ("tradera", "rtx 4070", 12)]
    assert {a.user_id for a in alerts} == {ANNA, BERTIL, CECILIA}
    assert len(alerts) == 6  # två annonser till var och en

    # Ett län ger en egen Blocket-sökning men ingen ny Tradera-sökning (Tradera har ingen ort).
    add_watch(DAVID, "datordelar", "d", "rtx 4070", targets="5000", location="STOCKHOLM")
    # Kringutrustning delar DATORER med Datordelar och lägger till TV-spel.
    add_watch(DAVID, "kringutrustning", "e", "rtx 4070", targets="5000")
    plan = plan_marketplaces(store.active_watches(), tradera_enabled=True)
    keys = sorted((k.source, k.scope, k.location) for k in plan)
    assert keys == [
        ("blocket", "DATORER", ""), ("blocket", "DATORER", "STOCKHOLM"), ("blocket", "TV_SPEL_OCH_SPELKONSOLER", ""),
        ("tradera", "12", ""), ("tradera", "30", ""),
    ], keys
    shared = [k for k in plan if k.source == "blocket" and k.scope == "DATORER" and not k.location][0]
    assert len(plan[shared]) == 4


async def test_pw_product_url_dedupe():
    pw_reset()
    url = "https://www.komplett.se/product/1"
    add_watch(ANNA, "datordelar", "a", "x", targets="nytt 5000", urls=url)
    add_watch(BERTIL, "datordelar", "b", "y", targets="nytt 5000", urls=url)
    src = FakeSources(products={url: Listing("komplett", url, "RTX 4070", 4900, url, "new")})
    alerts = await engine(src).run_products()
    assert src.calls == [("product", url)]
    assert {a.user_id for a in alerts} == {ANNA, BERTIL}


async def test_pw_multi_subcategory_merge_and_dedupe():
    """Kringutrustning söker i två underkategorier; samma annons i båda ger ett DM."""
    pw_reset()
    add_watch(ANNA, "kringutrustning", "mus", "superlight 2", terms="superlight", targets="900")
    mouse = ad(5, 800, "Logitech G Pro X Superlight 2")
    other = ad(6, 700, "Logitech Superlight vit")
    src = FakeSources({("superlight 2", "DATORER"): [mouse], ("superlight 2", "TV_SPEL_OCH_SPELKONSOLER"): [mouse, other]})
    alerts = await engine(src).run_marketplaces()
    assert {c[2] for c in src.calls} == {"DATORER", "TV_SPEL_OCH_SPELKONSOLER"}
    assert sorted(a.listing.source_id for a in alerts) == ["5", "6"]
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM listing_prices").fetchone()[0] == 2


async def test_pw_per_user_alert_tracking_and_mute():
    pw_reset()
    add_watch(ANNA, "datordelar", "a", "rtx 3080", terms="3080", targets="4000")
    add_watch(BERTIL, "datordelar", "b", "rtx 3080", terms="3080", targets="4000")
    src = FakeSources({("rtx 3080", "DATORER"): [ad(1, 3800)]})
    e = engine(src)
    alerts = await e.run_marketplaces()
    assert {a.user_id for a in alerts} == {ANNA, BERTIL}
    mark_sent(by_user(alerts)[ANNA][0])  # bara Annas DM gick iväg
    alerts = await e.run_marketplaces()
    assert [a.user_id for a in alerts] == [BERTIL]  # Bertil har inte fått sitt än
    send_all(alerts)
    store.mute(ANNA, "blocket:1")
    src.b[("rtx 3080", "DATORER")] = [ad(1, 3500)]
    alerts = await e.run_marketplaces()
    assert [a.user_id for a in alerts] == [BERTIL]  # Anna har tystat annonsen
    assert "sänkt från 3 800 kr" in alerts[0].deals[0].reason


async def test_pw_price_drop_seen_by_every_watch():
    """Förra priset läses före sparandet, så bevakning två ser också sänkningen (fel i prototypens upplägg)."""
    pw_reset()
    for user in (ANNA, BERTIL, CECILIA):
        add_watch(user, "datordelar", "w", "rtx 3080", terms="3080", targets="4000")
    src = FakeSources({("rtx 3080", "DATORER"): [ad(1, 3900)]})
    e = engine(src)
    send_all(await e.run_marketplaces())
    src.b[("rtx 3080", "DATORER")] = [ad(1, 3600)]
    alerts = await e.run_marketplaces()
    assert len(alerts) == 3
    assert all("sänkt från 3 900 kr" in a.deals[0].reason for a in alerts)


async def test_pw_one_dm_per_user_and_listing():
    pw_reset()
    w1 = add_watch(ANNA, "datordelar", "3080", "rtx 3080", terms="3080", targets="4000")
    w2 = add_watch(ANNA, "datordelar", "Allt Nvidia", "rtx", terms="rtx", targets="4000")
    src = FakeSources({("rtx 3080", "DATORER"): [ad(1, 3800)], ("rtx", "DATORER"): [ad(1, 3800)]})
    alerts = await engine(src).run_marketplaces()
    assert len(alerts) == 1
    assert [d.watch.id for d in alerts[0].deals] == [w1.id, w2.id]


async def test_pw_paused_watch_not_polled():
    pw_reset()
    w = add_watch(ANNA, "datordelar", "3080", "rtx 3080", targets="4000")
    store.set_paused(w.id, True)
    src = FakeSources({("rtx 3080", "DATORER"): [ad(1, 3800)]})
    assert await engine(src).run_marketplaces() == []
    assert src.calls == []


async def test_pw_every_category():
    """En bevakning per kategori: grafikkort, gaming-laptop, mus, PS5 och gamingstol."""
    pw_reset()
    gpu = add_watch(ANNA, "datordelar", "GPU", "rtx 4070", terms="4070, -ti", targets="5000")
    laptop = add_watch(ANNA, "datorer", "Laptop", "legion 5", terms="legion, rtx", targets="15000")
    mouse = add_watch(BERTIL, "kringutrustning", "Mus", "superlight", targets="900")
    ps5 = add_watch(BERTIL, "konsoler", "PS5", "ps5", terms="ps5, -spel, -handkontroll", targets="3500")
    chair = add_watch(CECILIA, "gamingmobler", "Stol", "gamingstol", targets="1500")
    blocket = {
        ("rtx 4070", "DATORER"): [ad(1, 4800, "RTX 4070 Dual"), ad(2, 4000, "Speldator RTX 4070"),
                                  ad(3, 4500, "RTX 4070 Ti")],
        ("legion 5", "DATORER"): [ad(10, 14000, "Lenovo Legion 5 RTX 4060 gaming laptop")],
        ("superlight", "DATORER"): [ad(20, 850, "Logitech G Pro Superlight")],
        ("superlight", "TV_SPEL_OCH_SPELKONSOLER"): [ad(21, 600, "Superlight trasig sladd")],
        ("ps5", "TV_SPEL_OCH_SPELKONSOLER"): [ad(30, 3200, "PS5 Slim digital"), ad(31, 300, "PS5 spel FIFA"),
                                              ad(32, 3000, "Köpes PS5")],
        ("gamingstol", "BORD_OCH_STOLAR"): [ad(40, 1200, "Gamingstol Noblechairs"), ad(41, 900, "Matstol gamingstol barn")],
        ("gamingstol", "KONTORSUTRUSTNING_OCH_INREDNING"): [ad(40, 1200, "Gamingstol Noblechairs")],
    }
    src = FakeSources(blocket)
    alerts = await engine(src).run_marketplaces()
    got = {(d.watch.id, a.listing.source_id) for a in alerts for d in a.deals}
    assert got == {(gpu.id, "1"), (laptop.id, "10"), (mouse.id, "20"), (ps5.id, "30"), (chair.id, "40")}, got
    # "laptop" utesluts i Datordelar men inte i Datorer
    assert "laptop" in CATEGORIES["datordelar"].exclude and "laptop" not in CATEGORIES["datorer"].exclude


# --- fel och hälsa ---------------------------------------------------------------------------------

async def test_pw_source_failure_isolated_and_warned_once():
    pw_reset()
    add_watch(ANNA, "datordelar", "3080", "rtx 3080", terms="3080", targets="4000")
    src = FakeSources(tradera={("rtx 3080", 12): [ad(1, 3800, source="tradera")]}, tradera_enabled=True,
                      fail={"blocket"})
    e = engine(src)
    alerts = await e.run_marketplaces()
    assert [a.listing.source for a in alerts] == ["tradera"]  # Blocket föll, Tradera gick ändå
    for _ in range(6):
        await e.run_marketplaces()
    assert [s for s, _ in e.warnings] == ["blocket"]  # en varning, inte en per omgång
    h = store.health()
    assert h["blocket"]["failures"] == 7 and h["blocket"]["total_errors"] == 7 and h["tradera"]["failures"] == 0
    src.fail.clear()
    await e.run_marketplaces()
    assert store.health()["blocket"]["failures"] == 0 and store.health()["blocket"]["last_success"]


# --- tolkning av källorna --------------------------------------------------------------------------

def _fixture(name):
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def test_pw_product_page_real_shops():
    cases = {
        "prisjakt": ("https://www.prisjakt.nu/produkt.php?p=5826885", 22995),
        "komplett": ("https://www.komplett.se/product/1319043/grafikkort", 13572),
        "proshop": ("https://www.proshop.se/Baerbar-dator/Lenovo-Legion-5/3479916", 29990),
        "netonnet": ("https://www.netonnet.se/art/gaming/gamingmus/1030744.16955/", 949),
        "elgiganten": ("https://www.elgiganten.se/product/datormus/643685", 949),  # inte 759 utan moms, inte 1399
    }
    for name, (url, price) in cases.items():
        l = parse_product_page(_fixture(name), url)
        assert l is not None and l.price == price and l.condition == "new", (name, l)
        assert l.source == name and l.title and l.extra["in_stock"]
    for name, url in (("inet", "https://www.inet.se/produkt/5413469"), ("webhallen", "https://www.webhallen.com/se/product/389798")):
        assert parse_product_page(_fixture(name), url) is None, name  # priset kommer med JavaScript


def test_pw_product_page_offers():
    html = """<html><head><script type="application/ld+json">
    {"@context":"https://schema.org","@graph":[{"@type":"BreadcrumbList"},
     {"@type":"Product","name":"ASUS RTX 4070 Super","offers":[
       {"@type":"Offer","price":"5990","availability":"https://schema.org/OutOfStock"},
       {"@type":"Offer","price":"6490","availability":"https://schema.org/InStock",
        "priceSpecification":[{"@type":"UnitPriceSpecification","price":"6290","priceType":"https://schema.org/SalePrice"},
                              {"@type":"UnitPriceSpecification","price":"6990","priceType":"https://schema.org/ListPrice"}]},
       {"@type":"AggregateOffer","lowPrice":"7000","offers":[{"@type":"Offer","price":"6390","availability":"InStock"}]}
     ]}]}
    </script></head></html>"""
    l = parse_product_page(html, "https://www.prisjakt.nu/produkt.php?p=1")
    assert l.price == 6290 and l.extra["any_price"] == 5990 and "4070" in l.title

    sold_out = html.replace("InStock", "OutOfStock")
    l = parse_product_page(sold_out, "https://www.prisjakt.nu/produkt.php?p=1")
    assert l.price is None and l.extra["any_price"] == 5990 and not l.extra["in_stock"]


def test_pw_product_page_meta_fallback():
    html = ('<html><head><meta property="og:title" content="Kingston 32GB">'
            '<meta property="product:price:amount" content="1 049,00"></head></html>')
    l = parse_product_page(html, "https://www.inet.se/produkt/1")
    assert l.price == 1049 and l.source == "inet" and l.title == "Kingston 32GB"


async def test_pw_fetch_page_redirects_stay_on_allowed_shops():
    def handler(request: httpx.Request):
        if request.url.path == "/ut":
            return httpx.Response(302, headers={"location": "http://192.168.1.1/admin"})
        if request.url.path == "/flyttad":
            return httpx.Response(301, headers={"location": "https://www.komplett.se/product/2"})
        return httpx.Response(200, text="<html>ok</html>")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert "ok" in await fetch_page(client, "https://www.komplett.se/flyttad", sleep=_no_sleep)
        try:
            await fetch_page(client, "https://www.komplett.se/ut", sleep=_no_sleep)
            raise AssertionError("omdirigering ut från butikerna ska nekas")
        except FetchError:
            pass
        try:
            await fetch_page(client, "https://example.com/", sleep=_no_sleep)
            raise AssertionError("okänd värd ska nekas")
        except FetchError:
            pass


async def test_pw_fetch_page_names_bot_wall():
    def handler(request: httpx.Request):
        return httpx.Response(403, headers={"server": "cloudflare", "cf-ray": "abc"}, text="nope")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        try:
            await fetch_page(client, "https://www.prisjakt.nu/produkt.php?p=1", sleep=_no_sleep)
            raise AssertionError("403 ska ge FetchError")
        except FetchError as e:
            assert str(e) == "HTTP 403, Cloudflare", e


async def test_pw_fetch_page_with_browser_client():
    class FakeBrowser:  # samma gränssnitt som BrowserClient (curl_cffi som Chrome)
        def __init__(self):
            self.urls = []

        async def get_page(self, url):
            self.urls.append(url)
            if "flyttad" in url:
                return 302, {"location": "/produkt.php?p=2"}, b"", None
            if "ut" in url:
                return 302, {"location": "https://example.com/"}, b"", None
            if "spärr" in url:
                return 403, {"Server": "cloudflare"}, b"", None
            return 200, {}, "<html>pris 999 kr</html>".encode(), "utf-8"

    b = FakeBrowser()
    assert "999" in await fetch_page(b, "https://www.prisjakt.nu/flyttad", sleep=_no_sleep)
    assert b.urls[-1] == "https://www.prisjakt.nu/produkt.php?p=2"
    for url, want in (("https://www.prisjakt.nu/ut", "inte en tillåten butik"), ("https://www.prisjakt.nu/spärr", "HTTP 403, Cloudflare")):
        try:
            await fetch_page(b, url, sleep=_no_sleep)
            raise AssertionError(url)
        except FetchError as e:
            assert want in str(e), e


def test_pw_tradera_parse():
    data = {"items": [
        {"id": 1, "shortDescription": "RTX 3080", "buyItNowPrice": 4200, "itemType": "PureBuyItNow",
         "endDate": "2026-12-30T19:30:00+01:00", "itemUrl": "https://www.tradera.com/item/1"},
        {"id": 2, "shortDescription": "RTX 3080 auktion", "buyItNowPrice": None, "nextBid": 1550, "maxBid": 1500,
         "itemType": "Auction", "endDate": "2026-12-21T19:30:00"},
        {"id": 3, "shortDescription": "Kontakta mig", "itemType": "ContactOnly"},
        {"Id": 4, "ShortDescription": "PS5", "NextBid": 2000, "ItemType": "Auction", "ItemUrl": "/item/4"},
    ], "errors": []}
    a, b, c = parse_items(data)
    assert (a.price, a.auction) == (4200, False)
    assert (b.price, b.auction) == (1550, True) and b.url == "https://www.tradera.com/item/2"
    assert b.ends_at.tzinfo is not None  # tid utan zon blir svensk tid, så jämförelsen med UTC kraschar inte
    assert b.ends_at.utcoffset() == timedelta(hours=1)
    assert (c.title, c.price, c.url) == ("PS5", 2000, "https://www.tradera.com/item/4")


def test_pw_blocket_parse():
    data = {"docs": [
        {"id": 111, "heading": "RTX 3080", "price": {"amount": 3900}, "location": {"name": "Karlstad"},
         "canonical_url": "https://www.blocket.se/recommerce/forsale/item/111"},
        {"id": 112, "heading": "Gratis kartong", "location": "Kil"},
        {"heading": "Utan id", "price": {"amount": 100}},
    ]}
    a, b = parse_docs(data)
    assert (a.price, a.location, a.key) == (3900, "Karlstad", "blocket:111")
    assert b.price is None and b.url.endswith("/112")


# --- Discord-delen ---------------------------------------------------------------------------------

def _settings(**values):
    """Sätter inställningar tillfälligt (Settings är frusen). Returnerar de gamla värdena."""
    old = {k: getattr(settings, k) for k in values}
    for k, v in values.items():
        object.__setattr__(settings, k, v)
    return old


async def test_pw_dm_embed_and_buttons():
    import discord
    from cogs import pricewatch as cog_module
    pw_reset()
    add_watch(ANNA, "datordelar", "3080", "rtx 3080", terms="3080", targets="4000")
    src = FakeSources({("rtx 3080", "DATORER"): [ad(1, 3800)]})
    alert = (await engine(src).run_marketplaces())[0]
    embed = cog_module.deal_embed(alert, line="Säljaren verkar ärlig. Det är ingen garanti.")
    fields = {f.name: f.value for f in embed.fields}
    assert fields["Pris"] == "3 800 kr" and fields["Källa"] == "Blocket" and fields["Ort"] == "Karlstad"
    assert "under ditt mål" in fields["Varför"] and embed.url == "https://x/blocket/1"
    assert 15 <= len(cog_module.DEADPAN) <= 20

    old = _settings(deals_channel_id=None)
    try:
        labels = [i.item.label for i in cog_module.deal_view(alert).children]
        assert labels == ["Inte intresserad", "Redigera", "Pausa bevakning"]  # ingen #fynd-kanal, ingen delningsknapp
        _settings(deals_channel_id=999)
        view = cog_module.deal_view(alert)
        assert [i.item.label for i in view.children] == ["Dela i #fynd", "Inte intresserad", "Redigera", "Pausa bevakning"]
        assert all(len(i.item.custom_id) <= 100 for i in view.children)
        assert isinstance(view.children[0], discord.ui.DynamicItem)
    finally:
        _settings(**old)


async def test_pw_closed_dms_fallback_once_per_user():
    import discord
    from cogs import pricewatch as cog_module
    pw_reset()
    add_watch(ANNA, "datordelar", "3080", "rtx 3080", terms="3080", targets="4000")
    src = FakeSources({("rtx 3080", "DATORER"): [ad(1, 3800), ad(2, 3700, "RTX 3080 Gaming")]})
    alerts = await engine(src).run_marketplaces()
    assert len(alerts) == 2

    channel = MagicMock()
    channel.send = AsyncMock()
    user = MagicMock()
    user.send = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "Cannot send messages to this user"))
    bot = MagicMock()
    bot.get_user = MagicMock(return_value=user)
    bot.get_channel = MagicMock(return_value=channel)
    cog = cog_module.PriceWatch.__new__(cog_module.PriceWatch)
    cog.bot = bot
    old = _settings(pricewatch_fallback_channel_id=555)
    try:
        await cog.deliver(alerts)
        await cog.deliver(alerts)
    finally:
        _settings(**old)
    assert channel.send.await_count == 1  # en påminnelse, inte en per fynd
    assert f"<@{ANNA}>" in channel.send.await_args.args[0]
    assert store.alert_state(ANNA, "blocket:1")[0] == 3800  # räknas som skickat, så att inget hopar sig

    user.send = AsyncMock()  # DM:en öppnade
    src.b[("rtx 3080", "DATORER")] = [ad(1, 3000)]
    await cog.deliver(await engine(src).run_marketplaces())
    assert user.send.await_count == 1 and not store.dm_blocked_notified(ANNA)


async def test_pw_help_lists_subcommands_but_not_admin():
    import discord
    from discord.ext import commands
    from cogs import help as help_cog
    from cogs import pricewatch as cog_module
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
    cog = cog_module.PriceWatch(bot)
    cog.cog_load = AsyncMock()  # inga bakgrundsjobb i testet
    await bot.add_cog(cog)
    helper = help_cog.Help(bot)
    helper._ids = {}
    interaction = MagicMock()
    interaction.response.send_message = AsyncMock()
    await helper._send(interaction)
    embed = interaction.response.send_message.await_args.kwargs["embed"]
    section = next(f.value for f in embed.fields if f.name == "Prisbevakning")
    for sub in ("lägg-till", "redigera", "lista", "ta-bort", "pausa", "återuppta"):
        assert f"`/bevaka {sub}`" in section, sub
    assert "bevaka-admin" not in "".join(f.value for f in embed.fields)
    admin = bot.tree.get_command("bevaka-admin")
    assert admin.default_permissions.manage_guild


# --- Prisjakts kategorisidor ----------------------------------------------------------------------

CATEGORY_URL = "https://www.prisjakt.nu/c/ram-minne?1170=39865&1171=37753&r_1172=0-30&r_95336=32-512"


def test_pw_prisjakt_category_parse():
    from pricewatch.fetchers.product_page import category_fetch_url, is_category_url, parse_category_page
    assert is_category_url(CATEGORY_URL)
    assert not is_category_url("https://www.prisjakt.nu/produkt.php?p=1")
    assert not is_category_url("https://www.komplett.se/c/ram")
    fetch_url = category_fetch_url(CATEGORY_URL + "&sort=popularity&offset=44")
    assert fetch_url.endswith("&sort=price") and "offset" not in fetch_url and "popularity" not in fetch_url
    assert "1170=39865" in fetch_url and "r_1172=0-30" in fetch_url
    items = parse_category_page(_fixture("prisjakt_kategori"), CATEGORY_URL)
    assert [l.price for l in items] == [6299, 6499, 6499, 6671, 6850]
    first = items[0]
    assert first.url == "https://www.prisjakt.nu/produkt.php?p=11531365" and first.condition == "new"
    assert first.title.startswith("Corsair Vengeance RGB") and first.extra["list_url"] == CATEGORY_URL
    assert first.key == "prisjakt:https://www.prisjakt.nu/produkt.php?p=11531365"  # samma nyckel som produktsidan
    assert len({l.key for l in items}) == 5


async def test_pw_prisjakt_category_alerts():
    from pricewatch.fetchers.product_page import parse_category_page
    pw_reset()
    add_watch(ANNA, "datordelar", "DDR5 32GB", "ddr5", terms="-xtreme", targets="nytt 6600", urls=CATEGORY_URL)
    add_watch(BERTIL, "datordelar", "Allt RAM", "ram", targets="nytt 9000", urls=CATEGORY_URL)
    items = {"html": _fixture("prisjakt_kategori")}
    src = FakeSources(products={CATEGORY_URL: lambda: parse_category_page(items["html"], CATEGORY_URL)})
    e = engine(src)
    alerts = by_user(await e.run_products())
    assert src.calls == [("product", CATEGORY_URL)]  # en hämtning för båda
    # Anna: under 6600 och inte Xtreme, sökordet "ddr5" behöver inte stå i namnet för att räknas
    assert sorted(a.listing.price for a in alerts[ANNA]) == [6299, 6499]
    # Bertil: alla fem är under 9000, men högst tre DM per lista och omgång (de billigaste)
    assert sorted(a.listing.price for a in alerts[BERTIL]) == [6299, 6499, 6499]
    send_all([a for user_alerts in alerts.values() for a in user_alerts])
    assert await e.run_products() == []  # resten räknades som sedda, ingen ström av DM
    items["html"] = items["html"].replace("6&nbsp;850&nbsp;kr", "5&nbsp;990&nbsp;kr")  # GoodRAM sjönk
    alerts = by_user(await e.run_products())
    assert [a.listing.price for a in alerts[ANNA]] == [5990] and [a.listing.price for a in alerts[BERTIL]] == [5990]
    assert "sänkt från 6 850 kr" in alerts[BERTIL][0].deals[0].reason


async def test_pw_dm_edit_button_opens_prefilled_modal():
    from cogs import pricewatch as cog_module
    pw_reset()
    w = add_watch(ANNA, "kringutrustning", "Mus", "superlight 2", terms="superlight, -trasig", targets="900",
                  location="STOCKHOLM")
    cog = cog_module.PriceWatch.__new__(cog_module.PriceWatch)
    interaction = MagicMock()
    interaction.user.id = ANNA
    interaction.client.get_cog = MagicMock(return_value=cog)
    interaction.response.send_modal = AsyncMock()
    interaction.response.send_message = AsyncMock()
    await cog_module.EditButton(w.id).callback(interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    assert modal.existing.id == w.id and modal.category == "kringutrustning" and modal.location == "STOCKHOLM"
    assert modal.queries.default == "superlight 2" and modal.terms.default == "superlight, -trasig"
    assert modal.targets.default == "900"

    interaction.user.id = BERTIL  # någon annans bevakning
    interaction.response.send_modal.reset_mock()
    await cog_module.EditButton(w.id).callback(interaction)
    assert not interaction.response.send_modal.await_count and interaction.response.send_message.await_count == 1
