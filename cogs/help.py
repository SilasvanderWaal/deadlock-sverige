import discord
from discord import app_commands
from discord.ext import commands

COLOR = 0x8B0000

# Rubrik per cog, i visningsordning. Listan byggs ur kommandoträdet, så nya kommandon kommer med automatiskt.
SECTIONS = (
    ("Members", "Medlemskap och akt"),
    ("Leaderboard", "Rangordningar"),
    ("Compare", "Jämförelser"),
    ("Deep", "Djupare statistik"),
    ("Social", "Lagkamrater och stackar"),
    ("Reports", "Rapporter och skam"),
    ("Live", "Just nu"),
    ("Economy", "Förbundskronor och utmaningar"),
    ("Fun", "Rättsväsende"),
    ("Patches", "Patchnoter"),
    ("MatchData", "Om matchdata"),
)
HIDDEN = {"Help"}


def _usage(cmd: app_commands.Command, mention: str) -> str:
    """`/kommando` följt av parametrar: obligatoriska rakt, valfria inom hakparentes."""
    params = " ".join(p.display_name if p.required else f"[{p.display_name}]" for p in cmd.parameters)
    return f"{mention} `{params}`" if params else mention


class Help(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._ids: dict[str, int] | None = None

    async def _command_ids(self) -> dict[str, int]:
        """Kommando-ID:n från Discord, för klickbara omnämnanden. Hämtas en gång."""
        if self._ids is None:
            guild = self.bot.home_guild()
            try:
                fetched = await self.bot.tree.fetch_commands(guild=guild)
                if not fetched and guild:
                    fetched = await self.bot.tree.fetch_commands()
                self._ids = {c.name: c.id for c in fetched}
            except discord.HTTPException:
                return {}
        return self._ids

    async def _send(self, interaction: discord.Interaction):
        ids = await self._command_ids()
        groups: dict[str, list[str]] = {}
        for cmd in sorted(self.bot.tree.get_commands(), key=lambda c: c.name):
            if not isinstance(cmd, app_commands.Command):
                continue
            cog = type(cmd.binding).__name__ if cmd.binding else ""
            if cog in HIDDEN:
                continue
            mention = f"</{cmd.name}:{ids[cmd.name]}>" if cmd.name in ids else f"`/{cmd.name}`"
            groups.setdefault(cog, []).append(f"{_usage(cmd, mention)}\n{cmd.description}")

        embed = discord.Embed(
            title="Förbundets kommandoförteckning",
            description=(
                "Styrelsen har sammanställt samtliga tillåtna åtgärder. Hakparentes betyder valfritt. "
                "Börja med `/länka` om du inte redan är registrerad."
            ),
            color=COLOR,
        )
        order = [cog for cog, _ in SECTIONS] + sorted(set(groups) - {cog for cog, _ in SECTIONS})
        headings = dict(SECTIONS)
        for cog in order:
            if cog in groups:
                embed.add_field(name=headings.get(cog, "Övrigt"), value="\n".join(groups[cog])[:1024], inline=False)
        embed.set_footer(text="Matchflöde, rankförändringar, patchnoter och veckorapport postas automatiskt.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="hjälp", description="Förteckning över botens kommandon")
    async def help_sv(self, interaction: discord.Interaction):
        await self._send(interaction)

    @app_commands.command(name="help", description="Förteckning över botens kommandon")
    async def help_en(self, interaction: discord.Interaction):
        await self._send(interaction)


async def setup(bot):
    await bot.add_cog(Help(bot))
