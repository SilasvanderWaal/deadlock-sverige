"""/förhandsvisa: vad måndagens automatiska inlägg skulle säga, och om kanaler och behörigheter är i ordning.

Bara för moderatorer (Hantera server), och svaret syns bara för den som frågar. Ändrar ingenting: inga roller delas
ut, ingen veckopeng betalas och inget markeras som postat. Siffrorna gäller just nu; på måndag räknas de om.
"""
import time
from datetime import datetime, timedelta

import discord
from discord import app_commands
from discord.ext import commands

import channels
import stats
from cogs.deep import awards_embed
from cogs.economy import kr, role_line, week_bounds
from cogs.reports import REPORT_HOUR, REPORT_WEEKDAY, TZ, WEEK, build_impact, build_weekly_report

COLOR = 0x5C6DAB
KINDS = (
    (channels.REPORTS, "Veckorapport och patchpåverkan", "REPORT_CHANNEL_ID"),
    (channels.AWARDS, "Veckans awards", "AWARDS_CHANNEL_ID"),
    (channels.BETS, "Bets, veckopeng och utmaningar", "BETS_CHANNEL_ID"),
    (channels.ACHIEVEMENTS, "Prestationsroller", "ACHIEVEMENTS_CHANNEL_ID"),
)


def next_report(now: datetime) -> datetime:
    """Nästa måndag 09:00 (eller i dag, om det är måndag före 09:00)."""
    days = (REPORT_WEEKDAY - now.weekday()) % 7
    when = (now + timedelta(days=days)).replace(hour=REPORT_HOUR, minute=0, second=0, microsecond=0)
    return when if when > now else when + timedelta(days=7)


def channel_check(guild: discord.Guild, kind: str, label: str, env: str) -> tuple[str, bool]:
    """(rad, ok) för en sorts inlägg: vilken kanal det hamnar i och om boten får posta där."""
    cid = channels.channel_id(kind)
    if not cid:
        return f"**{label}**: ingen kanal. Sätt `{env}` (eller `REPORT_CHANNEL_ID`). Inget postas.", False
    own = getattr(channels.settings, channels._OWN[kind])
    where = f"<#{cid}>" + ("" if own else f" (reserv, `{env}` saknas)")
    channel = guild.get_channel(cid)
    if channel is None:
        return f"**{label}**: kanal {cid} finns inte på servern eller syns inte för boten.", False
    perms = channel.permissions_for(guild.me)
    missing = [name for name, ok in (("Send Messages", perms.send_messages), ("Embed Links", perms.embed_links),
                                     ("View Channel", perms.view_channel)) if not ok]
    if missing:
        return f"**{label}**: {where}, men boten saknar {', '.join(missing)}.", False
    return f"**{label}**: {where}", True


def roles_check(guild: discord.Guild) -> tuple[str, bool]:
    me = guild.me
    if not me.guild_permissions.manage_roles:
        return "**Roller**: boten saknar Manage Roles. Inga prestationsroller kan delas ut.", False
    problems, created = [], []
    for name in stats.ACHIEVEMENT_ROLES:
        role = discord.utils.get(guild.roles, name=name) or discord.utils.get(
            guild.roles, name=stats.LEGACY_ROLE_NAMES.get(name, "")
        )
        if role is None:
            created.append(name)
        elif role >= me.top_role:
            problems.append(name)
    if problems:
        return f"**Roller**: botens roll måste ligga ovanför {', '.join(problems)}. Flytta den i serverinställningarna.", False
    note = f" ({', '.join(created)} skapas på måndag)" if created else ""
    return f"**Roller**: Manage Roles finns{note}.", True


def preview(embed: discord.Embed | None, kind: str, guild: discord.Guild) -> discord.Embed | None:
    """Märker ett embed som förhandsvisning med kanalens namn (författarfältet kan inte visa kanallänkar)."""
    if embed is not None:
        channel = guild.get_channel(channels.channel_id(kind) or 0)
        embed.set_author(name=f"Förhandsvisning · {'#' + channel.name if channel else 'postas inte'}")
    return embed


def batches(embeds: list[discord.Embed], max_chars: int = 5800, max_count: int = 10) -> list[list[discord.Embed]]:
    """Delar upp embeds i meddelanden: Discord tillåter 10 embeds och 6000 tecken sammanlagt per meddelande."""
    out, current, size = [], [], 0
    for e in embeds:
        if current and (size + len(e) > max_chars or len(current) == max_count):
            out.append(current)
            current, size = [], 0
        current.append(e)
        size += len(e)
    return out + ([current] if current else [])


class Preview(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="förhandsvisa", description="Vad måndagens inlägg skulle säga, och om kanalerna fungerar")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def preview_monday(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        now = datetime.now(TZ)
        when = next_report(now)
        heroes = await self.bot.api.hero_names()

        checks = [channel_check(guild, *k) for k in KINDS] + [roles_check(guild)]
        ok = all(passed for _, passed in checks)
        head = discord.Embed(
            title="Förhandsvisning av måndagen",
            description=(
                f"Nästa utskick: <t:{int(when.timestamp())}:F> (<t:{int(when.timestamp())}:R>).\n"
                + ("Allt ser ut att fungera." if ok else "Det finns saker att fixa innan dess.")
                + "\n\n" + "\n".join(line for line, _ in checks)
            ),
            color=COLOR if ok else 0xD0644F,
        )
        head.set_footer(text="Siffrorna gäller just nu och räknas om på måndag. Inget har postats eller ändrats.")

        embeds = [head]
        report = build_weekly_report(heroes)
        embeds.append(preview(report, channels.REPORTS, guild) or discord.Embed(
            description="**Veckorapport**: ingen har spelat de senaste 7 dagarna, så ingen rapport postas.", color=COLOR))
        patch = stats.patch_for_impact()
        if patch:
            embeds.append(preview(build_impact(patch, heroes), channels.REPORTS, guild))
        embeds.append(preview(awards_embed("vecka", "Veckans awards", describe=True), channels.AWARDS, guild) or discord.Embed(
            description=f"**Veckans awards**: ingen har {stats.MIN_GAMES_RATE} matcher den senaste veckan, så inget postas.",
            color=COLOR))

        winners = stats.achievement_winners(int(time.time()) - WEEK)
        roles = discord.Embed(title="Veckans roller", description="\n".join(role_line(n, winners[n]) for n in stats.ACHIEVEMENT_ROLES),
                              color=0xB8860B)
        embeds.append(preview(roles, channels.ACHIEVEMENTS, guild))

        members = len(stats.all_members())
        embeds.append(preview(discord.Embed(
            description=f"Veckopengen på {kr(stats.WEEKLY_ALLOWANCE)} betalas ut till {members} personer.", color=0xB8860B,
        ), channels.BETS, guild))
        economy = self.bot.get_cog("Economy")
        if economy is not None:
            week, since, until = week_bounds(when)
            embeds.append(preview(economy.challenges_embed(week, since, until, announce=True), channels.BETS, guild))

        for batch in batches(embeds):
            await interaction.followup.send(embeds=batch, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Preview(bot))
