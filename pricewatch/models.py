"""Gemensamma datatyper: en annons eller produktsida, en bevakning och ett fynd."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

MIN_PRICE = 100  # struntar i "1 kr" och "bud"-annonser (fast golv, ägarens beslut 2026-12-20)


@dataclass
class Listing:
    """En prisobservation från någon källa, i samma form oavsett källa."""

    source: str              # "blocket", "tradera", "prisjakt", "inet", ...
    source_id: str           # stabilt id inom källan (annons-id, eller produktsidans adress)
    title: str
    price: int | None        # hela kronor; None = inget pris (t.ex. slut i lager)
    url: str
    condition: str = "used"  # "new" eller "used"
    location: str | None = None
    auction: bool = False    # True = priset är nästa bud, inte ett fast pris
    ends_at: datetime | None = None  # bara auktioner, alltid med tidszon
    extra: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.source}:{self.source_id}"


@dataclass
class Watch:
    """En bevakning från tabellen watches."""

    id: int
    user_id: int
    guild_id: int | None
    category: str
    name: str
    queries: list[str]
    include: list[str] = field(default_factory=list)   # alla måste finnas ("a|b" = något av dem)
    exclude: list[str] = field(default_factory=list)
    max_price_used: int | None = None
    max_price_new: int | None = None
    product_urls: list[str] = field(default_factory=list)
    location: str | None = None   # blocket_api.Location-namn; None = hela Sverige
    paused: bool = False
    below_median_pct: float = 20
    created_at: int = 0


@dataclass
class Deal:
    listing: Listing
    watch: Watch
    reason: str  # varför det räknas som fynd, på svenska
