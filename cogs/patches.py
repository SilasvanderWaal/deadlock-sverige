"""Patchnoter: /patchnotes och automatisk publicering i PATCH_CHANNEL_ID."""
import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

import stats
from config import settings

log = logging.getLogger(__name__)

CHUNK = 4000  # embed-beskrivning tål 4096 tecken
COLOR = 0x8B0000
CHECK_MINUTES = 30


def chunks(text: str, size: int = CHUNK) -> list[str]:
    """Delar texten på radbrytningar så att ingen del överstiger `size` tecken."""
    parts, current = [], ""
    for line in text.split("\n"):
        while len(line) > size:  # en enskild rad längre än en hel del: kapa hårt
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:size])
            line = line[size:]
        if len(current) + len(line) + 1 > size:
            parts.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        parts.append(current)
    return parts or ["Patchen saknar text. Valve har talat utan att säga något."]


def patch_embed(p: dict, body: str, part: int | None = None, total: int | None = None) -> discord.Embed:
    embed = discord.Embed(title=p["title"][:256], url=p["link"], description=body, color=COLOR)
    if p["published"]:
        embed.timestamp = datetime.fromtimestamp(p["published"], tz=timezone.utc)
    if total and total > 1:
        embed.set_footer(text=f"Del {part} av {total}")
    return embed


class Patches(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.patch_loop.start()

    async def cog_unload(self):
        self.patch_loop.cancel()

    @tasks.loop(minutes=CHECK_MINUTES)
    async def patch_loop(self):
        """Hämtar patchnoter och publicerar nya i PATCH_CHANNEL_ID."""
        try:
            new = await stats.refresh_patches(self.bot.api)
        except Exception:
            log.exception("Kunde inte hämta patchnoter")
            return
        if not settings.patch_channel_id:
            # Ingen kanal: låt bara den nyaste vänta, så att kanalen inte översvämmas när den väl konfigureras.
            for link in new[:-1]:
                stats.mark_patch_posted(link, None)
            return
        for link in new:
            try:
                await self.publish(stats.get_patch(link))
            except discord.Forbidden:
                log.error("Saknar behörighet att publicera patchnoter i %s", settings.patch_channel_id)
                return  # försök igen vid nästa varv
            except Exception:
                log.exception("Kunde inte publicera patch %s", link)
                return

    @patch_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    async def publish(self, p: dict) -> None:
        channel = self.bot.get_channel(settings.patch_channel_id) or await self.bot.fetch_channel(
            settings.patch_channel_id
        )
        parts = chunks(p["body"])
        intro = "Valve har utfärdat ändringar i regelverket. Förbundet har diariefört dem nedan."
        name = p["title"][:100]
        if isinstance(channel, discord.ForumChannel):
            created = await channel.create_thread(
                name=name, content=intro, embed=patch_embed(p, parts[0], 1, len(parts)), reason="Patchnoter"
            )
            thread = created.thread
        else:
            message = await channel.send(intro, embed=patch_embed(p, parts[0], 1, len(parts)))
            if isinstance(channel, discord.TextChannel) and channel.is_news():
                try:
                    await message.publish()  # nyhetskanal: skicka vidare till följande servrar
                except discord.HTTPException:
                    log.warning("Kunde inte publicera patchmeddelandet vidare")
            thread = await message.create_thread(name=name, auto_archive_duration=10080) if len(parts) > 1 else None
        for i, body in enumerate(parts[1:], start=2):
            await thread.send(embed=patch_embed(p, body, i, len(parts)))
        stats.mark_patch_posted(p["link"], thread.id if thread else None)

    @app_commands.command(name="patchnotes", description="Visa Valves senaste patchnoter (eller en äldre)")
    @app_commands.describe(patch="Vilken patch (standard: den senaste)", hela="Skicka hela texten till dig privat")
    async def patchnotes(self, interaction: discord.Interaction, patch: str | None = None, hela: bool = False):
        p = stats.get_patch(patch)
        if p is None:
            await interaction.response.send_message(
                "Inga patchnoter i arkivet än. Förbundet hämtar dem var 30:e minut.", ephemeral=True
            )
            return
        parts = chunks(p["body"])
        embed = patch_embed(p, parts[0], 1, len(parts))
        if len(parts) > 1 and not hela:
            where = f"tråden <#{p['thread_id']}>" if p["thread_id"] else f"[Steam]({p['link']})"
            embed.add_field(
                name="Fortsättning",
                value=f"{len(parts) - 1} delar till. Läs i {where}, eller kör `/patchnotes hela:True`.",
                inline=False,
            )
        await interaction.response.send_message(embed=embed)
        if hela:
            for i, body in enumerate(parts[1:], start=2):
                await interaction.followup.send(embed=patch_embed(p, body, i, len(parts)), ephemeral=True)

    @patchnotes.autocomplete("patch")
    async def _patch_autocomplete(self, interaction: discord.Interaction, current: str):
        return [
            app_commands.Choice(name=r["title"][:100], value=r["link"][:100])
            for r in stats.search_patches(current)
        ]


async def setup(bot):
    await bot.add_cog(Patches(bot))
