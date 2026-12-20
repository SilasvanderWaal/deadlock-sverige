import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    token: str = os.getenv("DISCORD_TOKEN", "")
    api_key: str | None = os.getenv("DEADLOCK_API_KEY") or None
    # Steam Web API-nyckel (gratis, steamcommunity.com/dev/apikey): löser upp /id/-länkar pålitligt i /spelare och /länka
    steam_api_key: str | None = os.getenv("STEAM_API_KEY") or None
    guild_id: int | None = int(os.environ["GUILD_ID"]) if os.getenv("GUILD_ID") else None
    profile_forum_id: int | None = int(os.environ["PROFILE_FORUM_ID"]) if os.getenv("PROFILE_FORUM_ID") else None
    patch_channel_id: int | None = int(os.environ["PATCH_CHANNEL_ID"]) if os.getenv("PATCH_CHANNEL_ID") else None
    match_channel_id: int | None = int(os.environ["MATCH_CHANNEL_ID"]) if os.getenv("MATCH_CHANNEL_ID") else None
    # Valfritt: slash-kommandon körs bara här (och i trådar i kanalen); i andra kanaler svarar boten med en länk hit.
    command_channel_id: int | None = int(os.environ["COMMAND_CHANNEL_ID"]) if os.getenv("COMMAND_CHANNEL_ID") else None
    match_feed_minutes: int = int(os.getenv("MATCH_FEED_MINUTES", "10"))
    # Veckorapport och patchpåverkan. Utelämnad = samma kanal som matchflödet.
    report_channel_id: int | None = int(os.environ["REPORT_CHANNEL_ID"]) if os.getenv("REPORT_CHANNEL_ID") else None
    # Patch notes för boten och hemsidan (CHANGELOG.md). Ingen reservkanal: utan den postas inget.
    changelog_channel_id: int | None = int(os.environ["CHANGELOG_CHANNEL_ID"]) if os.getenv("CHANGELOG_CHANNEL_ID") else None
    # Egna kanaler per sorts inlägg (se channels.py). Utelämnad = REPORT_CHANNEL_ID, sedan MATCH_CHANNEL_ID.
    awards_channel_id: int | None = int(os.environ["AWARDS_CHANNEL_ID"]) if os.getenv("AWARDS_CHANNEL_ID") else None
    bets_channel_id: int | None = int(os.environ["BETS_CHANNEL_ID"]) if os.getenv("BETS_CHANNEL_ID") else None
    achievements_channel_id: int | None = (
        int(os.environ["ACHIEVEMENTS_CHANNEL_ID"]) if os.getenv("ACHIEVEMENTS_CHANNEL_ID") else None
    )
    # Valfritt: hemsidans adress som medlemmarna når den på (t.ex. http://192.168.1.20:8000). Ger länkar i /builds.
    site_url: str | None = (os.getenv("SITE_URL") or "").rstrip("/") or None
    # Prisbevakning (/bevaka). Tradera-nycklar: gratis utvecklarkonto på https://api.tradera.com/register.
    tradera_app_id: str | None = os.getenv("TRADERA_APP_ID") or None
    tradera_app_key: str | None = os.getenv("TRADERA_APP_KEY") or None
    # #fynd: där "Dela i #fynd" postar. Utan den visas inte knappen.
    deals_channel_id: int | None = int(os.environ["DEALS_CHANNEL_ID"]) if os.getenv("DEALS_CHANNEL_ID") else None
    # En påminnelse per användare med stängda DM. Utelämnad = kommandokanalen.
    pricewatch_fallback_channel_id: int | None = (
        int(os.environ["PRICEWATCH_FALLBACK_CHANNEL_ID"]) if os.getenv("PRICEWATCH_FALLBACK_CHANNEL_ID") else None
    )
    # Varning när en källa fallerat fem omgångar i rad. Utelämnad = bara i loggen.
    pricewatch_log_channel_id: int | None = (
        int(os.environ["PRICEWATCH_LOG_CHANNEL_ID"]) if os.getenv("PRICEWATCH_LOG_CHANNEL_ID") else None
    )
    pricewatch_market_minutes: int = int(os.getenv("PRICEWATCH_MARKET_MINUTES", "15"))
    pricewatch_product_minutes: int = int(os.getenv("PRICEWATCH_PRODUCT_MINUTES", "120"))
    pricewatch_max_watches: int = int(os.getenv("PRICEWATCH_MAX_WATCHES", "10"))
    pricewatch_auction_hours: float = float(os.getenv("PRICEWATCH_AUCTION_HOURS", "6"))
    pricewatch_new_low_days: int = int(os.getenv("PRICEWATCH_NEW_LOW_DAYS", "30"))
    db_path: str = os.getenv("DB_PATH", "data/forbund.db")
    refresh_minutes: int = int(os.getenv("REFRESH_MINUTES", "60"))


settings = Settings()
