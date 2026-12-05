from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

import stats

MEDALS = ["🥇", "🥈", "🥉"]
PERIOD_TEXT = {"vecka": "senaste 7 dagarna", "månad": "senaste 30 dagarna", "totalt": "all time"}
METRIC_TEXT = {"vinster": "Vinster", "matcher": "Matcher", "kd": "K/D", "winrate": "Winrate"}
Period = Literal["vecka", "månad", "totalt"]


class Leaderboard(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="topplista", description="Topplistan, eller bottenlistan om du vill se någon lida")
    @app_commands.describe(period="Tidsperiod", matt="Rangordna efter", ordning="Högst eller lägst först")
    @app_commands.rename(matt="mått")
    async def top(
        self,
        interaction: discord.Interaction,
        period: Period = "månad",
        matt: Literal["vinster", "matcher", "kd", "winrate"] = "vinster",
        ordning: Literal["högst", "lägst"] = "högst",
    ):
        rows = stats.leaderboard(stats.since_ts(period), matt, ordning)
        if not rows:
            extra = f" (minst {stats.MIN_GAMES_RATE} matcher krävs)" if matt in stats.RATE_METRICS else ""
            await interaction.response.send_message(f"För lite matcher under perioden{extra}. Spela mer.")
            return
        lines = []
        for i, r in enumerate(rows):
            place = MEDALS[i] if i < len(MEDALS) else f"{i + 1}."
            kd = r["total_kills"] / max(r["total_deaths"], 1)
            winrate = round(100 * r["wins"] / r["games"])
            lines.append(f"{place} <@{r['discord_id']}>: {r['wins']} V av {r['games']} ({winrate} %), K/D {kd:.2f}")
        title = "Topplista" if ordning == "högst" else "Bottenlista"
        embed = discord.Embed(
            title=f"{title}: {METRIC_TEXT[matt]}, {PERIOD_TEXT[period]}",
            description="\n".join(lines),
            color=0x8B0000 if ordning == "högst" else 0x2F2F2F,
        )
        if matt in stats.RATE_METRICS:
            embed.set_footer(text=f"Minst {stats.MIN_GAMES_RATE} matcher krävs för att synas.")
        await interaction.response.send_message(embed=embed)

    async def _extremes(self, interaction: discord.Interaction, period: str, metric: str, fmt) -> None:
        """Högst och lägst i samma svar. Samma regler som /topplista (minst MIN_GAMES_RATE matcher)."""
        rows = stats.leaderboard(stats.since_ts(period), metric, "högst", limit=1000)
        if not rows:
            await interaction.response.send_message(
                f"För lite matcher under perioden (minst {stats.MIN_GAMES_RATE} krävs). Spela mer."
            )
            return
        # Ingen medlem ska stå i båda listorna: med få medlemmar delas de mellan topp och botten.
        n_top = min(3, (len(rows) + 1) // 2)
        top = rows[:n_top]
        bottom = rows[max(n_top, len(rows) - 3):][::-1]

        def lines(group):
            return "\n".join(
                f"{i + 1}. <@{r['discord_id']}>: **{fmt(r)}** ({r['games']} matcher)" for i, r in enumerate(group)
            )

        embed = discord.Embed(title=f"{METRIC_TEXT[metric]}: {PERIOD_TEXT[period]}", color=0x8B0000)
        embed.add_field(name="Högst", value=lines(top), inline=False)
        if bottom:
            embed.add_field(name="Lägst", value=lines(bottom), inline=False)
        else:
            embed.description = "Bara en person har spelat tillräckligt, och är alltså både bäst och sämst. Grattis, typ."
        embed.set_footer(text=f"Minst {stats.MIN_GAMES_RATE} matcher krävs för att synas.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="winrate", description="Högst och lägst winrate på servern")
    @app_commands.describe(period="Tidsperiod")
    async def winrate(self, interaction: discord.Interaction, period: Period = "månad"):
        await self._extremes(interaction, period, "winrate", lambda r: f"{100 * r['wins'] / r['games']:.0f} %")

    @app_commands.command(name="kd", description="Högst och lägst K/D på servern")
    @app_commands.describe(period="Tidsperiod")
    async def kd(self, interaction: discord.Interaction, period: Period = "månad"):
        await self._extremes(
            interaction, period, "kd", lambda r: f"{r['total_kills'] / max(r['total_deaths'], 1):.2f}"
        )

    @app_commands.command(name="feeder", description="Vem dör mest per match? Någon måste ju vinna det här också")
    @app_commands.describe(period="Tidsperiod")
    async def feeder(self, interaction: discord.Interaction, period: Period = "månad"):
        rows = stats.gravediggers(stats.since_ts(period))
        if not rows:
            await interaction.response.send_message(
                f"Ingen har spelat minst {stats.MIN_GAMES_RATE} matcher under perioden, så ingen feeder kan utses."
            )
            return
        winner = rows[0]
        lines = [
            f"{i + 1}. <@{r['discord_id']}>: **{r['avg_deaths']:.1f}** deaths per match "
            f"({r['total_deaths']} på {r['games']} matcher, värsta match {r['worst']})"
            for i, r in enumerate(rows)
        ]
        embed = discord.Embed(
            title=f"Feeder: {PERIOD_TEXT[period]}",
            description=f"<@{winner['discord_id']}> är periodens feeder med {winner['avg_deaths']:.1f} deaths per match. "
            "Fiendelaget tackar för alla souls.\n\n" + "\n".join(lines),
            color=0x2F2F2F,
        )
        embed.set_footer(text=f"Snitt per match. Minst {stats.MIN_GAMES_RATE} matcher krävs för att synas.")
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(Leaderboard(bot))
