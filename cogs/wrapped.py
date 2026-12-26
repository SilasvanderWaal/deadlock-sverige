"""/wrapped: en medlems Deadlock-år i ett embed. Räkningen bor i wrapped.py, som hemsidan delar."""
import discord
from discord import app_commands
from discord.ext import commands

import stats
import wrapped
from config import settings
from embeds import hero_label

COLOR = 0xB8860B
FIRST_YEAR = 2024


def wrapped_url(year: int, account_id: int) -> str | None:
    """Länk till hemsidans version, bara för den som syns där."""
    if not settings.site_url or account_id not in stats.public_member_names():
        return None
    return f"{settings.site_url}/wrapped/{year}/{account_id}"


def wrapped_embed(name: str, r: dict, heroes: dict[int, str]) -> discord.Embed:
    games, wins = r["games"], r["wins"]
    hours = r["seconds"] // 3600
    embed = discord.Embed(
        title=f"Deadlock Wrapped {r['year']}: {name}"[:256], url=wrapped_url(r["year"], r["account_id"]), color=COLOR,
        description=f"Årets titel: **{r['title']['name']}**\n{r['title']['reason']}",
    )

    def add(label, value, inline=True):
        embed.add_field(name=label, value=value, inline=inline)

    def score(m):
        return f"{hero_label(heroes, m['hero_id'])}, {m['kills']}/{m['deaths']}/{m['assists']}, {wrapped.day(m['start_time'])}"

    add("Tid i matcher", f"{hours} timmar på {games} {'match' if games == 1 else 'matcher'}. Den tiden får ingen tillbaka.", False)
    add("Resultat", f"{wins} V, {games - wins} F ({100 * wins / games:.0f} %)")
    add("K/D/A", f"{r['kills']}/{r['deaths']}/{r['assists']}")
    if r["badge"]:
        add("Rank", stats.rank_label(r["badge"]))
    top = r["heroes"][0]
    add("Mest spelade hero", f"**{hero_label(heroes, top['hero_id'])}**: {top['games']} matcher, {100 * top['wins'] / top['games']:.0f} % winrate", False)
    if r["nemesis"]:
        n = r["nemesis"]
        add("Årets nemesis", f"**{hero_label(heroes, n['hero_id'])}** vann {n['wins']} av {n['games']} möten.", False)
    s = r["streaks"]
    if s["longest_loss"] >= 2:
        add("Längsta loss streak", f"{s['longest_loss']} i rad, {wrapped.day_span(s['loss_from'], s['loss_to'])}")
    if s["longest_win"] >= 2:
        add("Längsta win streak", f"{s['longest_win']} i rad")
    if r["worst"]:
        add("Värsta matchen", f"{score(r['worst'])}. Match {r['worst']['match_id']}, om någon vill gotta sig (`/match`).", False)
    if r["best"]:
        add("Bästa matchen", f"{score(r['best'])}. Det hände faktiskt.", False)
    if r["partner"]:
        p = r["partner"]
        add("Årets duo", f"<@{p['discord_id']}>: {p['games']} {'match' if p['games'] == 1 else 'matcher'} ihop, "
                         f"{100 * p['wins'] / p['games']:.0f} % winrate", False)
    embed.set_footer(text=("Året är inte slut än, så det kan bli värre. " if wrapped.is_ongoing(r["year"]) else "")
                     + "Street Brawl räknas inte.")
    return embed


class Wrapped(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="wrapped", description="Deadlock Wrapped: året i siffror, vare sig du vill eller inte")
    @app_commands.describe(medlem="Vems år du vill se (standard: ditt eget)", år="Vilket år (standard: det senaste)")
    async def show(self, interaction: discord.Interaction, medlem: discord.Member | None = None,
                   år: app_commands.Range[int, FIRST_YEAR, 2100] | None = None):
        target = medlem or interaction.user
        account_id = stats.get_account(target.id)
        if not account_id:
            await interaction.response.send_message(
                f"{target.display_name} har inte länkat något konto än. Kör `/länka` först.", ephemeral=True)
            return
        latest = wrapped.latest_year()
        year = år or latest
        if year > latest:
            await interaction.response.send_message(
                f"Deadlock Wrapped {year} släpps i december {year}. Du hinner förlora mycket till dess.", ephemeral=True)
            return
        r = wrapped.recap(account_id, year, public_only=False)
        if r is None:
            await interaction.response.send_message(
                f"{target.display_name} spelade inte en enda match {year}. Ett bra år, med andra ord.", ephemeral=True)
            return
        embed = wrapped_embed(target.display_name, r, await self.bot.api.hero_names())
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Wrapped(bot))
