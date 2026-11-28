"""Djupare statistik: /hjälte, /utmärkelser och /match.

/hjälte och /utmärkelser läser databasen. /match frågar API:et direkt (en enskild matchs fullständiga
data sparas inte), men resultatet cachas i API-klienten eftersom avslutade matcher inte ändras.
"""
import logging

import discord
from discord import app_commands
from discord.ext import commands

import stats
from cogs.leaderboard import PERIOD_TEXT, Period
from embeds import hero_label

log = logging.getLogger(__name__)

COLOR = 0x8B0000
MAX_BUILDS = 4  # byggen i /match: fler medlemmar än så får inte plats snyggt


def big(v: float, fmt: str = "{:.0f}") -> str:
    """57360 -> '57.4k'. Mindre tal enligt `fmt`."""
    return f"{v / 1000:.1f}k" if abs(v) >= 1000 else fmt.format(v)


def kda(r: dict) -> str:
    g = max(r["games"], 1)
    return f"{r['kills'] / g:.1f}/{r['deaths'] / g:.1f}/{r['assists'] / g:.1f}"


def rate(r: dict) -> float:
    return r["wins"] / r["games"] if r["games"] else 0.0


class Deep(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # --- /hjälte -----------------------------------------------------------------

    @app_commands.command(name="hjälte", description="Hjältestatistik: vem i förbundet är bäst på en hjälte, eller en medlems hjältar")
    @app_commands.describe(
        hjalte="Hjälten (utelämna för att se en medlems alla hjältar)",
        medlem="Medlemmen (standard: du själv när ingen hjälte anges)",
        period="Tidsperiod",
    )
    @app_commands.rename(hjalte="hjälte")
    async def hero(
        self,
        interaction: discord.Interaction,
        hjalte: str | None = None,
        medlem: discord.Member | None = None,
        period: Period = "totalt",
    ):
        heroes = await self.bot.api.hero_names()
        since = stats.since_ts(period)
        if hjalte is None:
            await self._member_heroes(interaction, medlem or interaction.user, heroes, since, period)
            return
        hero_id = int(hjalte) if hjalte.isdigit() else next(
            (hid for hid, name in heroes.items() if name.lower() == hjalte.lower()), None
        )
        if hero_id is None:
            await interaction.response.send_message("Förbundet känner inte till någon sådan hjälte.", ephemeral=True)
            return
        name = hero_label(heroes, hero_id)
        board = stats.hero_board(hero_id, since)
        if medlem:
            await self._member_on_hero(interaction, medlem, name, board, period)
            return
        if not board:
            await interaction.response.send_message(f"Ingen medlem har spelat {name} under perioden. Hjälten är herrelös.")
            return
        embed = discord.Embed(title=f"Hjälteregister: {name}, {PERIOD_TEXT[period]}", color=COLOR)
        lead = board[0]
        lines = [f"Förbundets ansvarige för {name}: <@{lead['discord_id']}> ({lead['games']} matcher)."]
        qualified = [r for r in board if r["games"] >= stats.MIN_GAMES_RATE]
        if len(qualified) >= 2:
            best = max(qualified, key=rate)
            lines.append(f"Högst vinstprocent: <@{best['discord_id']}> ({100 * rate(best):.0f} %).")
        embed.description = "\n".join(lines)
        embed.add_field(
            name="Samtliga utövare",
            value="\n".join(
                f"<@{r['discord_id']}>: {r['games']} matcher, {100 * rate(r):.0f} %, K/D/A {kda(r)}"
                for r in board[:15]
            ),
            inline=False,
        )
        embed.set_footer(text="K/D/A är snitt per match.")
        await interaction.response.send_message(embed=embed)

    async def _member_on_hero(self, interaction, member, name, board, period):
        row = next((r for r in board if r["discord_id"] == member.id), None)
        if row is None:
            await interaction.response.send_message(f"{member.display_name} har inte spelat {name} under perioden.")
            return
        place = board.index(row) + 1
        embed = discord.Embed(title=f"{name}: {member.display_name}, {PERIOD_TEXT[period]}", color=COLOR)
        embed.add_field(name="Matcher", value=f"{row['games']} ({row['wins']} V / {row['games'] - row['wins']} F)")
        embed.add_field(name="Vinstprocent", value=f"{100 * rate(row):.0f} %")
        embed.add_field(name="K/D/A per match", value=kda(row))
        embed.add_field(name="Senast spelad", value=f"<t:{row['last_played']}:R>")
        embed.add_field(name="Plats i förbundet", value=f"{place} av {len(board)} (efter antal matcher)")
        await interaction.response.send_message(embed=embed)

    async def _member_heroes(self, interaction, member, heroes, since, period):
        account_id = stats.get_account(member.id)
        if not account_id:
            await interaction.response.send_message(f"{member.display_name} saknar akt. Använd /länka först.", ephemeral=True)
            return
        rows = stats.member_heroes(account_id, since)
        if not rows:
            await interaction.response.send_message(f"Inga matcher för {member.display_name} under perioden.")
            return
        embed = discord.Embed(title=f"Hjältar: {member.display_name}, {PERIOD_TEXT[period]}", color=COLOR)
        embed.description = "\n".join(
            f"**{hero_label(heroes, r['hero_id'])}**: {r['games']} matcher, {100 * rate(r):.0f} %, K/D/A {kda(r)}"
            for r in rows[:15]
        )
        if len(rows) > 15:
            embed.set_footer(text=f"Ytterligare {len(rows) - 15} hjältar har prövats och övergivits.")
        await interaction.response.send_message(embed=embed)

    @hero.autocomplete("hjalte")
    async def _hero_autocomplete(self, interaction: discord.Interaction, current: str):
        heroes = await self.bot.api.hero_names()
        current = current.lower()
        hits = sorted((name, hid) for hid, name in heroes.items() if current in name.lower())
        return [app_commands.Choice(name=name, value=str(hid)) for name, hid in hits[:25]]

    # --- /utmärkelser ------------------------------------------------------------

    @app_commands.command(name="utmärkelser", description="Förbundets utmärkelser: skada, farm, support och annat")
    @app_commands.describe(period="Tidsperiod")
    async def awards(self, interaction: discord.Interaction, period: Period = "månad"):
        awards = stats.awards(period)
        if not awards:
            await interaction.response.send_message(
                f"Utmärkelserna har inte sammanställts än, eller så har ingen minst {stats.MIN_GAMES_RATE} matcher "
                "under perioden. Styrelsen sammanträder varje timme."
            )
            return
        embed = discord.Embed(title=f"Utmärkelser: {PERIOD_TEXT[period]}", color=COLOR)
        for a in awards:
            rows = a["rows"]
            lines = [f"<@{rows[0]['discord_id']}>: **{big(rows[0]['value'], a['fmt'])}** ({rows[0]['matches']} matcher)"]
            lines += [f"{i}. <@{r['discord_id']}>: {big(r['value'], a['fmt'])}" for i, r in enumerate(rows[1:3], start=2)]
            embed.add_field(name=a["title"], value="\n".join(lines), inline=True)
        updated = max(r["updated_at"] for a in awards for r in a["rows"])
        embed.add_field(name="​", value=f"Sammanställt <t:{updated}:R>.", inline=False)
        embed.set_footer(text=f"Snitt per match om inget annat anges. Minst {stats.MIN_GAMES_RATE} matcher krävs.")
        await interaction.response.send_message(embed=embed)

    # --- /match ------------------------------------------------------------------

    @app_commands.command(name="match", description="Matchprotokoll: alla tolv spelare och medlemmarnas bygge")
    @app_commands.describe(match_id="Match-ID (standard: medlemmens senaste match)", medlem="Medlemmen (standard: du själv)")
    async def match(self, interaction: discord.Interaction, match_id: int | None = None, medlem: discord.Member | None = None):
        if match_id is None:
            target = medlem or interaction.user
            account_id = stats.get_account(target.id)
            match_id = stats.latest_match_id(account_id) if account_id else None
            if match_id is None:
                await interaction.response.send_message(
                    f"Ingen match i arkivet för {target.display_name}. Ange ett match-ID eller använd /länka.", ephemeral=True
                )
                return
        await interaction.response.defer()
        try:
            match = await self.bot.api.match_full(match_id)
        except Exception:
            log.exception("Matchuppslag misslyckades")
            match = None
        if not match or not match["players"]:
            await interaction.followup.send(
                f"API:et har inga uppgifter om match {match_id}. Nyss spelade matcher kan dröja en stund.", ephemeral=True
            )
            return
        await interaction.followup.send(embed=await self._match_embed(match))

    async def _match_embed(self, match: dict) -> discord.Embed:
        heroes = await self.bot.api.hero_names()
        items = await self.bot.api.item_names()
        members = {r["account_id"]: r["discord_id"] for r in stats.all_members()}
        strangers = [p["account_id"] for p in match["players"] if p["account_id"] not in members]
        try:
            names = await self.bot.api.steam_names(strangers)
        except Exception:
            log.exception("Steam-namn till /match misslyckades")
            names = {}

        def who(p):
            if p["account_id"] in members:
                return f"<@{members[p['account_id']]}>"
            return discord.utils.escape_markdown((names.get(p["account_id"]) or "Okänd")[:16])

        def line(p):
            return (
                f"**{hero_label(heroes, p['hero_id'])}** {who(p)}: {p['kills']}/{p['deaths']}/{p['assists']}, "
                f"{big(p['net_worth'])} souls, {big(p['player_damage'])} hero damage"
            )

        minutes, seconds = divmod(match["duration_s"], 60)
        embed = discord.Embed(title=f"Matchprotokoll {match['match_id']}: {match['match_mode']}, {minutes}:{seconds:02d}", color=COLOR)
        ours = [p for p in match["players"] if p["account_id"] in members]
        teams = sorted({p["team"] for p in match["players"]}, key=lambda t: t != match["winning_team"])
        for team in teams:
            roster = sorted((p for p in match["players"] if p["team"] == team), key=lambda p: -p["net_worth"])
            label = "Vinnande lag" if team == match["winning_team"] else "Förlorande lag"
            embed.add_field(name=label, value="\n".join(line(p) for p in roster)[:1024], inline=False)

        everyone = match["players"]
        top_dmg = max(everyone, key=lambda p: p["player_damage"])
        most_deaths = max(everyone, key=lambda p: p["deaths"])
        notes = [
            f"Mest hero damage i matchen: {who(top_dmg)} ({big(top_dmg['player_damage'])}).",
            f"Flest deaths: {who(most_deaths)} ({most_deaths['deaths']}).",
        ]
        if not ours:
            notes.append("Ingen förbundsmedlem deltog. Styrelsen granskar matchen av ren nyfikenhet.")
        embed.description = "\n".join(notes)

        for p in ours[:MAX_BUILDS]:
            build = [items[i]["name"] for i in p["items"] if i in items]
            embed.add_field(
                name=f"Bygge: {hero_label(heroes, p['hero_id'])}",
                value=(f"{who(p)}\n" + (" · ".join(build) or "Inga items registrerade."))[:1024],
                inline=False,
            )
        embed.set_footer(text="Bygget visar items som inte sålts, i köpordning. Souls och hero damage är slutvärden.")
        return embed


async def setup(bot):
    await bot.add_cog(Deep(bot))
