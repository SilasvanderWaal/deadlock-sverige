"""Djupare statistik: /hero, /utmärkelser, /match och /spelare.

/spelare slår upp vem som helst (även motståndare) direkt mot API:et, med en timmes cache i player_cache.

/hero och /utmärkelser läser databasen. /match frågar API:et direkt (en enskild matchs fullständiga
data sparas inte), men resultatet cachas i API-klienten eftersom avslutade matcher inte ändras.
"""
import logging

import discord
from discord import app_commands
from discord.ext import commands

import stats
from cogs.leaderboard import PERIOD_TEXT, Period
from cogs.social import hero_lines
from deadlock_api import SteamBusy, rank_image_url
from embeds import hero_label

log = logging.getLogger(__name__)

COLOR = 0x8B0000


def awards_embed(period: str, title: str, describe: bool = False) -> discord.Embed | None:
    """Awards för en period (/utmärkelser och måndagens inlägg), eller None om ingen har tillräckligt med matcher.

    `describe` lägger en kort beskrivning överst i varje award (måndagens inlägg).
    """
    awards = stats.awards(period)
    if not awards:
        return None
    embed = discord.Embed(title=title, color=COLOR)
    for a in awards:
        rows = a["rows"]
        lines = [f"*{a['blurb']}*"] if describe and a["blurb"] else []
        lines.append(f"<@{rows[0]['discord_id']}>: **{big(rows[0]['value'], a['fmt'])}** ({rows[0]['matches']} matcher)")
        lines += [f"{i}. <@{r['discord_id']}>: {big(r['value'], a['fmt'])}" for i, r in enumerate(rows[1:3], start=2)]
        embed.add_field(name=a["title"], value="\n".join(lines), inline=True)
    updated = max(r["updated_at"] for a in awards for r in a["rows"])
    embed.add_field(name="\u200b", value=f"Uppdaterat <t:{updated}:R>.", inline=False)
    embed.set_footer(text=f"Snitt per match om inget annat anges. Minst {stats.MIN_GAMES_RATE} matcher krävs.")
    return embed
MAX_BUILDS = 4  # byggen i /match: fler medlemmar än så får inte plats snyggt


def big(v: float, fmt: str = "{:.0f}") -> str:
    """57360 -> '57.4k'. Mindre tal enligt `fmt`."""
    return f"{v / 1000:.1f}k" if abs(v) >= 1000 else fmt.format(v)


def kda(r: dict) -> str:
    g = max(r["games"], 1)
    return f"{r['kills'] / g:.1f}/{r['deaths'] / g:.1f}/{r['assists'] / g:.1f}"


def rate(r: dict) -> float:
    return r["wins"] / r["games"] if r["games"] else 0.0


def player_embed(s: dict, heroes: dict[int, str]) -> discord.Embed:
    """Ett spelaruppslag som embed. `s` från stats.player_summary med {account_id: discord_id} som medlemmar."""
    name = discord.utils.escape_markdown(s["name"] or "Okänd spelare")
    t = s["total"]
    embed = discord.Embed(title=name, description=f"Konto `{s['account_id']}`", color=COLOR)
    embed.add_field(name="Rank", value=stats.rank_label(s["badge"]))
    image = rank_image_url(s["badge"])
    if image:
        embed.set_thumbnail(url=image)
    if t["games"]:
        embed.add_field(name="Matcher", value=f"{t['games']} ({t['wins']} V / {t['games'] - t['wins']} F)")
        embed.add_field(name="Winrate", value=f"{100 * t['wins'] / t['games']:.0f} %")
        embed.add_field(name="K/D/A", value=f"{t['kills']}/{t['deaths']}/{t['assists']} (K/D {t['kills'] / max(t['deaths'], 1):.2f})")
        embed.add_field(name="Mains", value="\n".join(
            f"{hero_label(heroes, h['hero_id'])}: {h['games']} matcher, {100 * rate(h):.0f} %" for h in s["heroes"][:3]
        ), inline=False)
    else:
        embed.add_field(name="Matcher", value="Inga i API:et. Ett mysterium.")
    a = s["against"]
    if a["games"]:
        verdict = (" En riktig plåga." if a["games"] >= 3 and 3 * a["wins"] >= 2 * a["games"]
                   else " Ni har deras nummer." if a["games"] >= 3 and 3 * a["wins"] <= a["games"] else "")
        lines = [f"{a['games']} {'match' if a['games'] == 1 else 'matcher'}. {name} vann {a['wins']}, "
                 f"vi vann {a['games'] - a['wins']}.{verdict}"]
        # Våra vinster–förluster per person, sedan en rad per match (hur många av oss som än var med)
        lines.append(" · ".join(f"<@{v['member']}> {v['games'] - v['wins']}–{v['wins']}" for v in a["people"]))
        lines += [
            f"{'F' if g['won'] else 'V'} · {hero_label(heroes, g['hero_id'])} {g['kills']}/{g['deaths']}/{g['assists']} mot "
            + ", ".join(f"<@{u['member']}> ({hero_label(heroes, u['member_hero'])})" for u in g["us"])
            + f" · <t:{g['start_time']}:R>"
            for g in a["matches"][:5]
        ]
        embed.add_field(name="Mot oss", value="\n".join(lines)[:1024], inline=False)
    else:
        embed.add_field(name="Mot oss", value="Har aldrig spelat mot någon av oss.", inline=False)
    w = s["with"]
    if w["games"]:
        embed.add_field(name="Med oss", value=f"{w['games']} {'match' if w['games'] == 1 else 'matcher'} i samma lag, "
                        f"{w['wins']} {'vinst' if w['wins'] == 1 else 'vinster'}.", inline=False)
    embed.set_footer(text="Bara normala matcher (ranked och unranked). Uppdateras högst en gång i timmen.")
    return embed


def add_matchups(embed: discord.Embed, hero_id: int, heroes: dict[int, str], since: int,
                 account_id: int | None = None) -> bool:
    """Lägger till "Bäst mot" och "Sämst mot" (motståndarheroes) om det finns tillräckligt med möten."""
    us = {m["account_id"] for m in stats.all_members()}
    result = stats.hero_matchups(us, hero_id, since, account_id=account_id)
    if result["best"]:
        embed.add_field(name="Bäst mot", value=hero_lines(result["best"], heroes, True), inline=True)
    if result["worst"]:
        embed.add_field(name="Sämst mot", value=hero_lines(result["worst"], heroes, False), inline=True)
    return bool(result["best"] or result["worst"])


class Deep(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # --- /hero -------------------------------------------------------------------

    @app_commands.command(name="hero", description="Vem är bäst på en hero, eller vilka heroes någon spelar")
    @app_commands.describe(
        hjalte="Heron (utelämna för att se alla heroes för en person)",
        medlem="Vem (standard: du själv om ingen hero anges)",
        period="Tidsperiod",
    )
    @app_commands.rename(hjalte="hero")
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
            await interaction.response.send_message("Ingen hero med det namnet. Stavade du rätt?", ephemeral=True)
            return
        name = hero_label(heroes, hero_id)
        board = stats.hero_board(hero_id, since)
        if medlem:
            await self._member_on_hero(interaction, medlem, name, board, period, hero_id, heroes, since)
            return
        if not board:
            await interaction.response.send_message(f"Ingen har spelat {name} under perioden. Stackars {name}.")
            return
        embed = discord.Embed(title=f"{name}: {PERIOD_TEXT[period]}", color=COLOR)
        lead = board[0]
        lines = [f"Spelar mest {name}: <@{lead['discord_id']}> ({lead['games']} matcher)."]
        qualified = [r for r in board if r["games"] >= stats.MIN_GAMES_RATE]
        if len(qualified) >= 2:
            best = max(qualified, key=rate)
            lines.append(f"Högst winrate: <@{best['discord_id']}> ({100 * rate(best):.0f} %).")
        embed.description = "\n".join(lines)
        embed.add_field(
            name="Alla som spelat",
            value="\n".join(
                f"<@{r['discord_id']}>: {r['games']} matcher, {100 * rate(r):.0f} %, K/D/A {kda(r)}"
                for r in board[:15]
            ),
            inline=False,
        )
        add_matchups(embed, hero_id, heroes, since)
        embed.set_footer(text=f"K/D/A är snitt per match. Bäst och sämst mot från {stats.HERO_MATCHUP_MIN_GAMES} möten.")
        await interaction.response.send_message(embed=embed)

    async def _member_on_hero(self, interaction, member, name, board, period, hero_id, heroes, since):
        row = next((r for r in board if r["discord_id"] == member.id), None)
        if row is None:
            await interaction.response.send_message(f"{member.display_name} har inte spelat {name} under perioden.")
            return
        place = board.index(row) + 1
        embed = discord.Embed(title=f"{name}: {member.display_name}, {PERIOD_TEXT[period]}", color=COLOR)
        embed.add_field(name="Matcher", value=f"{row['games']} ({row['wins']} V / {row['games'] - row['wins']} F)")
        embed.add_field(name="Winrate", value=f"{100 * rate(row):.0f} %")
        embed.add_field(name="K/D/A per match", value=kda(row))
        embed.add_field(name="Senast spelad", value=f"<t:{row['last_played']}:R>")
        embed.add_field(name="Plats på servern", value=f"{place} av {len(board)} (efter antal matcher)")
        if add_matchups(embed, hero_id, heroes, since, stats.get_account(member.id)):
            embed.set_footer(text=f"Bäst och sämst mot från {stats.HERO_MATCHUP_MIN_GAMES} möten.")
        await interaction.response.send_message(embed=embed)

    async def _member_heroes(self, interaction, member, heroes, since, period):
        account_id = stats.get_account(member.id)
        if not account_id:
            await interaction.response.send_message(f"{member.display_name} har inte länkat något konto än. Kör /länka först.", ephemeral=True)
            return
        rows = stats.member_heroes(account_id, since)
        if not rows:
            await interaction.response.send_message(f"Inga matcher för {member.display_name} under perioden.")
            return
        embed = discord.Embed(title=f"Heroes: {member.display_name}, {PERIOD_TEXT[period]}", color=COLOR)
        embed.description = "\n".join(
            f"**{hero_label(heroes, r['hero_id'])}**: {r['games']} matcher, {100 * rate(r):.0f} %, K/D/A {kda(r)}"
            for r in rows[:15]
        )
        if len(rows) > 15:
            embed.set_footer(text=f"Plus {len(rows) - 15} heroes som testats och sedan lagts ner.")
        await interaction.response.send_message(embed=embed)

    @hero.autocomplete("hjalte")
    async def _hero_autocomplete(self, interaction: discord.Interaction, current: str):
        heroes = await self.bot.api.hero_names()
        current = current.lower()
        hits = sorted((name, hid) for hid, name in heroes.items() if current in name.lower())
        return [app_commands.Choice(name=name, value=str(hid)) for name, hid in hits[:25]]

    # --- /utmärkelser ------------------------------------------------------------

    @app_commands.command(name="utmärkelser", description="Awards: damage, farm, support och annat")
    @app_commands.describe(period="Tidsperiod")
    async def awards(self, interaction: discord.Interaction, period: Period = "månad"):
        embed = awards_embed(period, f"Awards: {PERIOD_TEXT[period]}")
        if embed is None:
            await interaction.response.send_message(
                f"Inga awards än. Antingen har boten inte räknat klart, eller så har ingen minst {stats.MIN_GAMES_RATE} matcher "
                "under perioden. Boten räknar om varje timme."
            )
            return
        await interaction.response.send_message(embed=embed)

    # --- /spelare ---------------------------------------------------------------

    @app_commands.command(name="spelare", description="Slå upp vem som helst: rank, heroes och hur det gått mot oss")
    @app_commands.describe(konto="Konto-ID, SteamID64, Steam-profillänk (även /id/...) eller Steam-namn")
    async def player(self, interaction: discord.Interaction, konto: str):
        await interaction.response.defer()
        try:
            account_id = await stats.resolve_account(self.bot.api, konto)
        except SteamBusy:
            await interaction.followup.send(
                "Steam vill inte slå upp fler länkar just nu. Vänta en stund, eller skriv Steam-namnet i stället "
                "för länken, så söker boten på det.",
                ephemeral=True,
            )
            return
        except Exception:
            log.exception("Steam-länken kunde inte lösas upp")
            await interaction.followup.send("Steam svarade inte när länken skulle slås upp. Försök igen om en stund.", ephemeral=True)
            return
        if account_id is None and stats.vanity_name(konto):
            await interaction.followup.send(
                "Hittade ingen Steam-profil för den länken. Kolla stavningen, eller använd en länk med siffror "
                "(steamcommunity.com/profiles/...).",
                ephemeral=True,
            )
            return
        if account_id is None:
            try:
                hits = await self.bot.api.search_players(konto.strip())
            except Exception:
                log.exception("Namnsökning till /spelare misslyckades")
                hits = []
            if len(hits) != 1:
                text = (
                    "Hittade ingen med det namnet. Testa med konto-ID, SteamID64 eller en profil-länk från Steam."
                    if not hits else
                    "Flera träffar. Kör `/spelare` igen med rätt konto-ID:\n" + "\n".join(
                        f"• **{discord.utils.escape_markdown(h['name'])}**: `{h['account_id']}` "
                        f"({h['matches_30d']} matcher senaste 30 dagarna)" for h in hits
                    )
                )
                await interaction.followup.send(text, ephemeral=True)
                return
            account_id = hits[0]["account_id"]
        try:
            data = await stats.fetch_player(self.bot.api, account_id)
        except Exception:
            log.exception("Spelaruppslag misslyckades för %s", account_id)
            await interaction.followup.send("API:et svarade inte. Försök igen om en stund.", ephemeral=True)
            return
        members = {r["account_id"]: r["discord_id"] for r in stats.all_members()}
        await interaction.followup.send(
            embed=player_embed(stats.player_summary(data, members), await self.bot.api.hero_names()),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    # --- /match ------------------------------------------------------------------

    @app_commands.command(name="match", description="En hel match: alla tolv spelare och våra builds")
    @app_commands.describe(match_id="Match-ID (standard: senaste matchen)", medlem="Vems senaste match (standard: du själv)")
    async def match(self, interaction: discord.Interaction, match_id: int | None = None, medlem: discord.Member | None = None):
        if match_id is None:
            target = medlem or interaction.user
            account_id = stats.get_account(target.id)
            match_id = stats.latest_match_id(account_id) if account_id else None
            if match_id is None:
                await interaction.response.send_message(
                    f"Hittade ingen match för {target.display_name}. Ange ett match-ID eller kör /länka.", ephemeral=True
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
        embed = discord.Embed(title=f"Match {match['match_id']}: {match['match_mode']}, {minutes}:{seconds:02d}", color=COLOR)
        ours = [p for p in match["players"] if p["account_id"] in members]
        teams = sorted({p["team"] for p in match["players"]}, key=lambda t: t != match["winning_team"])
        for team in teams:
            roster = sorted((p for p in match["players"] if p["team"] == team), key=lambda p: -p["net_worth"])
            label = "Vinnarna" if team == match["winning_team"] else "Förlorarna"
            embed.add_field(name=label, value="\n".join(line(p) for p in roster)[:1024], inline=False)

        everyone = match["players"]
        top_dmg = max(everyone, key=lambda p: p["player_damage"])
        most_deaths = max(everyone, key=lambda p: p["deaths"])
        notes = [
            f"Mest hero damage i matchen: {who(top_dmg)} ({big(top_dmg['player_damage'])}).",
            f"Flest deaths: {who(most_deaths)} ({most_deaths['deaths']}).",
        ]
        if not ours:
            notes.append("Ingen härifrån var med. Varför kollar du ens på den här matchen?")
        embed.description = "\n".join(notes)

        for p in ours[:MAX_BUILDS]:
            build = [items[i]["name"] for i in p["items"] if i in items]
            embed.add_field(
                name=f"Build: {hero_label(heroes, p['hero_id'])}",
                value=(f"{who(p)}\n" + (" · ".join(build) or "Inga items. Modigt."))[:1024],
                inline=False,
            )
        embed.set_footer(text="Builden visar items som inte sålts, i köpordning. Souls och hero damage är slutvärden.")
        return embed


async def setup(bot):
    await bot.add_cog(Deep(bot))
