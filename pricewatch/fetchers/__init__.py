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


async def _get_once(client, url: str) -> tuple[int, dict, bytes, str | None]:
    """Ett GET utan omdirigeringar: (status, headers med gemena nycklar, kropp högst MAX_PAGE_BYTES, teckenkodning).

    `client` är antingen en httpx-klient (Tradera, testerna) eller en `BrowserClient` (produktsidor i drift).
    """
    if isinstance(client, httpx.AsyncClient):
        async with client.stream("GET", url) as r:
            headers = {k.lower(): v for k, v in r.headers.items()}
            if r.is_redirect or r.status_code >= 400:
                return r.status_code, headers, b"", None
            return r.status_code, headers, await _read_capped(r.aiter_bytes()), r.encoding
    return await client.get_page(url)


async def _read_capped(chunks) -> bytes:
    body = bytearray()
    async for chunk in chunks:
        body.extend(chunk)
        if len(body) > MAX_PAGE_BYTES:
            break
    return bytes(body)


class BrowserClient:
    """Hämtar produktsidor med curl_cffi som Chrome, ända ner till TLS-handskakningen.

    Prisjakt svarade 403 på httpx från botens nätverk 2026-12-20; ägaren valde samma dag att boten ska se ut som
    Chrome fullt ut. Omdirigeringar följs aldrig här, utan av `fetch_page`, som kontrollerar varje adress.
    """

    def __init__(self, impersonate: str = "chrome"):
        from curl_cffi.requests import AsyncSession  # importeras här så att resten av paketet klarar sig utan

        self._session = AsyncSession(
            impersonate=impersonate, timeout=20, allow_redirects=False,
            headers={"Accept-Language": "sv-SE,sv;q=0.9,en;q=0.8"},
        )

    async def get_page(self, url: str) -> tuple[int, dict, bytes, str | None]:
        from curl_cffi.requests.errors import RequestsError

        try:
            r = await self._session.get(url, stream=True)
        except RequestsError as e:
            raise httpx.TransportError(str(e)) from e  # samma omförsök som för httpx
        try:
            headers = {k.lower(): v for k, v in r.headers.items()}
            if 300 <= r.status_code < 400 or r.status_code >= 400:
                return r.status_code, headers, b"", None
            return r.status_code, headers, await _read_capped(r.aiter_content()), r.encoding
        finally:
            await r.aclose()

    async def aclose(self) -> None:
        await self._session.close()


async def fetch_page(client, url: str, *, tries: int = 3, sleep=asyncio.sleep) -> str:
    """Hämtar en produktsida. Omdirigeringar följs bara inom de tillåtna butikerna, och svaret begränsas i storlek.

    Boten kör i ett hemnätverk, så en inklistrad adress får aldrig leda någon annanstans (ägarens beslut 2026-12-20).
    """
    for _ in range(MAX_REDIRECTS + 1):
        if not shop_for(url):
            raise FetchError(f"adressen är inte en tillåten butik: {url}")
        last: Exception | None = None
        for attempt in range(tries):
            try:
                status, headers, body, encoding = await _get_once(client, url)
            except httpx.TransportError as e:
                last = e
            else:
                if status in (301, 302, 303, 307, 308):
                    location = headers.get("location")
                    if not location:
                        raise FetchError(f"HTTP {status} utan adress")
                    url = urljoin(url, location)
                    break
                if status == 429 or status >= 500:
                    last = FetchError(f"HTTP {status}{block_hint(headers)}")
                elif status >= 400:
                    raise FetchError(f"HTTP {status}{block_hint(headers)}")
                else:
                    return body.decode(encoding or "utf-8", errors="replace")
            if attempt < tries - 1:
                await sleep(2 ** attempt * 3)
        else:
            raise FetchError(str(last))
    raise FetchError("för många omdirigeringar")


def block_hint(headers) -> str:
    """Säger vem som svarade, så att /bevaka-admin status visar om det är en bot-spärr framför butiken."""
    headers = {k.lower(): v for k, v in headers.items()}
    server = headers.get("server", "").lower()
    if "cf-ray" in headers or "cloudflare" in server:
        return ", Cloudflare"
    if "akamai" in server or "akamai-grn" in headers:
        return ", Akamai"
    if headers.get("x-datadome") or "datadome" in headers.get("set-cookie", "").lower():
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
