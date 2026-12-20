"""En pollningsomgång: planera unika sökningar, hämta var och en en gång, bedöm mot varje bevakning.

Belastningen växer med antalet *olika* sökningar, inte med antalet användare: tio personer som bevakar
"rtx 4070" i Datordelar i hela Sverige ger en Blocket-sökning och en Tradera-sökning per omgång.
Känner inte till Discord; cogs/pricewatch.py skickar DM:en.
"""
from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from . import store
from .categories import CATEGORIES, DEFAULT_EXCLUDE
from .deals import Context, evaluate
from .fetchers import BrowserClient, FetchError, blocket, make_client, product_page, tradera
from .matching import matches, watch_matches
from .models import Deal, Listing, Watch

log = logging.getLogger(__name__)

LIST_MAX_ALERTS = 3  # DM per användare och Prisjakt-kategorisida och omgång


def normalize_query(q: str) -> str:
    """Skiftläge och mellanslag spelar ingen roll för vad källan hittar, så de normaliseras bort i nyckeln."""
    return " ".join(q.lower().split())


@dataclass(frozen=True)
class QueryKey:
    source: str    # "blocket" eller "tradera"
    query: str     # normalize_query
    scope: str     # Blocket-underkategori, eller Traderas categoryId som text ("0" = alla)
    location: str  # blocket_api.Location-namn, "" = hela Sverige (Tradera har ingen ort)


def plan_marketplaces(watches: list[Watch], *, tradera_enabled: bool) -> dict[QueryKey, list[Watch]]:
    """Unika sökningar och vilka bevakningar som använder dem."""
    plan: dict[QueryKey, list[Watch]] = {}
    for w in watches:
        cat = CATEGORIES.get(w.category)
        if cat is None or w.paused:
            continue
        for q in {normalize_query(q) for q in w.queries if normalize_query(q)}:
            keys = [QueryKey("blocket", q, sub, w.location or "") for sub in cat.blocket]
            if tradera_enabled:
                keys += [QueryKey("tradera", q, str(cid), "") for cid in (cat.tradera or (0,))]
            for k in keys:
                users = plan.setdefault(k, [])
                if w not in users:
                    users.append(w)
    return plan


def plan_products(watches: list[Watch]) -> dict[str, list[Watch]]:
    plan: dict[str, list[Watch]] = {}
    for w in watches:
        if w.paused:
            continue
        for url in w.product_urls:
            plan.setdefault(url, []).append(w)
    return plan


@dataclass
class Alert:
    """Ett DM: en annons till en användare, med alla användarens bevakningar som träffade den (första = huvudsak)."""

    user_id: int
    listing: Listing
    deals: list[Deal] = field(default_factory=list)


class Sources:
    """De riktiga källorna. Testerna byter ut den här mot en falsk med samma tre metoder."""

    def __init__(self, tradera_app_id: str | None = None, tradera_app_key: str | None = None):
        self.tradera_app_id = tradera_app_id
        self.tradera_app_key = tradera_app_key
        self.client: httpx.AsyncClient | None = None
        self.browser: BrowserClient | None = None  # produktsidor: ser ut som Chrome (Prisjakt spärrar httpx)

    @property
    def tradera_enabled(self) -> bool:
        return bool(self.tradera_app_id and self.tradera_app_key)

    def _client(self) -> httpx.AsyncClient:
        if self.client is None:
            self.client = make_client()
        return self.client

    async def blocket(self, query: str, sub_category: str, location: str | None) -> list[Listing]:
        return await blocket.search(query, sub_category=sub_category, location=location)

    async def tradera(self, query: str, category_id: int) -> list[Listing]:
        return await tradera.search(
            self._client(), query, app_id=self.tradera_app_id or "", app_key=self.tradera_app_key or "",
            category_id=category_id,
        )

    async def product(self, url: str) -> Listing | list[Listing] | None:
        if self.browser is None:
            self.browser = BrowserClient()
        return await product_page.fetch(self.browser, url)

    async def close(self) -> None:
        if self.client is not None:
            await self.client.aclose()
            self.client = None
        if self.browser is not None:
            await self.browser.aclose()
            self.browser = None


class Engine:
    def __init__(
        self, sources: Sources, *, jitter: tuple[float, float] = (2.0, 5.0),
        sleep: Callable[[float], Awaitable] = asyncio.sleep, auction_alert_hours: float = 6, new_low_days: int = 30,
    ):
        self.sources = sources
        self.jitter = jitter
        self.sleep = sleep
        self.auction_alert_hours = auction_alert_hours
        self.new_low_days = new_low_days
        self.warnings: list[tuple[str, str]] = []  # (källa, senaste fel) som just nått WARN_AFTER; cogen tömmer
        self.requests = 0  # antal anrop sedan start (för testerna och status)

    # --- hämtning ---------------------------------------------------------------------------

    async def _fetch_many(self, jobs: list[tuple[str, object, Callable[[], Awaitable]]]) -> dict[object, list[Listing]]:
        """Kör jobben i tur och ordning med paus emellan. Ett fel stoppar aldrig resten.

        jobs = [(källnamn för hälsan, nyckel, fabrik som ger en coroutine)]. Hälsan räknas per källa och omgång:
        en omgång där allt misslyckades räknas som ett fel i rad, annars är källan frisk.
        """
        results: dict[object, list[Listing]] = {}
        ok: dict[str, int] = {}
        errors: dict[str, list[str]] = {}
        for i, (source, key, factory) in enumerate(jobs):
            if i:
                await self.sleep(random.uniform(*self.jitter))
            self.requests += 1
            try:
                res = await factory()
            except Exception as e:  # noqa: BLE001 - en trasig källa får aldrig stoppa de andra
                log.warning("Prisbevakning: %s misslyckades (%s): %s", source, key, e)
                errors.setdefault(source, []).append(f"{type(e).__name__}: {e}"[:300])
                continue
            ok[source] = ok.get(source, 0) + 1
            results[key] = [] if res is None else res if isinstance(res, list) else [res]
        for source in set(ok) | set(errors):
            errs = errors.get(source, [])
            if ok.get(source):
                store.record_success(source, len(errs), errs[-1] if errs else None)
            elif store.record_failure(source, errs[-1]):
                self.warnings.append((source, errs[-1]))
        return results

    async def run_marketplaces(self) -> list[Alert]:
        watches = store.active_watches()
        plan = plan_marketplaces(watches, tradera_enabled=self.sources.tradera_enabled)
        jobs = []
        for k in plan:
            if k.source == "blocket":
                jobs.append(("blocket", k, lambda k=k: self.sources.blocket(k.query, k.scope, k.location or None)))
            else:
                jobs.append(("tradera", k, lambda k=k: self.sources.tradera(k.query, int(k.scope))))
        results = await self._fetch_many(jobs)
        per_watch: dict[int, dict[str, Listing]] = {}
        for k, ws in plan.items():
            for l in results.get(k, []):
                for w in ws:  # flera underkategorier slås ihop och dubbletter försvinner på annonsens nyckel
                    per_watch.setdefault(w.id, {})[l.key] = l
        return self.evaluate(watches, per_watch)

    async def run_products(self) -> list[Alert]:
        watches = store.active_watches()
        plan = plan_products(watches)
        jobs = [(product_page.source_name(url), url, lambda url=url: self.sources.product(url)) for url in plan]
        results = await self._fetch_many(jobs)
        per_watch: dict[int, dict[str, Listing]] = {}
        for url, ws in plan.items():
            for l in results.get(url, []):
                for w in ws:
                    per_watch.setdefault(w.id, {})[l.key] = l
        return self.evaluate(watches, per_watch)

    # --- bedömning -----------------------------------------------------------------------------

    def evaluate(self, watches: list[Watch], per_watch: dict[int, dict[str, Listing]],
                 now: datetime | None = None) -> list[Alert]:
        """Bedömer omgångens annonser mot varje bevakning. Ett Alert per (användare, annons).

        Förra priset läses för hela omgången *innan* något sparas. Annars skulle bevakning nummer två se det nya
        priset som det gamla och missa sänkningen (prototypen sparade inne i loopen per bevakning).
        """
        all_listings = {l.key: l for d in per_watch.values() for l in d.values()}
        if not all_listings:
            return []
        before = store.snapshot(list(all_listings), self.new_low_days)
        store.upsert_listings(list(all_listings.values()))
        alerts: dict[tuple[int, str], Alert] = {}
        for w in watches:
            candidates = per_watch.get(w.id) or {}
            if not candidates:
                continue
            cat = CATEGORIES.get(w.category)
            matched = [l for l in candidates.values() if self._matches(l, w, cat)]
            store.link_watch_listings(w.id, [l.key for l in matched])
            for l in matched:
                alerted_price, muted, _ = store.alert_state(w.user_id, l.key)
                if muted:
                    continue
                b = before[l.key]
                median, count = (None, 0)
                if l.condition == "used" and not l.auction:
                    median, count = store.used_median(w.id, exclude_key=l.key)
                ctx = Context(
                    prev_price=b.prev_price, alerted_price=alerted_price, window_min=b.window_min,
                    history_points=b.history_points, used_median=median, used_count=count,
                )
                deal = evaluate(l, w, ctx, now=now or datetime.now(timezone.utc),
                                auction_alert_hours=self.auction_alert_hours)
                if deal:
                    alerts.setdefault((w.user_id, l.key), Alert(w.user_id, l)).deals.append(deal)
        return self._cap_lists(alerts)

    @staticmethod
    def _matches(l: Listing, w: Watch, cat) -> bool:
        """Annonser matchas mot titeln. En produktsida är redan rätt produkt. Produkter från en kategorisida
        filtreras bara på "måste finnas"/"uteslut" och de allmänna orden: listans filter gör resten, och sökorden
        behöver inte stå i produktnamnet."""
        if l.condition != "new":
            return watch_matches(l.title, w, cat)
        if l.extra.get("list_url"):
            return matches(l.title, w.include, list(w.exclude) + list(DEFAULT_EXCLUDE))
        return True

    @staticmethod
    def _cap_lists(alerts: dict[tuple[int, str], Alert]) -> list[Alert]:
        """Högst LIST_MAX_ALERTS DM per (användare, kategorisida) och omgång, de billigaste.

        Resten räknas som aviserade till dagens pris, så att en ny lista med högt målpris inte ger 44 DM. De kommer
        tillbaka om priset sjunker.
        """
        groups: dict[tuple[int, str], list[Alert]] = {}
        for a in alerts.values():
            list_url = a.listing.extra.get("list_url")
            if list_url:
                groups.setdefault((a.user_id, list_url), []).append(a)
        for group in groups.values():
            group.sort(key=lambda a: a.listing.price or 0)
            for a in group[LIST_MAX_ALERTS:]:
                mark_sent(a)
                del alerts[(a.user_id, a.listing.key)]
        return list(alerts.values())


def mark_sent(alert: Alert) -> None:
    """Kom ihåg priset, så att samma annons bara skickas igen om priset sjunker."""
    store.mark_alerted(alert.user_id, alert.listing.key, alert.deals[0].watch.id, alert.listing.price)


async def validate_url(sources: Sources, url: str) -> tuple[Listing | list[Listing] | None, str | None]:
    """Hämtar en produktsida en gång när den läggs till. (annons eller kategorisidans lista, None) eller
    (None, felmeddelande på svenska)."""
    try:
        listing = await sources.product(url)
    except FetchError as e:
        return None, f"kunde inte hämtas ({e})"
    except Exception as e:  # noqa: BLE001
        return None, f"kunde inte hämtas ({type(e).__name__})"
    if listing is None:
        return None, "inget pris hittades på sidan"
    return listing, None
