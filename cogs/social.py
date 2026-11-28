"""Socialt: /lagkamrater och /stackar. Läser bara från databasen."""
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

import stats
from cogs.leaderboard import PERIOD_TEXT, Period

COLOR = 0x8B0000
MIN_STACK_GAMES = 3  # stackar spelar mer sällan än enskilda medlemmar: lägre gräns än MIN_GAMES_RATE
STACK_NAMES = {2: "Duon", 3: "Trion", 4: "Kvartetten", 5: "Femstacken", 6: "Sexstacken"}
SIZES = {"duo": 2, "trio": 3, "alla": None}


def winrate(r: dict) -> float:
    return r["wins"] / r["games"] if r["games"] else 0.0


def record(r: dict) -> str:
    return f"{r['games']} matcher, {100 * winrate(r):.0f} % vinster"


def stack_label(ids: tuple) -> str:
    return " + ".join(f"<@{i}>" for i in ids)


def best_and_worst(rows: list[dict], min_games: int) -> tuple[list[dict], list[dict]]:
    """Som /kd: ingen hamnar i båda listorna när det finns få att välja mellan."""
    ranked = sorted((r for r in rows if r["games"] >= min_games), key=lambda r: (-winrate(r), -r["games"]))
    n_top = min(3, (len(ranked) + 1) // 2)
    return ranked[:n_top], ranked[max(n_top, len(ranked) - 3):][::-1]


class Social(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="lagkamrater", description="Med vem vinner (och förlorar) medlemmen?")
    @app_commands.describe(medlem="Medlemmen vars samarbeten ska granskas", period="Tidsperiod")
    async def teammates(
        self, interaction: discord.Interaction, medlem: discord.Member | None = None, period: Period = "totalt"
    ):
        target = medlem or interaction.user
        account_id = stats.get_account(target.id)
        if not account_id:
            await interaction.response.send_message(f"{target.display_name} saknar akt. Använd /länka först.", ephemeral=True)
            return
        partners = stats.duo_partners(account_id, stats.since_ts(period))
        strangers = stats.frequent_strangers(account_id)

        embed = discord.Embed(title=f"Samarbetsprotokoll: {target.display_name}, {PERIOD_TEXT[period]}", color=COLOR)
        if partners:
            lines = [f"<@{p['discord_id']}>: {record(p)}" for p in sorted(partners, key=lambda p: -winrate(p))]
            embed.add_field(name="Inom förbundet", value="\n".join(lines[:10]), inline=False)
            qualified = [p for p in partners if p["games"] >= stats.MIN_GAMES_RATE]
            best = max(qualified, key=winrate, default=None)
            worst = min(qualified, key=winrate, default=None)
            if best and winrate(worst) < winrate(best):
                embed.description = (
                    f"Mest framgångsrika samarbete: <@{best['discord_id']}> ({100 * winrate(best):.0f} %).\n"
                    f"Styrelsen rekommenderar att {target.mention} och <@{worst['discord_id']}> "
                    f"aldrig köar tillsammans igen ({100 * winrate(worst):.0f} %)."
                )
            elif len(qualified) == 1:
                embed.description = f"Endast ett samarbete har minst {stats.MIN_GAMES_RATE} matcher. Det får duga."
            elif qualified:
                embed.description = "Samtliga samarbeten presterar exakt lika. Styrelsen finner det misstänkt."
        else:
            embed.description = "Inga matcher tillsammans med andra medlemmar under perioden. Medlemmen verkar ensam."
        if strangers:
            lines = [f"{s['name'] or 'Okänd spelare'}: {record(s)}" for s in strangers]
            embed.add_field(name="Utanför förbundet (hela historiken)", value="\n".join(lines), inline=False)
        embed.set_footer(text=f"Bäst och sämst kräver minst {stats.MIN_GAMES_RATE} gemensamma matcher.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="stackar", description="Förbundets duos och trios: vilka bör köa ihop och vilka inte")
    @app_commands.describe(period="Tidsperiod", storlek="Duo, trio eller alla storlekar")
    async def stacks(
        self,
        interaction: discord.Interaction,
        period: Period = "totalt",
        storlek: Literal["duo", "trio", "alla"] = "alla",
    ):
        rows = stats.stacks(stats.since_ts(period), SIZES[storlek])
        if not rows:
            await interaction.response.send_message(
                "Inga medlemmar har spelat i samma lag under perioden. Förbundet är en samling enskilda tragedier."
            )
            return
        embed = discord.Embed(title=f"Stackregister: {PERIOD_TEXT[period]}", color=COLOR)

        def lines(group):
            return "\n".join(f"{stack_label(r['discord_ids'])}: {record(r)}" for r in group)

        qualified = [r for r in rows if r["games"] >= MIN_STACK_GAMES]
        if len(qualified) <= 6:
            # Få stackar: ett register räcker, annars står samma rader i tre fält.
            ranked = sorted(qualified, key=lambda r: (-winrate(r), -r["games"]))
            if ranked:
                embed.add_field(name="Register (högst vinstprocent först)", value=lines(ranked), inline=False)
            rest = [r for r in rows if r["games"] < MIN_STACK_GAMES]
            if rest:
                embed.add_field(name=f"Under {MIN_STACK_GAMES} matcher", value=lines(rest[:5]), inline=False)
        else:
            top, bottom = best_and_worst(rows, MIN_STACK_GAMES)
            embed.add_field(name="Mest spelade", value=lines(rows[:5]), inline=False)
            embed.add_field(name="Högst vinstprocent", value=lines(top), inline=False)
            embed.add_field(name="Lägst vinstprocent", value=lines(bottom), inline=False)
        cursed = min(rows, key=lambda r: r["streak"])
        if cursed["streak"] <= -3:
            name = STACK_NAMES.get(len(cursed["discord_ids"]), "Stacken")
            embed.description = (
                f"{name} {stack_label(cursed['discord_ids'])} har förlorat {-cursed['streak']} i rad. "
                "Styrelsen överväger tvångsupplösning."
            )
        else:
            blessed = max(rows, key=lambda r: r["streak"])
            if blessed["streak"] >= 3:
                name = STACK_NAMES.get(len(blessed["discord_ids"]), "Stacken")
                embed.description = (
                    f"{name} {stack_label(blessed['discord_ids'])} har vunnit {blessed['streak']} i rad. "
                    "Styrelsen utreder hur det gått till."
                )
        embed.set_footer(text=f"Bäst och sämst kräver minst {MIN_STACK_GAMES} matcher i exakt den sättningen.")
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(Social(bot))
