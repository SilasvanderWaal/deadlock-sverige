"""Blocket via communitypaketet `blocket-api` (inofficiellt).

Blocket har inget officiellt sök-API. Paketet anropar samma JSON-endpoints som blocket.se och kan sluta fungera när
Blocket ändrar dem: `pip install -U blocket-api` (eller bygg om avbilden) brukar räcka. Pollningen är 15 minuter.
"""
from __future__ import annotations

from ..models import Listing

SITE = "https://www.blocket.se"


def parse_docs(data: dict) -> list[Listing]:
    """Blockets sökresultat -> annonser. Annonser utan id hoppas över (de skulle annars få nyckeln blocket:None)."""
    out: list[Listing] = []
    for d in (data or {}).get("docs") or []:
        ad_id = d.get("id") or d.get("ad_id")
        if not ad_id:
            continue
        price_obj = d.get("price") or {}
        price = price_obj.get("amount") if isinstance(price_obj, dict) else price_obj
        loc = d.get("location")
        if isinstance(loc, dict):
            loc = loc.get("name")
        url = d.get("canonical_url") or f"{SITE}/recommerce/forsale/item/{ad_id}"
        try:
            price = int(price) if price is not None else None
        except (TypeError, ValueError):
            price = None
        out.append(Listing(
            source="blocket", source_id=str(ad_id), title=d.get("heading") or "", price=price, url=url,
            condition="used", location=loc if isinstance(loc, str) else None,
        ))
    return out


async def search(query: str, *, sub_category: str, location: str | None = None, client=None) -> list[Listing]:
    """En sökning i en underkategori, nyast först. `location` är ett blocket_api.Location-namn eller None."""
    from blocket_api import AsyncBlocketAPI, Location, SortOrder, SubCategory  # importeras här: testerna behöver det inte

    kwargs: dict = {"sort_order": SortOrder.PUBLISHED_DESC, "sub_category": SubCategory[sub_category]}
    if location:
        kwargs["locations"] = [Location[location]]
    async with AsyncBlocketAPI() as api:
        return parse_docs(await api.search(query, **kwargs))
