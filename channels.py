"""Vilken kanal varje sorts automatiskt inlägg hamnar i.

Varje sort har en egen inställning. Saknas den faller inlägget tillbaka på REPORT_CHANNEL_ID och sedan
MATCH_CHANNEL_ID, så en server med bara en kanal inställd fungerar som förut. Matchflödet (cogs/live.py) och
patchnoterna (cogs/patches.py) har egna kanaler och berörs inte.
"""
from config import settings

REPORTS = "reports"            # veckorapporten och patchpåverkan
AWARDS = "awards"              # veckans awards
BETS = "bets"                  # avgjorda bets, veckopeng, veckans utmaningar och klarade utmaningar
ACHIEVEMENTS = "achievements"  # veckans prestationsroller (Veckans MVP, Feeder, Unstoppable, Tiltad)

_OWN = {
    REPORTS: "report_channel_id",
    AWARDS: "awards_channel_id",
    BETS: "bets_channel_id",
    ACHIEVEMENTS: "achievements_channel_id",
}


def channel_id(kind: str) -> int | None:
    """Kanal-ID för en sorts inlägg, med reservkanaler. None = posta inte."""
    return getattr(settings, _OWN[kind]) or settings.report_channel_id or settings.match_channel_id


async def resolve(bot, kind: str):
    """Kanalobjektet för en sorts inlägg, eller None om ingen kanal är inställd."""
    cid = channel_id(kind)
    if not cid:
        return None
    return bot.get_channel(cid) or await bot.fetch_channel(cid)
