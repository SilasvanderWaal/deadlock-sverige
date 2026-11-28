"""Återkommande innehåll: veckorapport, patchpåverkan och streaks (/skam).

Ett jobb kollar var 15:e minut om det är dags att posta. Veckorapporten går måndagar från 09:00 svensk tid
och patchpåverkan en vecka efter en patch. Vad som redan postats sparas i databasen, så omstarter dubblerar inget.
"""
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands, tasks

import stats
from cogs.leaderboard import PERIOD_TEXT, Period
from config import settings
from embeds import hero_label

log = logging.getLogger(__name__)

TZ = ZoneInfo("Europe/Stockholm")
REPORT_WEEKDAY, REPORT_HOUR = 0, 9  # måndag 09:00
WEEK = 7 * 86400
COLOR, SHAME_COLOR = 0x8B0000, 0x2F2F2F
MIN_STACK_GAMES = 3


def pct(r: dict) -> float:
    return 100 * r["wins"] / r["games"] if r["games"] else 0.0


def date(ts: int) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d")


def span(start: int, end: int) -> str:
    a, b = date(start), date(end)
    return a if a == b else f"{a} till {b}"


def build_weekly_report(heroes: dict[int, str], now: int | None = None) -> discord.Embed | None:
    """Rapport för de senaste 7 dagarna, eller None om ingen medlem spelat."""
    now = now or int(time.time())
    since = now - WEEK
    totals = stats.federation_totals(since)
    if not totals["games"]:
        return None
    embed = discord.Embed(
        title=f"Veckorapport {date(since)} till {date(now)}",
        description=(
            f"Förbundet har under perioden genomfört {totals['games']} matcher "
            f"med en samlad vinstprocent om {pct(totals):.0f} %. Styrelsen har granskat underlaget."
        ),
        color=COLOR,
    )

    def add(name, value):
        embed.add_field(name=name, value=value, inline=False)

    mvp = stats.leaderboard(since, "kd", "högst", limit=1)
    if mvp:
        r = mvp[0]
        add("Veckans MVP", f"<@{r['discord_id']}>: K/D {r['total_kills'] / max(r['total_deaths'], 1):.2f} på {r['games']} matcher.")
    present = stats.leaderboard(since, "matcher", "högst", limit=1)
    if present:
        r = present[0]
        add("Mest närvarande", f"<@{r['discord_id']}>: {r['games']} matcher. Styrelsen undrar om medlemmen har ett arbete.")
    graves = stats.gravediggers(since, limit=1)
    if graves:
        r = graves[0]
        add("Gravgrävare", f"<@{r['discord_id']}>: {r['total_deaths']} dödsfall på {r['games']} matcher.")
    climbs = stats.climbers(since)
    if climbs:
        lines = []
        for c in climbs[:3]:
            if not c["old"]:
                lines.append(f"<@{c['discord_id']}>: kalibrerad till **{stats.rank_label(c['new'])}**.")
            else:
                verb = "klättrade" if c["steps"] > 0 else "föll"
                lines.append(
                    f"<@{c['discord_id']}> {verb} {abs(c['steps'])} divisioner: "
                    f"{stats.rank_label(c['old'])} till **{stats.rank_label(c['new'])}**."
                )
        add("Rankrörelser", "\n".join(lines))
    week_streaks = stats.all_streaks(since)
    if week_streaks:
        worst = max(week_streaks, key=lambda s: s["longest_loss"])
        if worst["longest_loss"] >= 3:
            add("Längsta loss streak", f"<@{worst['discord_id']}>: {worst['longest_loss']} förluster i rad. Ärendet har överlämnats till skamväggen (/skam).")
    tragic = stats.tragic_match(since)
    if tragic:
        add(
            "Veckans mest tragiska match",
            f"<@{tragic['discord_id']}> som {hero_label(heroes, tragic['hero_id'])}: "
            f"{tragic['kills']}/{tragic['deaths']}/{tragic['assists']}, förlust. Match {tragic['match_id']} (`/match`).",
        )
    duos = [s for s in stats.stacks(since, 2) if s["games"] >= MIN_STACK_GAMES]
    if duos:
        best = max(duos, key=lambda s: (s["wins"] / s["games"], s["games"]))
        a, b = best["discord_ids"]
        add("Veckans duo", f"<@{a}> och <@{b}>: {best['wins']} vinster på {best['games']} matcher ({pct(best):.0f} %).")
    embed.set_footer(text="Nästa rapport om en vecka. Protokollet justeras inte.")
    return embed


def build_impact(patch: dict, heroes: dict[int, str]) -> discord.Embed:
    impact = stats.patch_impact(patch["published"])
    embed = discord.Embed(title=f"Patchpåverkan: {patch['title'][:200]}", url=patch["link"], color=COLOR)
    days = impact["after_days"]
    if not impact["members"] and not impact["heroes"]:
        embed.description = (
            f"Underlaget räcker inte: ingen medlem har minst {stats.IMPACT_MIN_GAMES} matcher både före och efter patchen. "
            "Styrelsen avstår från att dra slutsatser, vilket är ovanligt."
        )
        return embed

    def delta(r):
        return pct(r["after"]) - pct(r["before"])

    def line(r, prefix):
        return (
            f"{prefix}: {pct(r['before']):.0f} % till **{pct(r['after']):.0f} %** ({delta(r):+.0f}), "
            f"{r['before']['games']} och {r['after']['games']} matcher"
        )

    members = sorted(impact["members"], key=delta, reverse=True)
    if members:
        embed.add_field(
            name="Vinstprocent per medlem (före, efter)",
            value="\n".join(line(r, f"<@{r['discord_id']}>") for r in members),
            inline=False,
        )
    heroes_rows = sorted(impact["heroes"], key=delta, reverse=True)
    if heroes_rows:
        shown = heroes_rows[:3] + [r for r in heroes_rows[-3:] if r not in heroes_rows[:3]]
        embed.add_field(
            name="Största förändringar per hjälte",
            value="\n".join(line(r, f"<@{r['discord_id']}> {hero_label(heroes, r['hero_id'])}") for r in shown),
            inline=False,
        )
    if len(members) >= 2 and delta(members[0]) > 0 > delta(members[-1]):
        embed.description = (
            f"Styrelsen konstaterar att patchen gynnade <@{members[0]['discord_id']}> och straffade "
            f"<@{members[-1]['discord_id']}>. Valve har inte svarat på förbundets skrivelse."
        )
    embed.set_footer(
        text=f"Jämför {stats.IMPACT_WINDOW // 86400} dagar före med {days:.0f} dagar efter. "
        f"Minst {stats.IMPACT_MIN_GAMES} matcher per sida. Andra patchar under perioden påverkar också."
    )
    return embed


class Reports(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.report_loop.start()

    async def cog_unload(self):
        self.report_loop.cancel()

    def _channel_id(self) -> int | None:
        return settings.report_channel_id or settings.match_channel_id

    @tasks.loop(minutes=15)
    async def report_loop(self):
        channel_id = self._channel_id()
        if not channel_id:
            return
        try:
            channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
            await self._maybe_weekly(channel)
            await self._maybe_impact(channel)
        except discord.Forbidden:
            log.error("Rapporter: saknar behörighet i kanal %s", channel_id)
        except Exception:
            log.exception("Rapportjobbet misslyckades")

    @report_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    async def _maybe_weekly(self, channel) -> None:
        now = datetime.now(TZ)
        if now.weekday() != REPORT_WEEKDAY or now.hour < REPORT_HOUR:
            return
        key = f"{now.isocalendar().year}-W{now.isocalendar().week:02d}"
        if stats.get_meta("weekly_report") == key:
            return
        embed = build_weekly_report(await self.bot.api.hero_names())
        if embed:
            await channel.send(embed=embed)
        stats.set_meta("weekly_report", key)  # även en tom vecka räknas som avklarad

    async def _maybe_impact(self, channel) -> None:
        patch = stats.patch_for_impact()
        if not patch:
            return
        await channel.send(embed=build_impact(patch, await self.bot.api.hero_names()))
        stats.mark_impact_posted(patch["link"])

    @app_commands.command(name="veckorapport", description="Förbundets rapport för de senaste 7 dagarna")
    async def weekly(self, interaction: discord.Interaction):
        embed = build_weekly_report(await self.bot.api.hero_names())
        if embed is None:
            await interaction.response.send_message("Ingen medlem har spelat de senaste 7 dagarna. Rapporten är tom men inte oförtjänt.")
            return
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="patchpåverkan", description="Hur påverkade en patch medlemmarnas vinstprocent?")
    @app_commands.describe(patch="Vilken patch (standard: den senaste)")
    async def impact(self, interaction: discord.Interaction, patch: str | None = None):
        p = stats.get_patch(patch)
        if p is None:
            await interaction.response.send_message("Inga patchar i arkivet än.", ephemeral=True)
            return
        await interaction.response.send_message(embed=build_impact(p, await self.bot.api.hero_names()))

    @impact.autocomplete("patch")
    async def _patch_autocomplete(self, interaction: discord.Interaction, current: str):
        return [
            app_commands.Choice(name=r["title"][:100], value=r["link"][:100]) for r in stats.search_patches(current)
        ]

    @app_commands.command(name="skam", description="Skamväggen: förbundets längsta loss streaks")
    @app_commands.describe(period="Tidsperiod")
    async def shame(self, interaction: discord.Interaction, period: Period = "totalt"):
        rows = stats.all_streaks(stats.since_ts(period))
        if not rows:
            await interaction.response.send_message("Inga matcher under perioden. Skamväggen står tom, i väntan.")
            return
        embed = discord.Embed(title=f"Skamväggen: {PERIOD_TEXT[period]}", color=SHAME_COLOR)
        by_loss = sorted(rows, key=lambda r: -r["longest_loss"])
        embed.add_field(
            name="Längsta loss streak",
            value="\n".join(
                f"{i}. <@{r['discord_id']}>: **{r['longest_loss']}** i rad ({span(r['loss_from'], r['loss_to'])})"
                for i, r in enumerate(by_loss[:10], start=1) if r["longest_loss"]
            ) or "Ingen har förlorat. Styrelsen misstänker fel i arkivet.",
            inline=False,
        )
        ongoing = sorted((r for r in rows if r["current"] <= -2), key=lambda r: r["current"])
        if ongoing:
            embed.add_field(
                name="Pågående loss streaks",
                value="\n".join(f"<@{r['discord_id']}>: {-r['current']} förluster i rad och räknar" for r in ongoing),
                inline=False,
            )
        best = max(rows, key=lambda r: r["longest_win"])
        if best["longest_win"]:
            embed.add_field(
                name="Hedersomnämnande",
                value=f"<@{best['discord_id']}>: {best['longest_win']} vinster i rad. Styrelsen nämner det motvilligt.",
                inline=False,
            )
        if by_loss[0]["longest_loss"] >= 2:
            embed.description = f"Loss streaken som <@{by_loss[0]['discord_id']}> åstadkommit har arkiverats för eftervärlden."
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(Reports(bot))
