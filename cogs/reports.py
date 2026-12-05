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

import channels
import stats
from cogs.deep import awards_embed
from cogs.leaderboard import PERIOD_TEXT, Period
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
            f"{totals['games']} matcher den här veckan, {pct(totals):.0f} % winrate totalt. "
            "Här är veckan ni helst vill glömma."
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
        add("Mest närvarande", f"<@{r['discord_id']}>: {r['games']} matcher. Har du ett jobb? Sover du?")
    graves = stats.gravediggers(since, limit=1)
    if graves:
        r = graves[0]
        add("Veckans feeder", f"<@{r['discord_id']}>: {r['avg_deaths']:.1f} deaths per match ({r['games']} matcher). Fiendelaget tackar.")
    climbs = stats.climbers(since)
    if climbs:
        lines = []
        for c in climbs[:3]:
            if not c["old"]:
                lines.append(f"<@{c['discord_id']}>: placerad i **{stats.rank_label(c['new'])}**.")
            else:
                verb = "klättrade" if c["steps"] > 0 else "föll"
                lines.append(
                    f"<@{c['discord_id']}> {verb} {abs(c['steps'])} divisioner: "
                    f"{stats.rank_label(c['old'])} till **{stats.rank_label(c['new'])}**."
                )
        add("Rankändringar", "\n".join(lines))
    week_streaks = stats.all_streaks(since)
    if week_streaks:
        worst = max(week_streaks, key=lambda s: s["longest_loss"])
        if worst["longest_loss"] >= 3:
            add("Längsta loss streak", f"<@{worst['discord_id']}>: {worst['longest_loss']} förluster i rad. Det står på skamväggen nu (/skam).")
    tragic = stats.tragic_match(since)
    if tragic:
        add(
            "Veckans mest tragiska match",
            f"<@{tragic['discord_id']}> som {hero_label(heroes, tragic['hero_id'])}: "
            f"{tragic['kills']}/{tragic['deaths']}/{tragic['assists']}, förlust. Match {tragic['match_id']} (`/match`). Vila i frid.",
        )
    duos = [s for s in stats.stacks(since, 2) if s["games"] >= MIN_STACK_GAMES]
    if duos:
        best = max(duos, key=lambda s: (s["wins"] / s["games"], s["games"]))
        a, b = best["discord_ids"]
        add("Veckans duo", f"<@{a}> och <@{b}>: {best['wins']} vinster på {best['games']} matcher ({pct(best):.0f} %).")
    embed.set_footer(text="Nästa rapport om en vecka. Klagomål ignoreras.")
    return embed


def build_impact(patch: dict, heroes: dict[int, str]) -> discord.Embed:
    impact = stats.patch_impact(patch["published"])
    embed = discord.Embed(title=f"Patch impact: {patch['title'][:200]}", url=patch["link"], color=COLOR)
    days = impact["after_days"]
    if not impact["members"] and not impact["heroes"]:
        embed.description = (
            f"För lite data: ingen har minst {stats.IMPACT_MIN_GAMES} matcher både före och efter patchen. "
            "Spela mer om ni vill veta vem Valve hatar."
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
            name="Winrate per person (före, efter)",
            value="\n".join(line(r, f"<@{r['discord_id']}>") for r in members),
            inline=False,
        )
    heroes_rows = sorted(impact["heroes"], key=delta, reverse=True)
    if heroes_rows:
        shown = heroes_rows[:3] + [r for r in heroes_rows[-3:] if r not in heroes_rows[:3]]
        embed.add_field(
            name="Största förändringar per hero",
            value="\n".join(line(r, f"<@{r['discord_id']}> {hero_label(heroes, r['hero_id'])}") for r in shown),
            inline=False,
        )
    if len(members) >= 2 and delta(members[0]) > 0 > delta(members[-1]):
        embed.description = (
            f"Patchen var snäll mot <@{members[0]['discord_id']}> och brutal mot "
            f"<@{members[-1]['discord_id']}>. Valve har inte svarat på våra mejl."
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

    @tasks.loop(minutes=15)
    async def report_loop(self):
        # Varje del för sig, så att en kanal utan behörighet inte stoppar de andra.
        for kind, jobs in ((channels.REPORTS, (self._maybe_weekly, self._maybe_impact)), (channels.AWARDS, (self._maybe_awards,))):
            try:
                channel = await channels.resolve(self.bot, kind)
                if channel is None:
                    continue
                for job in jobs:
                    await job(channel)
            except discord.Forbidden:
                log.error("Rapporter: saknar behörighet i kanal %s (%s)", channels.channel_id(kind), kind)
            except Exception:
                log.exception("Rapportjobbet misslyckades (%s)", kind)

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

    async def _maybe_awards(self, channel) -> None:
        """Veckans awards, måndagar samtidigt som veckorapporten. "vecka" är de senaste sju dygnen."""
        now = datetime.now(TZ)
        if now.weekday() != REPORT_WEEKDAY or now.hour < REPORT_HOUR:
            return
        key = f"{now.isocalendar().year}-W{now.isocalendar().week:02d}"
        if stats.get_meta("awards_week") == key:
            return
        embed = awards_embed("vecka", "Veckans awards", describe=True)
        if embed:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        stats.set_meta("awards_week", key)  # även en vecka utan awards räknas som avklarad

    async def _maybe_impact(self, channel) -> None:
        patch = stats.patch_for_impact()
        if not patch:
            return
        await channel.send(embed=build_impact(patch, await self.bot.api.hero_names()))
        stats.mark_impact_posted(patch["link"])

    @app_commands.command(name="veckorapport", description="Rapporten för de senaste 7 dagarna")
    async def weekly(self, interaction: discord.Interaction):
        embed = build_weekly_report(await self.bot.api.hero_names())
        if embed is None:
            await interaction.response.send_message("Ingen har spelat de senaste 7 dagarna. Har alla äntligen gått vidare i livet?")
            return
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="patchpåverkan", description="Vem vann och vem förlorade på en patch?")
    @app_commands.describe(patch="Vilken patch (standard: den senaste)")
    async def impact(self, interaction: discord.Interaction, patch: str | None = None):
        p = stats.get_patch(patch)
        if p is None:
            await interaction.response.send_message("Boten har inte hämtat några patchar än.", ephemeral=True)
            return
        await interaction.response.send_message(embed=build_impact(p, await self.bot.api.hero_names()))

    @impact.autocomplete("patch")
    async def _patch_autocomplete(self, interaction: discord.Interaction, current: str):
        return [
            app_commands.Choice(name=r["title"][:100], value=r["link"][:100]) for r in stats.search_patches(current)
        ]

    @app_commands.command(name="skam", description="Skamväggen: de längsta loss streaksen")
    @app_commands.describe(period="Tidsperiod")
    async def shame(self, interaction: discord.Interaction, period: Period = "totalt"):
        rows = stats.all_streaks(stats.since_ts(period))
        if not rows:
            await interaction.response.send_message("Inga matcher under perioden. Skamväggen är tom, än så länge.")
            return
        embed = discord.Embed(title=f"Skamväggen: {PERIOD_TEXT[period]}", color=SHAME_COLOR)
        by_loss = sorted(rows, key=lambda r: -r["longest_loss"])
        embed.add_field(
            name="Längsta loss streak",
            value="\n".join(
                f"{i}. <@{r['discord_id']}>: **{r['longest_loss']}** i rad ({span(r['loss_from'], r['loss_to'])})"
                for i, r in enumerate(by_loss[:10], start=1) if r["longest_loss"]
            ) or "Ingen har förlorat. Det måste vara en bugg.",
            inline=False,
        )
        ongoing = sorted((r for r in rows if r["current"] <= -2), key=lambda r: r["current"])
        if ongoing:
            embed.add_field(
                name="Pågående loss streaks",
                value="\n".join(f"<@{r['discord_id']}>: {-r['current']} förluster i rad och räknar. Gå och lägg dig." for r in ongoing),
                inline=False,
            )
        best = max(rows, key=lambda r: r["longest_win"])
        if best["longest_win"]:
            embed.add_field(
                name="Ljusglimten",
                value=f"<@{best['discord_id']}>: {best['longest_win']} vinster i rad. Det får vi väl nämna också.",
                inline=False,
            )
        if by_loss[0]["longest_loss"] >= 2:
            embed.description = f"<@{by_loss[0]['discord_id']}> håller rekordet. Det glömmer vi aldrig."
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(Reports(bot))
