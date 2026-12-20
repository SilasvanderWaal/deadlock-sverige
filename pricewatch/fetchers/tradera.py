"""Tradera via det officiella REST-API:et (v4): GET https://api.tradera.com/v4/search.

Kräver ett gratis utvecklarkonto (https://api.tradera.com/register): bara app-nycklar (X-App-Id, X-App-Key),
ingen inloggning. 10 000 anrop per dygn och metod. Traderas villkor förbjuder sniping och automatiska bud:
boten läser bara.

Fältnamnen kommer från prototypen och är inte provkörda härifrån (api.tradera.com var blockerat från
utvecklingsmiljön 2026-12-20). Tolkningen godtar därför både camelCase och PascalCase.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from ..models import Listing
from . import FetchError, get_with_retry, parse_price

API = "https://api.tradera.com/v4/search"
STOCKHOLM = ZoneInfo("Europe/Stockholm")


def _get(it: dict, *names: str):
    for n in names:
        for key in (n, n[:1].upper() + n[1:]):
            if it.get(key) not in (None, ""):
                return it[key]
    return None


def parse_dt(s: str | None) -> datetime | None:
    """ISO-tid. Utan tidszon antas svensk tid, så att jämförelsen med UTC inte kraschar."""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=STOCKHOLM)


def parse_items(data: dict) -> list[Listing]:
    out: list[Listing] = []
    for it in _get(data or {}, "items") or []:
        item_type = _get(it, "itemType") or ""
        if item_type == "ContactOnly" or _get(it, "isEnded"):
            continue
        bin_price = parse_price(_get(it, "buyItNowPrice"))
        if bin_price:  # PureBuyItNow, ShopItem eller AuctionWithBuyItNow: köp nu är det riktiga priset
            price, auction = bin_price, False
        else:
            bid = parse_price(_get(it, "nextBid", "maxBid"))
            if not bid:
                continue
            price, auction = bid, True
        item_id = _get(it, "id")
        if not item_id:
            continue
        url = _get(it, "itemUrl") or f"https://www.tradera.com/item/{item_id}"
        if url.startswith("/"):
            url = "https://www.tradera.com" + url
        out.append(Listing(
            source="tradera", source_id=str(item_id), title=_get(it, "shortDescription", "title") or "", price=price,
            url=url, condition="used",  # Tradera blandar in butiksvaror; allt räknas som marknadsplats
            auction=auction, ends_at=parse_dt(_get(it, "endDate")),
            extra={"item_type": item_type, "bids": _get(it, "bidCount") or 0},
        ))
    return out


async def search(client: httpx.AsyncClient, query: str, *, app_id: str, app_key: str, category_id: int = 0) -> list[Listing]:
    params: dict = {"query": query, "pageNumber": 1}
    if category_id:
        params["categoryId"] = category_id
    r = await get_with_retry(
        client, API, params=params, headers={"X-App-Id": str(app_id), "X-App-Key": app_key}
    )
    data = r.json()
    errors = _get(data, "errors")
    if errors:
        raise FetchError(f"Tradera svarade med fel: {str(errors)[:200]}")
    return parse_items(data)
