"""Prisbevakning av gaming-prylar: /bevaka, DM med knappar, pollning och /bevaka-admin.

Logiken bor i pricewatch/ (utan discord). Här finns kommandon, modalen, DM:en och de två bakgrundsjobben:
marknadsplatser (Blocket, Tradera) var PRICEWATCH_MARKET_MINUTES och produktsidor var PRICEWATCH_PRODUCT_MINUTES.
Knapparna i DM:en är DynamicItem med id i custom_id, så de fungerar även efter en omstart.
"""
from __future__ import annotations

import logging
import random
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config import settings
from pricewatch import store
from pricewatch.categories import CATEGORIES, LOCATIONS, SHOPS, shop_for
from pricewatch.deals import fmt
from pricewatch.engine import Alert, Engine, Sources, mark_sent, plan_marketplaces, plan_products, validate_url
from pricewatch.fetchers.product_page import source_name
from pricewatch.models import Watch
from pricewatch.parsing import (
    ParseError, format_targets, format_terms, parse_queries, parse_targets, parse_terms, parse_urls,
)

log = logging.getLogger(__name__)

COLOR = 0xD4A017
ALL_SWEDEN = "ALLA"  # ortsvalet för hela Sverige

# En slumpad rad i varje DM. Torrt, gärna mörkt; skämten riktas mot prylar, pengar och spel, aldrig mot folk.
DEADPAN = (
    "Säljaren verkar ärlig. Det är ingen garanti.",
    "Din K/D blir inte bättre av det här. Köp ändå.",
    "Billigare än två rundor öl på krogen. Ungefär.",
    "Statistiskt sett kommer du att feeda med den här också.",
    "Fler FPS, samma beslut.",
    "Priset är rimligt. Din motivering behöver inte vara det.",
    "Ingen garanti, ingen retur, ingen förlåtelse.",
    "Säljaren skriver \"fungerar perfekt\". Det skrev du också om din lane-fas.",
    "Köp nu, ångra efter nästa loss streak.",
    "Det här är inget build-råd. Men det är ett köp-råd.",
    "Ditt bankkonto respawnar. Långsamt.",
    "Den kommer inte att carry dig. Inget kommer att carry dig.",
    "Begagnat betyder att någon annan redan har tiltat med den.",
    "Snabbare än din rotation till mid boss.",
    "Om någon frågar var det på rea. Det var det faktiskt.",
    "Patch notes för din ekonomi: nerfad.",
    "Köp först, tänk sen. Som i varje teamfight.",
    "Fyndet är verkligt. Skillnaden i winrate är det inte.",
)


def location_label(location: str | None) -> str:
    return LOCATIONS.get(location or "", "Hela Sverige")


def source_label(source: str) -> str:
    if source in ("blocket", "tradera"):
        return source.capitalize()
    for host, info in SHOPS.items():
        if host.split(".")[0] == source:
            return info.get("name", source)
    return source


def targets_text(w: Watch) -> str:
    parts = []
    if w.max_price_used is not None:
        parts.append(f"begagnat {fmt(w.max_price_used)}")
    if w.max_price_new is not None:
        parts.append(f"nytt {fmt(w.max_price_new)}")
    return ", ".join(parts) or f"inget, bara {w.below_median_pct:.0f} % under medianen eller lägsta nypris"


def deal_embed(alert: Alert, line: str | None = None) -> discord.Embed:
    l = alert.listing
    price = fmt(l.price) + (" (nästa bud)" if l.auction else "")
    embed = discord.Embed(title=(l.title or "Utan rubrik")[:256], url=l.url, color=COLOR)
    embed.add_field(name="Pris", value=price, inline=True)
    embed.add_field(name="Källa", value=source_label(l.source) + (" (nytt)" if l.condition == "new" else ""), inline=True)
    if l.location:
        embed.add_field(name="Ort", value=l.location[:100], inline=True)
    if l.auction and l.ends_at:
        embed.add_field(name="Slutar", value=f"<t:{int(l.ends_at.timestamp())}:R>", inline=True)
    embed.add_field(name="Varför", value=alert.deals[0].reason[:1024], inline=False)
    names = ", ".join(f"#{d.watch.id} {d.watch.name}" for d in alert.deals)
    embed.add_field(name="Bevakning" if len(alert.deals) == 1 else "Bevakningar", value=names[:1024], inline=False)
    embed.set_footer(text=line or random.choice(DEADPAN))
    return embed


# --- knappar i DM:et (överlever omstarter) ----------------------------------------------------

class ShareButton(discord.ui.DynamicItem[discord.ui.Button], template=r"pw:share:(?P<listing>\d+)"):
    def __init__(self, listing_id: int):
        super().__init__(discord.ui.Button(
            label="Dela i #fynd", emoji="🔥", style=discord.ButtonStyle.primary, custom_id=f"pw:share:{listing_id}"))
        self.listing_id = listing_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["listing"]))

    async def callback(self, interaction: discord.Interaction):
        listing = store.listing_by_id(self.listing_id)
        if not listing or not settings.deals_channel_id:
            await interaction.response.send_message("Det går inte att dela just nu.", ephemeral=True)
            return
        if not store.mark_shared(interaction.user.id, listing["key"]):
            await interaction.response.send_message("Du har redan delat den. En gång räcker.", ephemeral=True)
            return
        channel = interaction.client.get_channel(settings.deals_channel_id)
        try:
            channel = channel or await interaction.client.fetch_channel(settings.deals_channel_id)
            embed = discord.Embed(title=listing["title"][:256], url=listing["url"], color=COLOR)
            price = fmt(listing["last_price"]) if listing["last_price"] is not None else "okänt"
            embed.add_field(name="Pris", value=price + (" (nästa bud)" if listing["auction"] else ""), inline=True)
            embed.add_field(name="Källa", value=source_label(listing["source"]), inline=True)
            if listing["location"]:
                embed.add_field(name="Ort", value=listing["location"][:100], inline=True)
            embed.set_footer(text=random.choice(DEADPAN))
            await channel.send(
                f"Fynd från <@{interaction.user.id}>", embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.exception("Prisbevakning: kunde inte dela i #fynd")
            await interaction.response.send_message("Kanalen för fynd svarade inte. Försök igen senare.", ephemeral=True)
            return
        await interaction.response.send_message(f"Delat i <#{settings.deals_channel_id}>.", ephemeral=True)


class MuteButton(discord.ui.DynamicItem[discord.ui.Button], template=r"pw:mute:(?P<listing>\d+)"):
    def __init__(self, listing_id: int):
        super().__init__(discord.ui.Button(
            label="Inte intresserad", style=discord.ButtonStyle.secondary, custom_id=f"pw:mute:{listing_id}"))
        self.listing_id = listing_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["listing"]))

    async def callback(self, interaction: discord.Interaction):
        listing = store.listing_by_id(self.listing_id)
        if listing:
            store.mute(interaction.user.id, listing["key"])
        await interaction.response.send_message("Noterat. Den annonsen hör du inte om igen.", ephemeral=True)


class PauseButton(discord.ui.DynamicItem[discord.ui.Button], template=r"pw:pause:(?P<watch>\d+)"):
    def __init__(self, watch_id: int):
        super().__init__(discord.ui.Button(
            label="Pausa bevakning", style=discord.ButtonStyle.secondary, custom_id=f"pw:pause:{watch_id}"))
        self.watch_id = watch_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["watch"]))

    async def callback(self, interaction: discord.Interaction):
        w = store.get_watch(self.watch_id)
        if not w or w.user_id != interaction.user.id:
            await interaction.response.send_message("Bevakningen finns inte längre.", ephemeral=True)
            return
        store.set_paused(w.id, True)
        await interaction.response.send_message(
            f"#{w.id} {w.name} är pausad. `/bevaka återuppta id:{w.id}` när plånboken har återhämtat sig.", ephemeral=True)


class EditButton(discord.ui.DynamicItem[discord.ui.Button], template=r"pw:edit:(?P<watch>\d+)"):
    """Öppnar samma modal som /bevaka redigera, ifylld. Kategori och län ändras med kommandot."""

    def __init__(self, watch_id: int):
        super().__init__(discord.ui.Button(
            label="Redigera", emoji="✏️", style=discord.ButtonStyle.secondary, custom_id=f"pw:edit:{watch_id}"))
        self.watch_id = watch_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["watch"]))

    async def callback(self, interaction: discord.Interaction):
        w = store.get_watch(self.watch_id)
        cog = interaction.client.get_cog("PriceWatch")
        if not w or w.user_id != interaction.user.id or cog is None:
            await interaction.response.send_message("Bevakningen finns inte längre.", ephemeral=True)
            return
        if w.category not in CATEGORIES:
            await interaction.response.send_message(
                f"Kategorin finns inte längre. Välj en ny med `/bevaka redigera id:{w.id} kategori:`.", ephemeral=True)
            return
        await interaction.response.send_modal(WatchModal(cog, category=w.category, location=w.location, existing=w))


def deal_view(alert: Alert) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    lid = store.listing_id(alert.listing.key)
    if lid is not None:
        if settings.deals_channel_id:
            view.add_item(ShareButton(lid))
        view.add_item(MuteButton(lid))
    view.add_item(EditButton(alert.deals[0].watch.id))
    view.add_item(PauseButton(alert.deals[0].watch.id))
    return view


# --- modalen ----------------------------------------------------------------------------------

class WatchModal(discord.ui.Modal):
    """Fem fält (Discords gräns). Samma modal för ny och redigerad bevakning."""

    def __init__(self, cog: "PriceWatch", *, category: str, location: str | None, existing: Watch | None = None):
        label = CATEGORIES[category].label
        super().__init__(title=(f"Redigera #{existing.id}: {label}" if existing else f"Ny bevakning: {label}")[:45])
        self.cog, self.category, self.location, self.existing = cog, category, location, existing
        e = existing
        self.name = discord.ui.TextInput(
            label="Namn", max_length=60, placeholder="RTX 4070 Super", default=e.name if e else None)
        self.queries = discord.ui.TextInput(
            label="Sökord (kommaseparerade)", max_length=200, placeholder="rtx 4070 super, 4070 super",
            default=", ".join(e.queries) if e else None)
        self.terms = discord.ui.TextInput(
            label="Måste finnas / uteslut (-ord, a|b)", required=False, max_length=400,
            placeholder="4070, super, -ti, 32gb|2x16", default=format_terms(e.include, e.exclude) if e else None)
        self.targets = discord.ui.TextInput(
            label="Målpris", required=False, max_length=80, placeholder="begagnat 4500, nytt 5990 (eller bara 4500)",
            default=format_targets(e.max_price_used, e.max_price_new) if e else None)
        self.urls = discord.ui.TextInput(
            label="Prisjakt- eller butikslänkar (en per rad)", required=False, max_length=1500,
            style=discord.TextStyle.paragraph, placeholder="https://www.prisjakt.nu/produkt.php?p=...",
            default="\n".join(e.product_urls) if e else None)
        for item in (self.name, self.queries, self.terms, self.targets, self.urls):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            queries = parse_queries(self.queries.value)
            include, exclude = parse_terms(self.terms.value)
            used, new = parse_targets(self.targets.value)
            urls, rejected = parse_urls(self.urls.value)
        except ParseError as e:
            echo = "\n".join(f"{i.label}: {i.value}" for i in (self.name, self.queries, self.terms, self.targets, self.urls) if i.value)
            await interaction.response.send_message(f"{e}\n\nDet du skrev, så du slipper skriva om allt:\n```\n{echo[:1500]}\n```", ephemeral=True)
            return
        if self.existing is None and len(store.user_watches(interaction.user.id)) >= settings.pricewatch_max_watches:
            await interaction.response.send_message(self.cog.limit_text(), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        notes = [f"Nekad länk (bara https på {', '.join(i['name'] for i in SHOPS.values())}): {u}" for u in rejected]
        for url in urls:
            notes.append(await self.cog.url_note(url))
        watch = Watch(
            id=self.existing.id if self.existing else 0, user_id=interaction.user.id,
            guild_id=interaction.guild_id, category=self.category, name=self.name.value.strip()[:60],
            queries=queries, include=include, exclude=exclude, max_price_used=used, max_price_new=new,
            product_urls=urls, location=self.location,
        )
        if self.existing:
            store.update_watch(watch)
            head = f"Bevakning #{watch.id} är uppdaterad."
        else:
            watch.id = store.create_watch(watch)
            head = f"Bevakning #{watch.id} är igång. Du får ett DM när något dyker upp."
        await interaction.followup.send(head, embed=self.cog.watch_embed(watch, notes), ephemeral=True)


# --- cogen ---------------------------------------------------------------------------------------

async def location_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    options = [(ALL_SWEDEN, "Hela Sverige")] + sorted(LOCATIONS.items(), key=lambda kv: kv[1])
    cur = current.lower().strip()
    return [app_commands.Choice(name=label, value=key) for key, label in options if cur in label.lower()][:25]


async def own_watch_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
    cur = current.lower().strip().lstrip("#")
    out = []
    for w in store.user_watches(interaction.user.id):
        label = f"#{w.id} {w.name} ({CATEGORIES[w.category].label if w.category in CATEGORIES else w.category})"
        if w.paused:
            label += ", pausad"
        if not cur or cur in label.lower():
            out.append(app_commands.Choice(name=label[:100], value=w.id))
    return out[:25]


CATEGORY_CHOICES = [app_commands.Choice(name=c.label, value=key) for key, c in CATEGORIES.items()]


def _location_value(value: str | None) -> str | None:
    """Autocomplete-värdet -> Location-namn eller None. Okända värden (fritext) ger ValueError."""
    if value is None or value == ALL_SWEDEN:
        return None
    if value in LOCATIONS:
        return value
    for key, label in LOCATIONS.items():
        if label.lower() == value.lower().strip():
            return key
    raise ValueError(value)


class PriceWatch(commands.Cog):
    bevaka = app_commands.Group(name="bevaka", description="Prisbevakning av gaming-prylar: DM när ett fynd dyker upp")
    admin = app_commands.Group(
        name="bevaka-admin", description="Moderera prisbevakningar", guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )

    def __init__(self, bot):
        self.bot = bot
        self.sources = Sources(settings.tradera_app_id, settings.tradera_app_key)
        self.engine = Engine(
            self.sources, auction_alert_hours=settings.pricewatch_auction_hours,
            new_low_days=settings.pricewatch_new_low_days,
        )
        self.market_loop.change_interval(minutes=settings.pricewatch_market_minutes)
        self.product_loop.change_interval(minutes=settings.pricewatch_product_minutes)

    async def cog_load(self):
        self.bot.add_dynamic_items(ShareButton, MuteButton, EditButton, PauseButton)
        self.market_loop.start()
        self.product_loop.start()

    async def cog_unload(self):
        self.market_loop.cancel()
        self.product_loop.cancel()
        self.bot.remove_dynamic_items(ShareButton, MuteButton, EditButton, PauseButton)
        await self.sources.close()

    # --- hjälpare ----------------------------------------------------------------------------

    def limit_text(self) -> str:
        return (f"Du har redan {settings.pricewatch_max_watches} bevakningar, vilket är maxgränsen. "
                "Ta bort en med `/bevaka ta-bort` först. Ingen behöver bevaka elva grafikkort samtidigt.")

    async def url_note(self, url: str) -> str:
        """Hämtar en produktsida en gång och berättar vad boten ser, så att användaren vet att länken fungerar."""
        shop = shop_for(url)
        name = shop[1]["name"] if shop else url
        listing, error = await validate_url(self.sources, url)
        if listing is None:
            hint = ""
            if shop and shop[1].get("js_only"):
                hint = f" {name} visar priset med JavaScript, så boten ser det inte. Använd produktens Prisjakt-sida i stället."
            elif shop and shop[0] != "prisjakt.nu":
                hint = " Butiken visar kanske priset med JavaScript. Prova produktens Prisjakt-sida i stället."
            return f"{name}: {error}.{hint} Länken sparas ändå och provas igen vid nästa hämtning."
        if isinstance(listing, list):
            priced = sorted((l for l in listing if l.price is not None), key=lambda l: l.price)
            if not priced:
                return f"{name}: kategorisidan gav inga produkter med pris. Kolla filtren."
            return (f"{name}: kategorisida, boten följer de {len(priced)} billigaste produkterna med dina filter. "
                    f"Billigast just nu: **{priced[0].title[:70]}**, {fmt(priced[0].price)}.")
        if listing.price is None:
            return f"{name}: **{listing.title[:80]}**, {fmt(listing.extra.get('any_price') or 0)} men slut i lager just nu."
        return f"{name}: **{listing.title[:80]}**, {fmt(listing.price)}."

    def watch_embed(self, w: Watch, notes: list[str] | None = None) -> discord.Embed:
        cat = CATEGORIES.get(w.category)
        embed = discord.Embed(title=f"#{w.id} {w.name}", color=COLOR)
        embed.add_field(name="Kategori", value=cat.label if cat else w.category, inline=True)
        embed.add_field(name="Ort (Blocket)", value=location_label(w.location), inline=True)
        embed.add_field(name="Målpris", value=targets_text(w), inline=False)
        embed.add_field(name="Sökord", value=", ".join(w.queries)[:1024], inline=False)
        terms = format_terms(w.include, w.exclude)
        embed.add_field(name="Måste finnas / uteslut", value=terms[:1024] or "inget (alla sökord måste finnas i titeln)", inline=False)
        if notes:
            embed.add_field(name="Produktsidor", value="\n".join(notes)[:1024], inline=False)
        return embed

    def _own(self, interaction: discord.Interaction, watch_id: int) -> Watch | None:
        w = store.get_watch(watch_id)
        return w if w and w.user_id == interaction.user.id else None

    async def _not_found(self, interaction: discord.Interaction, watch_id: int):
        await interaction.response.send_message(f"Du har ingen bevakning #{watch_id}. `/bevaka lista` visar dina.", ephemeral=True)

    # --- /bevaka --------------------------------------------------------------------------------

    @bevaka.command(name="lägg-till", description="Ny bevakning: välj kategori, fyll i resten i rutan som öppnas")
    @app_commands.describe(kategori="Vilken sorts pryl", ort="Blocket-län (standard: hela Sverige)")
    @app_commands.choices(kategori=CATEGORY_CHOICES)
    @app_commands.autocomplete(ort=location_autocomplete)
    async def add(self, interaction: discord.Interaction, kategori: app_commands.Choice[str], ort: str | None = None):
        if len(store.user_watches(interaction.user.id)) >= settings.pricewatch_max_watches:
            await interaction.response.send_message(self.limit_text(), ephemeral=True)
            return
        try:
            location = _location_value(ort)
        except ValueError:
            await interaction.response.send_message("Välj ett län i listan, eller låt bli för hela Sverige.", ephemeral=True)
            return
        await interaction.response.send_modal(WatchModal(self, category=kategori.value, location=location))

    @bevaka.command(name="redigera", description="Ändra en bevakning (och, om du vill, kategori och ort)")
    @app_commands.describe(id="Bevakningen", kategori="Ny kategori (valfritt)", ort="Nytt län (valfritt)")
    @app_commands.choices(kategori=CATEGORY_CHOICES)
    @app_commands.autocomplete(id=own_watch_autocomplete, ort=location_autocomplete)
    async def edit(self, interaction: discord.Interaction, id: int, kategori: app_commands.Choice[str] | None = None,
                   ort: str | None = None):
        w = self._own(interaction, id)
        if not w:
            await self._not_found(interaction, id)
            return
        try:
            location = _location_value(ort) if ort is not None else w.location
        except ValueError:
            await interaction.response.send_message("Välj ett län i listan.", ephemeral=True)
            return
        category = kategori.value if kategori else w.category
        if category not in CATEGORIES:
            await interaction.response.send_message("Den kategorin finns inte längre. Välj en ny med `kategori`.", ephemeral=True)
            return
        await interaction.response.send_modal(WatchModal(self, category=category, location=location, existing=w))

    @bevaka.command(name="lista", description="Dina bevakningar, med lägsta pris hittills")
    async def list_(self, interaction: discord.Interaction):
        watches = store.user_watches(interaction.user.id)
        if not watches:
            await interaction.response.send_message(
                "Du bevakar ingenting. Plånboken tackar. `/bevaka lägg-till` om du vill ändra på det.", ephemeral=True)
            return
        embed = discord.Embed(title="Dina bevakningar", color=COLOR)
        for w in watches:
            cat = CATEGORIES.get(w.category)
            low = store.lowest_seen(w.id)
            lines = [
                f"{cat.label if cat else w.category} · {location_label(w.location)}" + (" · **pausad**" if w.paused else ""),
                f"Mål: {targets_text(w)}",
                f"Lägsta hittills: {fmt(low[0])} ({source_label(low[1])})" if low else "Lägsta hittills: inget än",
            ]
            embed.add_field(name=f"#{w.id} {w.name}"[:256], value="\n".join(lines)[:1024], inline=False)
        embed.set_footer(text=f"{len(watches)} av {settings.pricewatch_max_watches} bevakningar")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @bevaka.command(name="ta-bort", description="Ta bort en av dina bevakningar")
    @app_commands.describe(id="Bevakningen")
    @app_commands.autocomplete(id=own_watch_autocomplete)
    async def remove(self, interaction: discord.Interaction, id: int):
        w = self._own(interaction, id)
        if not w:
            await self._not_found(interaction, id)
            return
        store.delete_watch(w.id)
        await interaction.response.send_message(f"#{w.id} {w.name} är borttagen. Pengarna stannar hemma. För nu.", ephemeral=True)

    @bevaka.command(name="pausa", description="Pausa en bevakning utan att ta bort den")
    @app_commands.describe(id="Bevakningen")
    @app_commands.autocomplete(id=own_watch_autocomplete)
    async def pause(self, interaction: discord.Interaction, id: int):
        w = self._own(interaction, id)
        if not w:
            await self._not_found(interaction, id)
            return
        store.set_paused(w.id, True)
        await interaction.response.send_message(f"#{w.id} {w.name} är pausad.", ephemeral=True)

    @bevaka.command(name="återuppta", description="Starta en pausad bevakning igen")
    @app_commands.describe(id="Bevakningen")
    @app_commands.autocomplete(id=own_watch_autocomplete)
    async def resume(self, interaction: discord.Interaction, id: int):
        w = self._own(interaction, id)
        if not w:
            await self._not_found(interaction, id)
            return
        store.set_paused(w.id, False)
        await interaction.response.send_message(f"#{w.id} {w.name} bevakas igen. Lycka till, plånboken.", ephemeral=True)

    # --- /bevaka-admin -------------------------------------------------------------------------

    @admin.command(name="ta-bort", description="Ta bort någon annans bevakning")
    @app_commands.describe(användare="Vems bevakning", id="Bevakningens nummer", anledning="Skickas till ägaren (valfritt)")
    async def admin_remove(self, interaction: discord.Interaction, användare: discord.User, id: int,
                           anledning: str | None = None):
        w = store.get_watch(id)
        if not w or w.user_id != användare.id:
            await interaction.response.send_message(f"{användare.display_name} har ingen bevakning #{id}.", ephemeral=True)
            return
        store.delete_watch(w.id)
        text = f"En moderator tog bort din bevakning #{w.id} {w.name}."
        if anledning:
            text += f"\nAnledning: {anledning[:500]}"
        try:
            await användare.send(text)
            sent = "Ägaren har fått ett DM."
        except discord.HTTPException:
            sent = "Ägaren har stängda DM och fick inget besked."
        await interaction.response.send_message(f"#{w.id} {w.name} är borttagen. {sent}", ephemeral=True)

    @admin.command(name="status", description="Källornas hälsa och hur många sökningar som körs")
    async def admin_status(self, interaction: discord.Interaction):
        watches = store.active_watches()
        market = plan_marketplaces(watches, tradera_enabled=self.sources.tradera_enabled)
        products = plan_products(watches)
        queries: dict[str, int] = {}
        users: dict[str, set[int]] = {}
        for k, ws in market.items():
            queries[k.source] = queries.get(k.source, 0) + 1
            users.setdefault(k.source, set()).update(w.id for w in ws)
        for url, ws in products.items():
            src = source_name(url)
            queries[src] = queries.get(src, 0) + 1
            users.setdefault(src, set()).update(w.id for w in ws)
        health = store.health()
        embed = discord.Embed(title="Prisbevakning", color=COLOR,
                              description=f"{len(watches)} aktiva bevakningar. "
                                          f"Marknadsplatser var {settings.pricewatch_market_minutes} min, "
                                          f"produktsidor var {settings.pricewatch_product_minutes} min.")
        sources = ["blocket", "tradera"] + sorted((set(queries) | set(health)) - {"blocket", "tradera"})
        for src in sources:
            h = health.get(src, {})
            if src == "tradera" and not self.sources.tradera_enabled:
                embed.add_field(name="Tradera", value="Inte konfigurerad (TRADERA_APP_ID, TRADERA_APP_KEY).", inline=False)
                continue
            last = f"<t:{h['last_success']}:R>" if h.get("last_success") else "aldrig"
            lines = [
                f"Senast lyckad: {last}",
                f"Fel totalt: {h.get('total_errors', 0)}, i rad: {h.get('failures', 0)}",
                f"Unika sökningar: {queries.get(src, 0)}, bevakningar: {len(users.get(src, ()))}",
            ]
            if h.get("last_error") and h.get("failures"):
                lines.append(f"Senaste fel: `{h['last_error'][:200]}`")
            embed.add_field(name=source_label(src), value="\n".join(lines)[:1024], inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # --- pollning och DM ------------------------------------------------------------------------

    @tasks.loop(minutes=15)
    async def market_loop(self):
        await self._run(self.engine.run_marketplaces, "marknadsplatser")

    @tasks.loop(minutes=120)
    async def product_loop(self):
        await self._run(self.engine.run_products, "produktsidor")

    @market_loop.before_loop
    @product_loop.before_loop
    async def _wait_ready(self):
        await self.bot.wait_until_ready()

    async def _run(self, job, label: str):
        try:
            alerts = await job()
            await self.deliver(alerts)
            await self.post_warnings()
        except Exception:  # noqa: BLE001 - jobbet ska överleva allt och köra igen nästa varv
            log.exception("Prisbevakning: omgången för %s kraschade", label)

    async def deliver(self, alerts: list[Alert]) -> None:
        for alert in alerts:
            try:
                user = self.bot.get_user(alert.user_id) or await self.bot.fetch_user(alert.user_id)
            except discord.HTTPException:
                log.warning("Prisbevakning: hittar inte användare %s", alert.user_id)
                continue
            try:
                await user.send(embed=deal_embed(alert), view=deal_view(alert))
                if store.dm_blocked_notified(alert.user_id):
                    store.set_dm_blocked(alert.user_id, False)
            except discord.Forbidden:
                await self.dm_fallback(alert.user_id)
            except discord.HTTPException:
                log.exception("Prisbevakning: DM till %s misslyckades, provas igen nästa omgång", alert.user_id)
                continue
            mark_sent(alert)  # även vid stängda DM: annars väntar en hög gamla fynd när DM:en öppnas

    async def dm_fallback(self, user_id: int) -> None:
        """En påminnelse per användare om stängda DM, inte en per fynd."""
        if store.dm_blocked_notified(user_id):
            return
        store.set_dm_blocked(user_id, True)
        cid = settings.pricewatch_fallback_channel_id or settings.command_channel_id
        if not cid:
            log.info("Prisbevakning: %s har stängda DM och ingen reservkanal är inställd", user_id)
            return
        try:
            channel = self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)
            await channel.send(
                f"<@{user_id}> boten har hittat fynd åt dig men kan inte skicka DM. Slå på direktmeddelanden från "
                "servermedlemmar (högerklicka på servern, Sekretessinställningar). Det här sägs bara en gång, "
                "sedan lider du i tysthet.",
                allowed_mentions=discord.AllowedMentions(users=[discord.Object(user_id)]),
            )
        except discord.HTTPException:
            log.exception("Prisbevakning: kunde inte posta påminnelsen om stängda DM")

    async def post_warnings(self) -> None:
        while self.engine.warnings:
            source, error = self.engine.warnings.pop(0)
            log.error("Prisbevakning: %s har misslyckats fem omgångar i rad: %s", source, error)
            if not settings.pricewatch_log_channel_id:
                continue
            try:
                cid = settings.pricewatch_log_channel_id
                channel = self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)
                await channel.send(
                    f"Prisbevakningen: **{source_label(source)}** har misslyckats fem omgångar i rad. "
                    f"Senaste fel: `{error[:300]}`. Om det är Blocket: bygg om avbilden så att `blocket-api` uppdateras."
                )
            except discord.HTTPException:
                log.exception("Prisbevakning: kunde inte posta varningen")


async def setup(bot):
    await bot.add_cog(PriceWatch(bot))
