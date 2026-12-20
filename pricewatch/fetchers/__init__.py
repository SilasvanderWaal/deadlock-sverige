"""Gemensamt för hämtarna: asynkron HTTP-klient, omförsök och tolkning av priser."""
from __future__ import annotations

import asyncio
from urllib.parse import urljoin

import httpx

from ..categories import shop_for

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36 deadlock-sverige-pricewatch/1.0 (personliga prisbevakningar)"
)
MAX_PAGE_BYTES = 4 * 1024 * 1024  # produktsidor större än så läses inte färdigt
MAX_REDIRECTS = 5


class FetchError(RuntimeError):
    """En källa svarade inte som väntat. Meddelandet loggas och visas i /bevaka-admin status."""


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT, "Accept-Language": "sv-SE,sv;q=0.9,en;q=0.8"},
        timeout=20,
        follow_redirects=False,  # följs för hand i fetch_page, så att en butik inte kan skicka boten vidare
    )


async def get_with_retry(client: httpx.AsyncClient, url: str, *, tries: int = 3, sleep=asyncio.sleep, **kw) -> httpx.Response:
    """GET med omförsök på nätverksfel, 429 och 5xx. Andra 4xx ger fel direkt."""
    last: Exception | None = None
    for attempt in range(tries):
        try:
            r = await client.get(url, **kw)
            if r.status_code == 429 or r.status_code >= 500:
                raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
            r.raise_for_status()
            return r
        except (httpx.TransportError, httpx.HTTPStatusError) as e:
            last = e
            if isinstance(e, httpx.HTTPStatusError) and 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                raise
            if attempt < tries - 1:
                await sleep(2 ** attempt * 3)
    assert last is not None
    raise last


async def fetch_page(client: httpx.AsyncClient, url: str, *, tries: int = 3, sleep=asyncio.sleep) -> str:
    """Hämtar en produktsida. Omdirigeringar följs bara inom de tillåtna butikerna, och svaret begränsas i storlek.

    Boten kör i ett hemnätverk, så en inklistrad adress får aldrig leda någon annanstans (ägarens beslut 2026-12-20).
    """
    for _ in range(MAX_REDIRECTS + 1):
        if not shop_for(url):
            raise FetchError(f"adressen är inte en tillåten butik: {url}")
        last: Exception | None = None
        for attempt in range(tries):
            try:
                async with client.stream("GET", url) as r:
                    if r.is_redirect:
                        location = r.headers.get("location")
                        if not location:
                            raise FetchError(f"HTTP {r.status_code} utan adress")
                        url = urljoin(url, location)
                        break
                    if r.status_code == 429 or r.status_code >= 500:
                        raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                    if r.status_code >= 400:
                        raise FetchError(f"HTTP {r.status_code}{block_hint(r)}")
                    body = bytearray()
                    async for chunk in r.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_PAGE_BYTES:
                            break
                    return bytes(body).decode(r.encoding or "utf-8", errors="replace")
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                last = e
                if attempt < tries - 1:
                    await sleep(2 ** attempt * 3)
        else:
            raise FetchError(str(last))
    raise FetchError("för många omdirigeringar")


def block_hint(r: httpx.Response) -> str:
    """Säger vem som svarade, så att /bevaka-admin status visar om det är en bot-spärr framför butiken."""
    server = r.headers.get("server", "").lower()
    if "cf-ray" in r.headers or "cloudflare" in server:
        return ", Cloudflare"
    if "akamai" in server or "akamai-grn" in r.headers:
        return ", Akamai"
    if r.headers.get("x-datadome") or "datadome" in r.headers.get("set-cookie", "").lower():
        return ", DataDome"
    if server:
        return f", server {server[:30]}"
    return ""


def parse_price(value) -> int | None:
    """'8 990,00 kr' / '8990.00' / 8990 / '8\\u00a0990:-' -> 8990"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(round(value))
    s = str(value).replace("\u00a0", " ").replace("\u202f", " ").replace(" ", "")
    s = s.replace("SEK", "").replace("sek", "").replace("kr", "").replace(":-", "").strip()
    if not s:
        return None
    if "," in s and "." in s:  # 1.234,50 eller 1,234.50
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = f"{head}.{tail}" if len(tail) <= 2 else head + tail
    elif s.count(".") == 1 and len(s.rpartition(".")[2]) == 3:
        s = s.replace(".", "")  # 8.990 = åttatusen niohundranittio
    try:
        return int(round(float(s)))
    except ValueError:
        return None
