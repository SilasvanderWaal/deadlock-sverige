import asyncio
import logging
import sqlite3
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands, tasks

import profile_sync
import stats
from deadlock_api import SteamBusy
from config import settings
from embeds import profile_embed

log = logging.getLogger(__name__)


class Members(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.refresh_loop.change_interval(minutes=settings.refresh_minutes)
        self.refresh_loop.start()

    async def cog_unload(self):
        self.refresh_loop.cancel()

    @tasks.loop(minutes=30)
    async def refresh_loop(self):
        """Uppdaterar alla länkade medlemmar i bakgrunden. Kommandona läser bara från databasen."""
        guild = self.bot.home_guild()
        members = stats.all_members()
        account_ids = [r["account_id"] for r in members]
        await stats.refresh_overview(self.bot.api, account_ids)  # rank + hjältar i två anrop
        await stats.refresh_heroes(self.bot.api)                 # hjältekatalog för hemsidan, högst en gång per dygn
        await stats.refresh_items(self.bot.api)                  # item-katalog för hemsidans matchsida, likaså
        await stats.refresh_mates(self.bot.api, account_ids)     # ett anrop per medlem + ett för Steam-namn
        await stats.refresh_scoreboards(self.bot.api, account_ids)  # 8 mått × 3 perioder, ~2 MB analytics-kvot styck
        for row in members:
            try:
                await stats.refresh_history(self.bot.api, row["account_id"])
            except Exception:
                log.exception("Uppdatering misslyckades för %s", row["account_id"])
            await profile_sync.sync_by_id(self.bot, guild, row["discord_id"])
            await asyncio.sleep(2)
        try:
            await stats.refresh_rosters(self.bot.api)  # alla spelare i nya matcher: nemesis (~1 MB kvot per match)
        except Exception:
            log.exception("Matchernas spelare kunde inte uppdateras")

    @refresh_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="länka", description="Koppla ditt Discord-konto till ditt Deadlock-konto")
    @app_commands.describe(konto="Konto-ID, SteamID64, Steam-profillänk (även /id/...) eller Steam-namn")
    @app_commands.guild_only()
    async def link(self, interaction: discord.Interaction, konto: str):
        await interaction.response.defer(ephemeral=True)
        try:
            account_id = await stats.resolve_account(self.bot.api, konto)
        except SteamBusy:
            await interaction.followup.send(
                "Steam vill inte slå upp fler länkar just nu. Vänta en stund, eller skriv Steam-namnet i stället "
                "för länken, så söker boten på det.",
                ephemeral=True,
            )
            return
        except Exception:
            log.exception("Steam-länken kunde inte lösas upp")
            await interaction.followup.send("Steam svarade inte när länken skulle slås upp. Försök igen om en stund.", ephemeral=True)
            return
        if account_id is None and stats.vanity_name(konto):
            await interaction.followup.send(
                "Hittade ingen Steam-profil för den länken. Kolla stavningen, eller använd en länk med siffror "
                "(steamcommunity.com/profiles/...).",
                ephemeral=True,
            )
            return
        if account_id is None:
            # Inget ID: sök på Steam-namn och låt medlemmen välja, så att ingen länkas till fel konto av misstag.
            try:
                hits = await self.bot.api.search_players(konto.strip())
            except Exception:
                log.exception("Namnsökning misslyckades")
                hits = []
            if not hits:
                await interaction.followup.send(
                    "Hittade ingen spelare med det namnet. Testa med konto-ID, SteamID64 eller en "
                    "profil-länk från Steam.",
                    ephemeral=True,
                )
                return
            lines = [f"• **{h['name']}**: `{h['account_id']}` ({h['matches_30d']} matcher senaste 30 dagarna)" for h in hits]
            await interaction.followup.send(
                "Hittade de här. Kör `/länka` igen med rätt konto-ID:\n" + "\n".join(lines), ephemeral=True
            )
            return
        try:
            n = await stats.refresh_member(self.bot.api, account_id)
        except Exception:
            log.exception("Länkning misslyckades")
            await interaction.followup.send(
                "API:et svarade inte eller kontot hittades inte. Försök igen om en stund.", ephemeral=True
            )
            return
        try:
            stats.link(interaction.user.id, account_id)
        except sqlite3.IntegrityError:
            await interaction.followup.send(
                "Det kontot är redan länkat till någon annan.",
                ephemeral=True,
            )
            return
        notes = await profile_sync.sync_member(self.bot, interaction.guild, interaction.user, force=True)
        text = (
            f"Klart, kontot är länkat. Hittade {n} matcher. Nu får vi se hur illa det är.\n"
            "Din statistik syns på hemsidan. Vill du hellre gömma den kör du `/synlighet läge:privat`."
        )
        if notes:
            text += "\n" + "\n".join(f"• {line}" for line in notes)
        await interaction.followup.send(text, ephemeral=True)

    @app_commands.command(name="synka", description="Uppdatera din rank-badge och profilpost nu")
    @app_commands.guild_only()
    async def sync(self, interaction: discord.Interaction):
        account_id = stats.get_account(interaction.user.id)
        if not account_id:
            await interaction.response.send_message("Du har inte länkat något konto än. Kör /länka först.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await stats.refresh_member(self.bot.api, account_id)
        except Exception:
            log.exception("Synk misslyckades")
            await interaction.followup.send("API:et svarade inte. Försök igen om en stund.", ephemeral=True)
            return
        notes = await profile_sync.sync_member(self.bot, interaction.guild, interaction.user, force=True)
        await interaction.followup.send("\n".join(f"• {n}" for n in notes) or "Inget nytt att uppdatera.", ephemeral=True)

    @app_commands.command(name="profil", description="Visa din (eller en annan medlems) Deadlock-statistik")
    @app_commands.describe(medlem="Vems profil du vill se")
    async def profile(self, interaction: discord.Interaction, medlem: discord.Member | None = None):
        target = medlem or interaction.user
        account_id = stats.get_account(target.id)
        if not account_id:
            await interaction.response.send_message(
                f"{target.display_name} har inte länkat något konto än. Kör /länka först.", ephemeral=True
            )
            return
        heroes = await self.bot.api.hero_names()
        embed = profile_embed(target.display_name, target.mention, stats.profile(account_id), heroes)
        await interaction.response.send_message(embed=embed)


    @app_commands.command(name="synlighet", description="Visa eller ändra om din statistik syns på hemsidan")
    @app_commands.describe(läge="Offentlig eller privat. Utelämna för att se nuvarande läge.")
    async def visibility(
        self, interaction: discord.Interaction, läge: Literal["offentlig", "privat"] | None = None
    ):
        current = stats.get_public(interaction.user.id)
        if current is None:
            await interaction.response.send_message("Du har inte länkat något konto än. Kör /länka först.", ephemeral=True)
            return
        if läge is None:
            text = (
                "Din statistik är **offentlig** och syns på hemsidan. Det är standard."
                if current else
                "Din statistik är **privat** och syns inte på hemsidan."
            )
            await interaction.response.send_message(
                text + "\nÄndra med `/synlighet läge:offentlig` eller `/synlighet läge:privat`. "
                "Gäller bara hemsidan: topplistor och inlägg här på servern påverkas inte.",
                ephemeral=True,
            )
            return
        stats.set_public(interaction.user.id, läge == "offentlig")
        text = (
            "Nu är din statistik offentlig och syns på hemsidan. "
            "Ångrar du dig kör du `/synlighet läge:privat`."
            if läge == "offentlig" else
            "Nu är din statistik privat och syns inte längre på hemsidan. "
            "Siffrorna finns kvar, men nu är det bara du som behöver se dem."
        )
        await interaction.response.send_message(text, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Members(bot))
