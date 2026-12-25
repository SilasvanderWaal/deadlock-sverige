"""Avgör om en annons är värd ett DM (prototypens regler, med "redan aviserad" per användare)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .models import MIN_PRICE, Deal, Listing, Watch


@dataclass
class Context:
    """Vad vi visste om annonsen *före* den här omgången, och om användarens tidigare DM."""

    prev_price: int | None       # senaste pris före omgången (gemensamt för alla användare)
    alerted_price: int | None    # lägsta pris användaren redan fått DM om (per användare)
    window_min: int | None       # lägsta pris i fönstret för "lägsta på länge" (nya produkter)
    history_points: int          # antal sparade prispunkter före omgången
    used_median: float | None
    used_count: int


def fmt(n: float | int) -> str:
    return f"{int(round(n)):,}".replace(",", " ") + " kr"


def evaluate(
    l: Listing, w: Watch, ctx: Context, *, now: datetime | None = None, auction_alert_hours: float = 6,
    min_median_samples: int = 5,
) -> Deal | None:
    if l.price is None or l.price < MIN_PRICE:
        return None
    if ctx.alerted_price is not None and l.price >= ctx.alerted_price:
        return None  # redan aviserad till det här priset eller lägre

    drop = ""
    if ctx.prev_price is not None and l.price < ctx.prev_price:
        drop = f" (sänkt från {fmt(ctx.prev_price)})"

    if l.condition == "new":
        if w.max_price_new is not None and l.price <= w.max_price_new:
            return Deal(l, w, f"Nytt: {fmt(l.price)}, under ditt mål {fmt(w.max_price_new)}{drop}")
        # Målpriset är ett tak (Silas 2026-12-25): "lägsta på länge" gäller bara bevakningar utan nypris-mål.
        if w.max_price_new is not None:
            return None
        if ctx.window_min is not None and ctx.history_points >= 2 and l.price < ctx.window_min:
            return Deal(l, w, f"Nytt: lägsta priset på länge, {fmt(l.price)} (förra lägsta {fmt(ctx.window_min)})")
        return None

    if l.auction:
        # Bud går bara uppåt: avisera en gång, och bara när auktionen snart slutar.
        if ctx.alerted_price is not None or l.ends_at is None:
            return None
        remaining = l.ends_at - (now or datetime.now(timezone.utc))
        if timedelta(0) < remaining <= timedelta(hours=auction_alert_hours):
            target = w.max_price_used
            if target is not None and l.price <= target:
                hours = remaining.total_seconds() / 3600
                return Deal(l, w, f"Auktion som slutar om {hours:.1f} h, nästa bud {fmt(l.price)} (ditt mål {fmt(target)})")
        return None

    if w.max_price_used is not None and l.price <= w.max_price_used:
        return Deal(l, w, f"Begagnat: {fmt(l.price)}, under ditt mål {fmt(w.max_price_used)}{drop}")

    # Samma sak här: med ett begagnat-mål skickas inget över det, hur billigt det än är mot medianen.
    if w.max_price_used is not None:
        return None
    if w.below_median_pct and ctx.used_median and ctx.used_count >= min_median_samples:
        threshold = ctx.used_median * (1 - w.below_median_pct / 100)
        if l.price <= threshold:
            pct = 100 * (1 - l.price / ctx.used_median)
            return Deal(
                l, w,
                f"Begagnat: {fmt(l.price)}, {pct:.0f} % under medianen {fmt(ctx.used_median)} ({ctx.used_count} annonser){drop}",
            )
    return None
