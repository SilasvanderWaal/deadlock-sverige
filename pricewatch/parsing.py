"""Tolkning av modalens fält, och tillbaka till text när modalen fylls i för /bevaka redigera."""
from __future__ import annotations

import re

from .categories import shop_for

MAX_TERMS = 20
MAX_QUERIES = 5
MAX_URLS = 5


class ParseError(ValueError):
    """Felmeddelandet visas för användaren, så det är på svenska."""


def _split(text: str) -> list[str]:
    """Delar på komma, semikolon och radbrytning; tar bort tomma delar och dubbletter (ordningen behålls)."""
    out: list[str] = []
    for part in re.split(r"[,;\n]", text or ""):
        part = " ".join(part.split())
        if part and part.lower() not in (p.lower() for p in out):
            out.append(part)
    return out


def parse_queries(text: str) -> list[str]:
    queries = _split(text)
    if not queries:
        raise ParseError("Du behöver minst ett sökord. Boten är bra, men den läser inte tankar.")
    if len(queries) > MAX_QUERIES:
        raise ParseError(f"Högst {MAX_QUERIES} sökningar per bevakning.")
    return queries


def parse_terms(text: str) -> tuple[list[str], list[str]]:
    """'4070, super, -ti, 32gb|2x16' -> (['4070', 'super', '32gb|2x16'], ['ti']).

    Ett inledande minus betyder uteslut. "a|b" betyder något av dem; mellanslag runt | tas bort.
    """
    include: list[str] = []
    exclude: list[str] = []
    for part in _split(text):
        negative = part.startswith("-")
        part = part.lstrip("-").strip()
        alternatives = [a.strip() for a in part.split("|") if a.strip()]
        if not alternatives:
            continue
        term = "|".join(alternatives)
        if negative:
            exclude.extend(a for a in alternatives if a not in exclude)  # "-a|b" = uteslut båda
        elif term not in include:
            include.append(term)
    if len(include) + len(exclude) > MAX_TERMS:
        raise ParseError(f"Högst {MAX_TERMS} termer. Det här är en prisbevakning, inte en roman.")
    return include, exclude


_USED_WORDS = ("begagnat", "begagnad", "beg", "used", "b")
_NEW_WORDS = ("nytt", "ny", "nya", "new", "n")
_AMOUNT = re.compile(r"(\d[\d\s.]*(?:,\d{1,2})?)\s*(k)?\b", re.IGNORECASE)


def _amount(text: str) -> int:
    m = _AMOUNT.search(text)
    if not m:
        raise ParseError(f"Hittar inget pris i \"{text.strip()}\". Skriv till exempel `begagnat 4500, nytt 5990`.")
    raw = m.group(1).replace(" ", "").rstrip(".")
    if m.group(2):  # "5k", "4.5k", "4,5k"
        value = round(float(raw.replace(",", ".")) * 1000)
    else:
        value = int(raw.split(",")[0].replace(".", ""))  # ören struntar vi i
    if value <= 0:
        raise ParseError("Ett målpris på noll kronor är ett önsketänkande, inte en bevakning.")
    return value


def parse_targets(text: str) -> tuple[int | None, int | None]:
    """'begagnat 4500, nytt 5990' -> (4500, 5990). '4500' -> (4500, 4500). Tomt -> (None, None).

    Komma skiljer delarna åt, så tusental skrivs med mellanslag eller punkt ("4 500", "4.500") eller "4,5k".
    """
    text = (text or "").strip()
    if not text:
        return None, None
    text = re.sub(r"(\d),(\d)(?=\s*k\b)", r"\1.\2", text, flags=re.IGNORECASE)  # "4,5k" delas inte på kommat
    used = new = None
    plain: list[int] = []
    for part in re.split(r"[,;\n]", text):
        if not part.strip():
            continue
        words = re.findall(r"[a-zåäö]+", part.lower())
        words = [w for w in words if w not in ("kr", "sek", "k")]
        if any(w in _USED_WORDS for w in words):
            used = _amount(part)
        elif any(w in _NEW_WORDS for w in words):
            new = _amount(part)
        elif words:
            raise ParseError(f"Förstår inte \"{part.strip()}\". Skriv `begagnat 4500, nytt 5990` eller bara `4500`.")
        else:
            plain.append(_amount(part))
    if plain:
        if len(plain) > 1 or (used is not None and new is not None):
            raise ParseError("Flera priser utan etikett. Skriv `begagnat 4500, nytt 5990`.")
        used = plain[0] if used is None else used
        new = plain[0] if new is None else new
    return used, new


def parse_urls(text: str) -> tuple[list[str], list[str]]:
    """Adresser per rad (eller mellanslag). Returnerar (godkända, nekade). Bara https på butikerna i categories.json."""
    ok: list[str] = []
    rejected: list[str] = []
    for raw in (text or "").split():
        url = raw.strip().strip("<>")
        if not url:
            continue
        url = url.split("#")[0]
        if shop_for(url):
            if url not in ok:
                ok.append(url)
        else:
            rejected.append(url)
    if len(ok) > MAX_URLS:
        raise ParseError(f"Högst {MAX_URLS} produktsidor per bevakning.")
    return ok, rejected


# --- tillbaka till text (förifylld modal) --------------------------------------

def format_terms(include: list[str], exclude: list[str]) -> str:
    return ", ".join(list(include) + [f"-{x}" for x in exclude])


def format_targets(used: int | None, new: int | None) -> str:
    if used is not None and used == new:
        return str(used)
    parts = []
    if used is not None:
        parts.append(f"begagnat {used}")
    if new is not None:
        parts.append(f"nytt {new}")
    return ", ".join(parts)
