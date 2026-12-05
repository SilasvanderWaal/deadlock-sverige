"""Patch notes för boten och hemsidan: postar nya poster ur CHANGELOG.md i CHANGELOG_CHANNEL_ID.

Filen ändras bara med en ny version, och en ny version startar om boten, så det räcker att kolla en gång efter
start. Utan CHANGELOG_CHANNEL_ID postas inget: patch notes ska ha en egen kanal och faller inte tillbaka på andra.
"""
import logging

import discord
from discord.ext import commands

import changelog
from config import settings

log = logging.getLogger(__name__)

COLOR = 0xF0C440  # hemsidans guld


def changelog_embed(entry: dict) -> discord.Embed:
    embed = discord.Embed(title=entry["title"][:256], description=entry["body"][:4000], color=COLOR)
    embed.set_author(name="Nytt i boten och på hemsidan")
    if entry["date"]:
        embed.set_footer(text=entry["date"])
    return embed


class Changelog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._done = False

    @commands.Cog.listener()
    async def on_ready(self):
        if self._done:  # on_ready körs igen efter återanslutning
            return
        self._done = True
        await self.post_new()

    async def post_new(self) -> int:
        """Postar oposterade poster, äldst först. Returnerar antalet postade."""
        cid = settings.changelog_channel_id
        if not cid:
            return 0
        entries = changelog.load()
        new = changelog.unposted(entries)
        if not new:
            changelog.mark_posted([], entries)  # första start utan poster: sätt baslinjen
            return 0
        try:
            channel = self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)
            for entry in new:
                await channel.send(embed=changelog_embed(entry))
                changelog.mark_posted([entry], entries)
        except discord.Forbidden:
            log.error("Patch notes: saknar behörighet i kanal %s", cid)
            return 0
        except Exception:
            log.exception("Patch notes kunde inte postas")
            return 0
        return len(new)


async def setup(bot):
    await bot.add_cog(Changelog(bot))
