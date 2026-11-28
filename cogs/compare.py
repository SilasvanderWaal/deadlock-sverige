import discord
from discord import app_commands
from discord.ext import commands

import stats
from cogs.leaderboard import PERIOD_TEXT, Period

W = 14  # kolumnbredd i jämförelsetabellen


def _numbers(account_id: int, since: int) -> dict:
    p = stats.profile(account_id)  # rank är alltid den aktuella
    t = stats.totals(account_id, since)
    games = t["games"]
    return {
        "rank": stats.rank_label(p["badge"]),
        "games": games,
        "winrate": 100 * t["wins"] / games if games else None,
        "kd": t["kills"] / max(t["deaths"], 1) if games else None,
        "deaths_pg": t["deaths"] / games if games else None,
    }


def _fmt(v, kind: str) -> str:
    if v is None:
        return "-"
    return {"winrate": f"{v:.0f} %", "kd": f"{v:.2f}", "deaths_pg": f"{v:.1f}"}.get(kind, str(v))


class Compare(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="jämför", description="Jämför två medlemmar sida vid sida")
    @app_commands.describe(
        spelare="Första medlemmen", med="Andra medlemmen (standard: du själv)", period="Tidsperiod"
    )
    async def compare(
        self,
        interaction: discord.Interaction,
        spelare: discord.Member,
        med: discord.Member | None = None,
        period: Period = "totalt",
    ):
        other = med or interaction.user
        accounts = {m.id: stats.get_account(m.id) for m in (spelare, other)}
        missing = [m.display_name for m in (spelare, other) if not accounts[m.id]]
        if missing:
            await interaction.response.send_message(
                f"Akt saknas för: {', '.join(missing)}. De måste använda /länka först.", ephemeral=True
            )
            return
        since = stats.since_ts(period)
        a, b = _numbers(accounts[spelare.id], since), _numbers(accounts[other.id], since)
        na, nb = spelare.display_name[: W - 2], other.display_name[: W - 2]

        def row(label: str, key: str) -> str:
            return f"{label:<16}{_fmt(a[key], key):<{W}}{_fmt(b[key], key):<{W}}"

        table = "\n".join([
            f"{'':<16}{na:<{W}}{nb:<{W}}",
            f"{'Rank':<16}{a['rank']:<{W}}{b['rank']:<{W}}",
            f"{'Matcher':<16}{a['games']:<{W}}{b['games']:<{W}}",
            row("Vinstprocent", "winrate"),
            row("K/D", "kd"),
            row("Deaths/match", "deaths_pg"),
        ])

        score = {spelare.display_name: 0, other.display_name: 0}
        for key, higher_is_better in (("winrate", True), ("kd", True), ("deaths_pg", False)):
            va, vb = a[key], b[key]
            if va is None or vb is None or va == vb:
                continue
            a_better = (va > vb) == higher_is_better
            score[(spelare if a_better else other).display_name] += 1
        (n1, s1), (n2, s2) = score.items()
        if s1 == s2:
            verdict = "Utslaget är oavgjort. Förbundet föreslår 1v1 mid."
        else:
            winner, ws = (n1, s1) if s1 > s2 else (n2, s2)
            verdict = f"Styrelsen finner {winner} statistiskt överlägsen i {ws} av 3 kategorier. Ingen har bett om en revansch."
        embed = discord.Embed(
            title=f"Jämförelseprotokoll: {PERIOD_TEXT[period]}", description=f"```\n{table}\n```\n{verdict}", color=0x8B0000
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(Compare(bot))
