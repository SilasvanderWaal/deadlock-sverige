from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

import stats

MEDALS = ["🥇", "🥈", "🥉"]
PERIOD_TEXT = {"vecka": "senaste 7 dagarna", "månad": "senaste 30 dagarna", "totalt": "hela arkivet"}
METRIC_TEXT = {"vinster": "vinster", "matcher": "matcher", "kd": "K/D", "vinstprocent": "vinstprocent"}
Period = Literal["vecka", "månad", "totalt"]


class Leaderboard(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="topplista", description="Förbundets rangordning: högst eller lägst")
    @app_commands.describe(period="Tidsperiod", matt="Rangordna efter", ordning="Högst eller lägst först")
    @app_commands.rename(matt="mått")
    async def top(
        self,
        interaction: discord.Interaction,
        period: Period = "månad",
        matt: Literal["vinster", "matcher", "kd", "vinstprocent"] = "vinster",
        ordning: Literal["högst", "lägst"] = "högst",
    ):
        rows = stats.leaderboard(stats.since_ts(period), matt, ordning)
        if not rows:
            extra = f" (minst {stats.MIN_GAMES_RATE} matcher krävs)" if matt in stats.RATE_METRICS else ""
            await interaction.response.send_message(f"Arkivet räcker inte till för perioden{extra}.")
            return
        lines = []
        for i, r in enumerate(rows):
            place = MEDALS[i] if i < len(MEDALS) else f"{i + 1}."
            kd = r["total_kills"] / max(r["total_deaths"], 1)
            winrate = round(100 * r["wins"] / r["games"])
            lines.append(f"{place} <@{r['discord_id']}>: {r['wins']} V av {r['games']} ({winrate} %), K/D {kd:.2f}")
        title = "Topplista" if ordning == "högst" else "Botten"
        embed = discord.Embed(
            title=f"{title}: {METRIC_TEXT[matt]}, {PERIOD_TEXT[period]}",
            description="\n".join(lines),
            color=0x8B0000 if ordning == "högst" else 0x2F2F2F,
        )
        if matt in stats.RATE_METRICS:
            embed.set_footer(text=f"Minst {stats.MIN_GAMES_RATE} matcher krävs för att synas.")
        await interaction.response.send_message(embed=embed)

    async def _extremes(self, interaction: discord.Interaction, period: str, metric: str, fmt) -> None:
        """Högst och lägst i samma protokoll. Samma regler som /topplista (minst MIN_GAMES_RATE matcher)."""
        rows = stats.leaderboard(stats.since_ts(period), metric, "högst", limit=1000)
        if not rows:
            await interaction.response.send_message(
                f"Arkivet räcker inte till för perioden (minst {stats.MIN_GAMES_RATE} matcher krävs)."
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
            embed.description = "Endast en medlem uppfyller kraven och är därmed både bäst och sämst."
        embed.set_footer(text=f"Minst {stats.MIN_GAMES_RATE} matcher krävs för att synas.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="vinstprocent", description="Högst och lägst vinstprocent i förbundet")
    @app_commands.describe(period="Tidsperiod")
    async def winrate(self, interaction: discord.Interaction, period: Period = "månad"):
        await self._extremes(interaction, period, "vinstprocent", lambda r: f"{100 * r['wins'] / r['games']:.0f} %")

    @app_commands.command(name="kd", description="Högst och lägst K/D i förbundet")
    @app_commands.describe(period="Tidsperiod")
    async def kd(self, interaction: discord.Interaction, period: Period = "månad"):
        await self._extremes(
            interaction, period, "kd", lambda r: f"{r['total_kills'] / max(r['total_deaths'], 1):.2f}"
        )

    @app_commands.command(name="gravgrävare", description="Perioden i dödens tecken")
    @app_commands.describe(period="Tidsperiod")
    async def gravedigger(self, interaction: discord.Interaction, period: Period = "månad"):
        rows = stats.gravediggers(stats.since_ts(period))
        if not rows:
            await interaction.response.send_message("Inga dödsfall registrerade. Förbundet är misstänksamt.")
            return
        winner = rows[0]
        lines = [
            f"{i + 1}. <@{r['discord_id']}>: {r['total_deaths']} dödsfall på {r['games']} matcher "
            f"(snitt {r['total_deaths'] / r['games']:.1f}, värsta match {r['worst']})"
            for i, r in enumerate(rows)
        ]
        embed = discord.Embed(
            title=f"Gravgrävare: {PERIOD_TEXT[period]}",
            description=f"Styrelsen utser <@{winner['discord_id']}> till Gravgrävare med "
            f"{winner['total_deaths']} dokumenterade dödsfall. Ingen gratulerar.\n\n" + "\n".join(lines),
            color=0x2F2F2F,
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(Leaderboard(bot))
