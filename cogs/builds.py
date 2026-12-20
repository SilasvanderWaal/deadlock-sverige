"""Builds: medlemmarna gör ett build i byggaren på hemsidan och sparar det här, så att vi vet vem som gjorde vad.

Hemsidan har ingen inloggning (ägarens beslut 2026-12-13), så den sparar inget själv: byggaren lägger buildet i
länken, och /build-spara tar emot länken. Bara den som sparade ett build kan ta bort det.
"""
import logging
from urllib.parse import parse_qs, urlencode, urlsplit

import discord
from discord import app_commands
from discord.ext import commands

import stats
from config import settings
from embeds import hero_label

COLOR = 0xB8860B
LIST_LIMIT = 15
COUNTERS_LIMIT = 5   # fler än hemsidans tre: här finns plats, och man frågar om en enda fiende
RANK_CHOICES = [app_commands.Choice(name=label, value=key) for key, (label, _, _) in stats.RANK_BRACKETS.items()]

log = logging.getLogger(__name__)


def link_params(link: str) -> dict:
    """Parametrarna ur en build-länk (hela adressen eller bara delen efter ?)."""
    query = urlsplit(link.strip()).query if "?" in link else link.strip()
    return {k: v[-1] for k, v in parse_qs(query).items()}


def build_url(build_id: int) -> str | None:
    return f"{settings.site_url}/build/{build_id}" if settings.site_url else None


async def hero_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    names = sorted(h["name"] for h in stats.hero_catalog().values())
    return [app_commands.Choice(name=n, value=n) for n in names if current.lower() in n.lower()][:25]


def find_hero(name: str) -> int | None:
    slug = stats.hero_slug(name)
    return next((hid for hid, h in stats.hero_catalog().items() if stats.hero_slug(h["name"]) == slug), None)


def helper_url(hero: str, enemy: str, bracket: str) -> str | None:
    if not settings.site_url:
        return None
    query = {"du": stats.hero_slug(hero), "fiende": stats.hero_slug(enemy)} | ({"rank": bracket} if bracket != "alla" else {})
    return f"{settings.site_url}/matchhjalp?{urlencode(query)}"


def counters_text(found: list[dict], items: dict[int, dict], enemy: str) -> str:
    """En rad per item: namn, hur mycket bättre det går mot fienden, och underlaget."""
    lines = []
    for i, it in enumerate(found, start=1):
        name = discord.utils.escape_markdown(items[it["item_id"]]["name"])
        matches = f"{it['matches']:,}".replace(",", " ")
        lines.append(f"{i}. **{name}** +{100 * it['lift']:.0f} pp · {100 * it['winrate']:.0f} % mot {enemy}, "
                     f"väntat {100 * it['base']:.0f} % · {matches} matcher")
    return "\n".join(lines)


class Builds(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="build-spara", description="Spara ett build från byggaren på hemsidan")
    @app_commands.describe(länk="Länken från byggaren på hemsidan (Builds → Gör ett eget)",
                           namn="Namn på buildet (standard: namnet i länken)")
    async def save(self, interaction: discord.Interaction, länk: str, namn: str | None = None):
        params = link_params(länk)
        if namn:
            params["namn"] = namn
        try:
            build = stats.parse_build(params, stats.hero_catalog(), stats.item_catalog())
            build_id = stats.save_build(interaction.user.id, build)
        except stats.BuildError as e:
            await interaction.response.send_message(str(e), ephemeral=True)
            return
        heroes = await self.bot.api.hero_names()
        count = sum(len(ids) for ids in build["phases"].values())
        url = build_url(build_id)
        text = (f"Sparat: **{discord.utils.escape_markdown(build['name'])}** för {hero_label(heroes, build['hero_id'])}, "
                f"{count} items (nummer {build_id}).")
        await interaction.response.send_message(text + (f"\n{url}" if url else ""))

    @app_commands.command(name="builds", description="Sparade builds, för en hero eller av en medlem")
    @app_commands.describe(hero="Bara builds för den här heroen", medlem="Bara builds som den här personen sparat")
    @app_commands.autocomplete(hero=hero_autocomplete)
    async def list_builds(self, interaction: discord.Interaction, hero: str | None = None,
                          medlem: discord.Member | None = None):
        hero_id = None
        if hero:
            hero_id = next((hid for hid, h in stats.hero_catalog().items()
                            if stats.hero_slug(h["name"]) == stats.hero_slug(hero)), None)
            if hero_id is None:
                await interaction.response.send_message(f"Ingen hero heter {hero}.", ephemeral=True)
                return
        builds = stats.saved_builds(hero_id, medlem.id if medlem else None)
        if not builds:
            await interaction.response.send_message(
                "Inga sparade builds här än. Gör ett i byggaren på hemsidan och spara det med /build-spara.")
            return
        heroes = await self.bot.api.hero_names()
        lines = []
        for b in builds[:LIST_LIMIT]:
            url = build_url(b["id"])
            name = discord.utils.escape_markdown(b["name"])
            title = f"[{name}]({url})" if url else f"**{name}**"
            count = sum(len(ids) for ids in b["phases"].values())
            lines.append(f"`{b['id']}` {title} · {hero_label(heroes, b['hero_id'])} · {count} items · "
                         f"<@{b['discord_id']}> <t:{b['created_at']}:R>")
        if len(builds) > LIST_LIMIT:
            lines.append(f"… och {len(builds) - LIST_LIMIT} till.")
        embed = discord.Embed(title="Sparade builds", description="\n".join(lines)[:4000], color=COLOR)
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="counters", description="Items som går bättre än vanligt mot en viss fiende")
    @app_commands.describe(hero="Heroen du spelar", fiende="Heroen du vill counter", rank="Rankspann (standard: alla)")
    @app_commands.autocomplete(hero=hero_autocomplete, fiende=hero_autocomplete)
    @app_commands.choices(rank=RANK_CHOICES)
    async def counters(self, interaction: discord.Interaction, hero: str, fiende: str,
                       rank: app_commands.Choice[str] | None = None):
        me, enemy = find_hero(hero), find_hero(fiende)
        missing = hero if me is None else fiende if enemy is None else None
        if missing:
            await interaction.response.send_message(f"Ingen hero heter {missing}.", ephemeral=True)
            return
        bracket = rank.value if rank else "alla"
        await interaction.response.defer()
        try:
            general = stats.cached_item_stats(me, bracket) or await stats.fetch_item_stats(self.bot.api, me, bracket)
            matchup = await stats.matchup_item_stats(self.bot.api, me, bracket)
        except Exception:
            log.exception("Counters misslyckades för %s mot %s", me, enemy)
            await interaction.followup.send("Deadlock API svarar inte just nu. Försök igen om en stund.")
            return
        items = stats.item_catalog()
        found = stats.counter_items(general, matchup, [enemy], items, limit=COUNTERS_LIMIT)
        heroes = stats.hero_catalog()
        mine, theirs = heroes[me]["name"], heroes[enemy]["name"]
        label = stats.RANK_BRACKETS[bracket][0]
        if found:
            text = counters_text(found[0]["items"], items, theirs)
        else:
            text = (f"Inget item sticker ut för {mine} mot {theirs} ({label}). Antingen finns det för lite data, "
                    f"eller så är det bara att spela bättre. Vi vet vilket det brukar vara.")
        embed = discord.Embed(title=f"Counters mot {theirs} som {mine}", description=text, color=COLOR,
                              url=helper_url(mine, theirs, bracket))
        embed.set_footer(text=f"{label}. Jämfört med itemets egen winrate i alla {mine}-matcher, justerat för hur {mine} brukar gå "
                              f"mot {theirs}, i procentenheter. "
                              f"Statistik, inte facit.")
        image = heroes[enemy].get("image")
        if image:
            embed.set_thumbnail(url=image)
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="build-ta-bort", description="Ta bort ett build du sparat")
    @app_commands.describe(nummer="Buildets nummer (står i /builds)")
    async def delete(self, interaction: discord.Interaction, nummer: int):
        if stats.delete_build(nummer, interaction.user.id):
            await interaction.response.send_message(f"Build {nummer} är borttaget. Ingen kommer att sakna det.",
                                                    ephemeral=True)
        else:
            await interaction.response.send_message(
                f"Du har inget build med nummer {nummer}. Andras builds får du inte ta bort, hur dåliga de än är.",
                ephemeral=True)


async def setup(bot):
    await bot.add_cog(Builds(bot))
