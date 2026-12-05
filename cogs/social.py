"""Socialt: /lagkamrater, /duos och /nemesis. Läser bara från databasen."""
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

import stats
from cogs.leaderboard import PERIOD_TEXT, Period

COLOR = 0x8B0000
MIN_STACK_GAMES = 3  # stackar spelar mer sällan än enskilda medlemmar: lägre gräns än MIN_GAMES_RATE
STACK_NAMES = {2: "Duon", 3: "Trion", 4: "Kvartetten", 5: "Kvintetten", 6: "Sextetten"}
SIZES = {"duo": 2, "trio": 3, "alla": None}


def winrate(r: dict) -> float:
    return r["wins"] / r["games"] if r["games"] else 0.0


def record(r: dict) -> str:
    return f"{r['games']} matcher, {100 * winrate(r):.0f} % winrate"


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

    @app_commands.command(name="lagkamrater", description="Vem vinner du med, och vem borde du sluta köa med?")
    @app_commands.describe(medlem="Vems lagkamrater du vill se", period="Tidsperiod")
    async def teammates(
        self, interaction: discord.Interaction, medlem: discord.Member | None = None, period: Period = "totalt"
    ):
        target = medlem or interaction.user
        account_id = stats.get_account(target.id)
        if not account_id:
            await interaction.response.send_message(f"{target.display_name} har inte länkat något konto än. Kör /länka först.", ephemeral=True)
            return
        partners = stats.duo_partners(account_id, stats.since_ts(period))
        strangers = stats.frequent_strangers(account_id)

        embed = discord.Embed(title=f"Lagkamrater: {target.display_name}, {PERIOD_TEXT[period]}", color=COLOR)
        if partners:
            lines = [f"<@{p['discord_id']}>: {record(p)}" for p in sorted(partners, key=lambda p: -winrate(p))]
            embed.add_field(name="Från servern", value="\n".join(lines[:10]), inline=False)
            qualified = [p for p in partners if p["games"] >= stats.MIN_GAMES_RATE]
            best = max(qualified, key=winrate, default=None)
            worst = min(qualified, key=winrate, default=None)
            if best and winrate(worst) < winrate(best):
                embed.description = (
                    f"Bästa duo: <@{best['discord_id']}> ({100 * winrate(best):.0f} %).\n"
                    f"{target.mention} och <@{worst['discord_id']}> borde nog aldrig köa ihop igen "
                    f"({100 * winrate(worst):.0f} %). För allas skull."
                )
            elif len(qualified) == 1:
                embed.description = f"Bara en lagkamrat har minst {stats.MIN_GAMES_RATE} matcher ihop. Det får duga."
            elif qualified:
                embed.description = "Exakt samma winrate med alla. Det är nästan imponerande."
        else:
            embed.description = "Inga matcher med någon från servern under perioden. Solo queue, ensamt och mörkt."
        if strangers:
            lines = [f"{s['name'] or 'Okänd spelare'}: {record(s)}" for s in strangers]
            embed.add_field(name="Utanför servern (all time)", value="\n".join(lines), inline=False)
        embed.set_footer(text=f"Bäst och sämst kräver minst {stats.MIN_GAMES_RATE} gemensamma matcher.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="nemesis", description="Motståndarna som äger oss, och de vi äger")
    @app_commands.describe(medlem="Bara en medlems matcher (standard: alla)", period="Tidsperiod")
    async def nemesis(
        self, interaction: discord.Interaction, medlem: discord.Member | None = None, period: Period = "totalt"
    ):
        us = {m["account_id"] for m in stats.all_members()}
        account_id = None
        if medlem:
            account_id = stats.get_account(medlem.id)
            if not account_id:
                await interaction.response.send_message(f"{medlem.display_name} har inte länkat något konto än.", ephemeral=True)
                return
        since = stats.since_ts(period)
        result = stats.nemeses(us, since, account_id=account_id)
        hero_result = stats.hero_nemeses(us, since, account_id=account_id)
        who = medlem.display_name if medlem else "servern"
        embed = discord.Embed(title=f"Nemesis: {who}, {PERIOD_TEXT[period]}", color=COLOR)
        heroes = await self.bot.api.hero_names()
        if hero_result["nemesis"]:
            embed.add_field(name="Heroes som äger oss", value=hero_lines(hero_result["nemesis"], heroes, True), inline=True)
        if hero_result["victims"]:
            embed.add_field(name="Heroes vi äger", value=hero_lines(hero_result["victims"], heroes, False), inline=True)
        if result["nemesis"]:
            embed.add_field(name="Spelare som äger oss", value=nemesis_lines(result["nemesis"], heroes, True), inline=False)
        if result["victims"]:
            embed.add_field(name="Favoritoffer", value=nemesis_lines(result["victims"], heroes, False), inline=False)
        if not embed.fields:
            embed.description = "För få matcher än. Spela mer, förlora mindre, i den ordningen."
        elif not result["nemesis"] and not result["victims"]:
            embed.description = (f"Ingen enskild spelare har mött er {stats.NEMESIS_MIN_GAMES} gånger med ett tydligt resultat. "
                                 "Matchmakingen är stor, och de glömmer er lika snabbt som ni glömmer förlusterna.")
        embed.set_footer(text=f"Heroes från {stats.HERO_NEMESIS_MIN_GAMES} möten, spelare från {stats.NEMESIS_MIN_GAMES}. "
                              f"{result['met']} olika motståndare. Slå upp någon med /spelare.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="duos", description="Våra duos och trios: vilka borde köa ihop och vilka inte")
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
                "Ingen har spelat i samma lag under perioden. Alla lider var för sig."
            )
            return
        embed = discord.Embed(title=f"Duos och trios: {PERIOD_TEXT[period]}", color=COLOR)

        def lines(group):
            return "\n".join(f"{stack_label(r['discord_ids'])}: {record(r)}" for r in group)

        qualified = [r for r in rows if r["games"] >= MIN_STACK_GAMES]
        if len(qualified) <= 6:
            # Få grupper: en lista räcker, annars står samma rader i tre fält.
            ranked = sorted(qualified, key=lambda r: (-winrate(r), -r["games"]))
            if ranked:
                embed.add_field(name="Högst winrate först", value=lines(ranked), inline=False)
            rest = [r for r in rows if r["games"] < MIN_STACK_GAMES]
            if rest:
                embed.add_field(name=f"Under {MIN_STACK_GAMES} matcher", value=lines(rest[:5]), inline=False)
        else:
            top, bottom = best_and_worst(rows, MIN_STACK_GAMES)
            embed.add_field(name="Mest spelade", value=lines(rows[:5]), inline=False)
            embed.add_field(name="Högst winrate", value=lines(top), inline=False)
            embed.add_field(name="Lägst winrate", value=lines(bottom), inline=False)
        cursed = min(rows, key=lambda r: r["streak"])
        if cursed["streak"] <= -3:
            name = STACK_NAMES.get(len(cursed["discord_ids"]), "Gänget")
            embed.description = (
                f"{name} {stack_label(cursed['discord_ids'])} har förlorat {-cursed['streak']} i rad. "
                "Kanske dags att testa solo queue ett tag."
            )
        else:
            blessed = max(rows, key=lambda r: r["streak"])
            if blessed["streak"] >= 3:
                name = STACK_NAMES.get(len(blessed["discord_ids"]), "Gänget")
                embed.description = (
                    f"{name} {stack_label(blessed['discord_ids'])} har vunnit {blessed['streak']} i rad. "
                    "Ingen vet hur. Rör ingenting."
                )
        embed.set_footer(text=f"Bäst och sämst kräver minst {MIN_STACK_GAMES} matcher med exakt de personerna.")
        await interaction.response.send_message(embed=embed)


def hero_lines(rows: list[dict], heroes: dict[int, str], theirs: bool) -> str:
    """En rad per hero: andel vunna (theirs) eller förlorade, som `wins`/`losses` står i raderna."""
    out = []
    for r in rows:
        n = r["wins"] if theirs else r["losses"]
        name = heroes.get(r["hero_id"], f"Hero #{r['hero_id']}")
        out.append(f"**{name}** {round(100 * n / r['games'])} % ({n}/{r['games']})")
    return "\n".join(out)


def nemesis_lines(rows: list[dict], heroes: dict[int, str], theirs: bool) -> str:
    """En rad per motståndare: namn, resultat från vårt håll och deras vanligaste hero mot oss."""
    lines = []
    for r in rows:
        name = discord.utils.escape_markdown(r["name"] or f"Konto {r['account_id']}")
        hero = heroes.get(r["heroes"][0]) if r["heroes"] else None
        score = f"vann {r['wins']} av {r['games']}" if theirs else f"förlorade {r['losses']} av {r['games']}"
        lines.append(f"**{name}** {score}" + (f", oftast som {hero}" if hero else ""))
    return "\n".join(lines)


async def setup(bot):
    await bot.add_cog(Social(bot))
