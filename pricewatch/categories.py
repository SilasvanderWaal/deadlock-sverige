"""Kategorierna för /bevaka, lästa ur categories.json (ändra där, inte i koden)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

PATH = Path(__file__).with_name("categories.json")


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    covers: str
    blocket: tuple[str, ...]   # blocket_api.SubCategory-namn
    tradera: tuple[int, ...]   # Traderas categoryId; tomt = utan kategorifilter
    exclude: tuple[str, ...]   # utöver DEFAULT_EXCLUDE


def _load() -> dict:
    return json.loads(PATH.read_text(encoding="utf-8"))


_RAW = _load()
DEFAULT_EXCLUDE: tuple[str, ...] = tuple(_RAW["default_exclude"])
CATEGORIES: dict[str, Category] = {
    key: Category(
        key=key, label=c["label"], covers=c.get("covers", ""), blocket=tuple(c.get("blocket") or ()),
        tradera=tuple(int(x) for x in c.get("tradera") or () if int(x)), exclude=tuple(c.get("exclude") or ()),
    )
    for key, c in _RAW["categories"].items()
}
SHOPS: dict[str, dict] = {host: v for host, v in _RAW["shops"].items() if not host.startswith("_")}
LOCATIONS: dict[str, str] = dict(_RAW["locations"])  # blocket_api.Location-namn -> svenskt namn


def get(key: str) -> Category:
    """Kategorin, eller KeyError för en okänd (t.ex. borttagen ur JSON-filen)."""
    return CATEGORIES[key]


def shop_for(url: str) -> tuple[str, dict] | None:
    """(värdnamn, butiksinfo) om adressen är https på en tillåten butik (även underdomäner), annars None."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or not host or parsed.username or parsed.password or parsed.port not in (None, 443):
        return None
    for allowed, info in SHOPS.items():
        if host == allowed or host.endswith("." + allowed):
            return allowed, info
    return None
