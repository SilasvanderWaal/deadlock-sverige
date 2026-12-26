import asyncio
import logging

import discord
from discord.ext import commands

import db
from command_channel import redirect_text
from config import settings
from deadlock_api import DeadlockAPI

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx loggar varje förfrågan med hela URL:en på INFO, och Steams ResolveVanityURL har nyckeln i URL:en.
logging.getLogger("httpx").setLevel(logging.WARNING)

EXTENSIONS = ("cogs.members", "cogs.leaderboard", "cogs.compare", "cogs.fun", "cogs.patches", "cogs.social", "cogs.live", "cogs.deep", "cogs.reports", "cogs.economy", "cogs.matchdata", "cogs.help", "cogs.changelog", "cogs.preview", "cogs.builds", "cogs.pricewatch", "cogs.wrapped")


class ForbundTree(discord.app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Kommandon utanför kommandokanalen besvaras bara med en länk dit (se command_channel)."""
        text = redirect_text(interaction, settings.command_channel_id)
        if text is None:
            return True
        await interaction.response.send_message(text, ephemeral=True)
        return False


class ForbundBot(commands.Bot):
    def __init__(self):
        # Bara slash-kommandon behövs: inga privilegierade intents.
        super().__init__(
            command_prefix=commands.when_mentioned, intents=discord.Intents.default(), tree_cls=ForbundTree
        )
        self.api = DeadlockAPI(settings.api_key, steam_key=settings.steam_api_key)

    def home_guild(self) -> discord.Guild | None:
        if settings.guild_id:
            return self.get_guild(settings.guild_id)
        return self.guilds[0] if len(self.guilds) == 1 else None

    async def setup_hook(self):
        db.init()
        for ext in EXTENSIONS:
            await self.load_extension(ext)
        if settings.guild_id:  # snabb synk under utveckling
            guild = discord.Object(id=settings.guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()

    async def close(self):
        await self.api.close()
        await super().close()


async def main():
    if not settings.token:
        raise SystemExit("DISCORD_TOKEN saknas. Kopiera .env.example till .env och fyll i den.")
    async with ForbundBot() as bot:
        await bot.start(settings.token)


if __name__ == "__main__":
    asyncio.run(main())
