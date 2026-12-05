import asyncio

import discord
from discord import app_commands
from discord.ext import commands

import stats

COLOR = 0x8B0000
INGEST_PAGE = "https://deadlock-api.com/ingest-cache"
REPO = "https://github.com/deadlock-api/deadlock-api-ingest"
WINDOWS_SETUP = "https://github.com/deadlock-api/deadlock-api-ingest/releases/latest/download/deadlock-api-ingest-setup.exe"
INSTALL_SCRIPT = "https://raw.githubusercontent.com/deadlock-api/deadlock-api-ingest/master/install-{os}.sh"


def explanation() -> discord.Embed:
    """Förklaringen: varför matcher saknas eller dröjer, och hur man installerar ingest-verktyget."""
    embed = discord.Embed(
        title="Var är min match?",
        description=(
            "Boten hämtar allt från Deadlock API. API:et får inte automatiskt veta om varje match som spelas, "
            "utan bara om matcher som någon skickar in eller som det själv råkar samla in. För de flesta av oss "
            "kan det ta **timmar, ibland mer än ett dygn**, innan en match dyker upp. Boten kan inte snabba på det."
        ),
        color=COLOR,
    )
    embed.add_field(
        name="Matcher som aldrig räknas",
        value=(
            "Bara vanliga matcher (ranked och unranked) räknas. **Street Brawl** och andra spellägen räknas inte."
        ),
        inline=False,
    )
    embed.add_field(
        name="Matcher som kommer sent",
        value=(
            "En match som når API:et sent kommer ändå med i statistiken vid nästa uppdatering. Den postas dock inte "
            "i matchflödet om den är äldre än 3 timmar när den dyker upp. Detaljstatistiken (skada, souls) kan "
            "dröja lite till."
        ),
        inline=False,
    )
    embed.add_field(
        name="Lösningen: ingest-verktyget",
        value=(
            f"API:et har ett gratis verktyg med öppen källkod ([källkod]({REPO})) som skickar in dina matcher medan du "
            "spelar. Det läser Steams lokala cache och skickar match-ID och nycklar, inget annat ur kontot. "
            "Installeras en gång och startar sedan av sig självt vid inloggning.\n"
            f"**Windows:** ladda ner och kör [installationsprogrammet]({WINDOWS_SETUP}). Kräver inte administratör. "
            "Om SmartScreen protesterar: *Mer information* → *Kör ändå*.\n"
            f"**Linux:** `curl -fsSL {INSTALL_SCRIPT.format(os='linux')} | bash`\n"
            f"**macOS:** `curl -fsSL {INSTALL_SCRIPT.format(os='macos')} | bash`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Äldre matcher och alternativ",
        value=(
            "Gamla matcher skickas in genom att stänga Deadlock och köra verktyget en gång med `--own-matches` "
            f"(exakt sökväg per system finns i [källkoden]({REPO})). Vill du inte installera något kan du ladda upp "
            f"Steams cachemapp i webbläsaren på [{INGEST_PAGE.removeprefix('https://')}]({INGEST_PAGE}), men det "
            "måste då göras om efter varje spelkväll."
        ),
        inline=False,
    )
    embed.add_field(
        name="Hjälp gänget",
        value=(
            "Verktyget skickar även in dina vänners account-ID, så kör du det hjälper du alla andra här att synas "
            "också. Installera det, snälla. "
            "Vem som har det igång ser du med `/matchdata status:True`."
        ),
        inline=False,
    )
    return embed


def status_line(discord_id: int, s: dict | None) -> str:
    if s is None:
        return f"<@{discord_id}>: API:et lämnade inget besked."
    if s["last_upload_at"]:
        return f"<@{discord_id}>: kör verktyget, senast <t:{s['last_upload_at']}:R>."
    if s["prioritized"]:
        return f"<@{discord_id}>: prioriterat konto hos API:et."
    if s["friend_active"]:
        return f"<@{discord_id}>: delvis täckt, en Steam-vän kör verktyget."
    return f"<@{discord_id}>: inget igång. Matcherna kommer när de kommer."


class MatchData(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def status_embed(self) -> discord.Embed:
        members = stats.all_members()
        results = await asyncio.gather(*(self.bot.api.ingest_status(m["account_id"]) for m in members))
        # Bäst täckta först: egen uppladdning, prioriterad, via vän, ingenting, okänt.
        rank = lambda s: 4 if s is None else 0 if s["last_upload_at"] else 1 if s["prioritized"] else 2 if s["friend_active"] else 3
        rows = sorted(zip(members, results), key=lambda r: rank(r[1]))
        window = next((s["window_days"] for s in results if s), 14)
        own = sum(1 for s in results if s and s["last_upload_at"])
        embed = discord.Embed(
            title="Vem skickar in matcher?",
            description="\n".join(status_line(m["discord_id"], s) for m, s in rows)[:4000] or "Ingen har länkat något konto än.",
            color=COLOR,
        )
        embed.set_footer(text=f"{own} av {len(members)} kör verktyget själva. Gäller de senaste {window} dagarna.")
        return embed

    @app_commands.command(name="matchdata", description="Varför matcher saknas eller dröjer, och hur man får dem snabbare")
    @app_commands.describe(
        status="Visa även vem som har verktyget igång",
        publicera="Posta i kanalen så att alla ser det (kräver Hantera meddelanden), t.ex. för att fästa",
    )
    async def matchdata(self, interaction: discord.Interaction, status: bool = False, publicera: bool = False):
        public = publicera and interaction.permissions.manage_messages
        await interaction.response.defer(ephemeral=not public)
        embeds = [explanation()]
        if status:
            embeds.append(await self.status_embed())
        content = "Du har inte behörigheten Hantera meddelanden, så det här syns bara för dig." if publicera and not public else None
        await interaction.followup.send(
            content, embeds=embeds, ephemeral=not public, allowed_mentions=discord.AllowedMentions.none()
        )


async def setup(bot):
    await bot.add_cog(MatchData(bot))
