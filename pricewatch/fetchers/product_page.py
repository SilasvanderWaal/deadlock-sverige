"""Nypriser från produktsidor (Prisjakt, Inet, Komplett, Proshop, NetOnNet, Elgiganten, ...).

Butikerna och Prisjakt bäddar in schema.org-data (JSON-LD) för Google, vilket är mycket stabilare än att skrapa
sidornas layout. Reservväg: prisets meta-taggar. Priset är det lägsta erbjudandet som finns i lager; extrapriser
(priceSpecification, flera offers, AggregateOffer) hanteras, ordinarie pris (StrikethroughPrice/ListPrice) och pris
utan moms räknas inte. Kontrollerat mot riktiga sidor 2026-12-20: Prisjakt (AggregateOffer), Komplett och Proshop
(Offer), NetOnNet (bara priceSpecification) och Elgiganten (priceSpecification med överstruket pris och pris utan
moms). Inet och Webhallen har varken JSON-LD eller pris-taggar i HTML:en: priset kommer med JavaScript.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup

from ..categories import shop_for
from ..models import Listing
from . import fetch_page, parse_price

IN_STOCK = ("instock", "limitedavailability", "onlineonly", "instoreonly")
NOT_A_PRICE = ("strikethroughprice", "listprice", "msrp", "minimumadvertisedprice", "srp")


def source_name(url: str) -> str:
    shop = shop_for(url)
    host = shop[0] if shop else "butik"
    return host.split(".")[0]  # prisjakt, inet, komplett, ...


def _iter_jsonld(soup: BeautifulSoup) -> Iterator[dict]:
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = [data]
        while stack:
            node = stack.pop(0)
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                yield node
                for key in ("@graph", "hasVariant", "mainEntity"):
                    if key in node:
                        stack.append(node[key])


def _is_type(node: dict, name: str) -> bool:
    t = node.get("@type")
    return t == name or (isinstance(t, list) and name in t)


def _short(value) -> str:
    return str(value or "").rsplit("/", 1)[-1].lower()


def _spec_price(spec) -> int | None:
    """Lägsta pris i priceSpecification (objekt eller lista), utan ordinarie/överstrukna priser."""
    specs = spec if isinstance(spec, list) else [spec]
    prices = [
        parse_price(s.get("price"))
        for s in specs
        if isinstance(s, dict) and _short(s.get("priceType")) not in NOT_A_PRICE
        and s.get("valueAddedTaxIncluded") not in (False, "false", "False")  # Elgiganten listar även priset utan moms
    ]
    prices = [p for p in prices if p is not None]
    return min(prices) if prices else None


def offers_price(offers) -> tuple[int | None, int | None]:
    """(lägsta pris i lager, lägsta pris oavsett lager). Saknas availability räknas erbjudandet som i lager."""
    if offers is None:
        return None, None
    stack = [offers] if isinstance(offers, dict) else list(offers) if isinstance(offers, list) else []
    best_stock: int | None = None
    best_any: int | None = None
    while stack:
        o = stack.pop()
        if not isinstance(o, dict):
            continue
        nested = o.get("offers")
        if _is_type(o, "AggregateOffer") and nested:
            stack.extend(nested if isinstance(nested, list) else [nested])
            continue
        candidates = [
            _spec_price(o.get("priceSpecification")) if o.get("priceSpecification") else None,
            parse_price(o.get("lowPrice")),
            parse_price(o.get("price")),
        ]
        candidates = [p for p in candidates if p is not None]
        if not candidates:
            continue
        p = min(candidates)
        avail = _short(o.get("availability"))
        if not avail or avail in IN_STOCK:
            best_stock = p if best_stock is None else min(best_stock, p)
        best_any = p if best_any is None else min(best_any, p)
    return best_stock, best_any


def parse_product_page(html: str, url: str) -> Listing | None:
    """Sidan -> en Listing med lägsta pris i lager. price=None om allt är slut; None om inget pris alls hittades.

    `extra["any_price"]` är lägsta pris oavsett lager, för beskedet när adressen läggs till.
    """
    soup = BeautifulSoup(html, "html.parser")
    title: str | None = None
    in_stock_price = any_price = None
    for node in _iter_jsonld(soup):
        if not _is_type(node, "Product"):
            continue
        title = title or node.get("name")
        stock, anyp = offers_price(node.get("offers"))
        if stock is not None:
            in_stock_price = stock if in_stock_price is None else min(in_stock_price, stock)
        if anyp is not None:
            any_price = anyp if any_price is None else min(any_price, anyp)

    if any_price is None:
        for attrs in ({"property": "product:price:amount"}, {"property": "og:price:amount"}, {"itemprop": "price"}):
            tag = soup.find("meta", attrs=attrs) or soup.find(attrs=attrs)
            if tag:
                price = parse_price(tag.get("content") or tag.get_text())
                if price is not None:
                    any_price = price
                    avail = soup.find("meta", attrs={"property": "product:availability"}) or soup.find(
                        attrs={"itemprop": "availability"})
                    status = (avail.get("content") or avail.get("href") or "") if avail else ""
                    status = _short(status).replace(" ", "")
                    if not status or status in IN_STOCK:
                        in_stock_price = price
                    break

    if any_price is None:
        return None
    if not title:
        og = soup.find("meta", property="og:title")
        title = og.get("content") if og else (soup.title.string.strip() if soup.title and soup.title.string else url)
    return Listing(
        source=source_name(url), source_id=url, title=str(title).strip(), price=in_stock_price, url=url,
        condition="new", extra={"in_stock": in_stock_price is not None, "any_price": any_price},
    )


# --- Prisjakts kategorisidor (/c/...) med filter --------------------------------------------------
#
# Listan finns i HTML:en utan JavaScript: ett kort per produkt (li[data-test=ProductGridCard]) med länk
# (produkt.php?p=ID), namn (data-test=ProductName) och lägsta pris ("6 299 kr"). 44 produkter per sida; boten
# hämtar första sidan sorterad på pris (sort=price), alltså de billigaste. Kontrollerat mot en riktig sida 2026-12-20.

PRISJAKT = "https://www.prisjakt.nu"
_PRICE_TEXT = re.compile(r"^\d[\d\s]*kr$")


def is_category_url(url: str) -> bool:
    shop = shop_for(url)
    return bool(shop and shop[0] == "prisjakt.nu" and urlparse(url).path.startswith("/c/"))


def category_fetch_url(url: str) -> str:
    """Samma filter, men billigast först och första sidan."""
    parts = urlparse(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in ("sort", "offset")]
    query.append(("sort", "price"))
    return urlunparse(parts._replace(query=urlencode(query), fragment=""))


def parse_category_page(html: str, list_url: str) -> list[Listing]:
    """Produkterna på en kategorisida. Nyckeln är produktsidans adress, så historiken delas med den som bevakar
    samma produkt direkt. `extra["list_url"]` säger vilken lista produkten kom från."""
    soup = BeautifulSoup(html, "html.parser")
    out: list[Listing] = []
    seen: set[str] = set()
    for card in soup.select('li[data-test="ProductGridCard"]'):
        link = card.select_one('a[href*="produkt.php"]')
        name = card.select_one('[data-test="ProductName"]')
        if not link or not name:
            continue
        pid = dict(parse_qsl(urlparse(link.get("href", "")).query)).get("p")
        if not pid or not pid.isdigit() or pid in seen:
            continue
        seen.add(pid)
        price = None
        for span in card.find_all("span"):
            text = " ".join(span.get_text().replace("\u00a0", " ").split())
            if _PRICE_TEXT.match(text):
                price = parse_price(text)
                break
        url = f"{PRISJAKT}/produkt.php?p={pid}"
        title = (name.get("title") or name.get_text()).strip()
        out.append(Listing(
            source="prisjakt", source_id=url, title=title, price=price, url=url, condition="new",
            extra={"in_stock": price is not None, "list_url": list_url},
        ))
    return out


async def fetch(client: httpx.AsyncClient, url: str) -> Listing | list[Listing] | None:
    """En produktsida ger en Listing (eller None), en Prisjakt-kategorisida en lista."""
    if is_category_url(url):
        return parse_category_page(await fetch_page(client, category_fetch_url(url)), url)
    return parse_product_page(await fetch_page(client, url), url)
