import discord
from discord import app_commands
from discord.ext import commands

COLOR = 0x8B0000

# Rubrik per cog, i visningsordning. Listan byggs ur kommandoträdet, så nya kommandon kommer med automatiskt.
SECTIONS = (
    ("Members", "Konto och profil"),
    ("Leaderboard", "Topplistor"),
    ("Compare", "Jämförelser"),
    ("Deep", "Mer statistik"),
    ("Social", "Lagkamrater, duos och nemesis"),
    ("Reports", "Rapporter och skam"),
    ("Wrapped", "Deadlock Wrapped"),
    ("Live", "Just nu"),
    ("Economy", "Kronor, bets och utmaningar"),
    ("Fun", "Skuld"),
    ("Patches", "Patch notes"),
    ("Builds", "Builds"),
    ("PriceWatch", "Prisbevakning"),
    ("MatchData", "Om matchdata"),
)
HIDDEN = {"Help", "Changelog", "Preview"}  # cogs utan kommandon eller bara med moderatorkommandon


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
        for top in sorted(self.bot.tree.get_commands(), key=lambda c: c.name):
            if top.default_permissions is not None:  # moderatorkommandon visas inte för alla
                continue
            # Grupper (t.ex. /bevaka) listas med sina underkommandon, i den ordning de skrevs.
            cmds = top.commands if isinstance(top, app_commands.Group) else [top]
            for cmd in cmds:
                if not isinstance(cmd, app_commands.Command):
                    continue
                cog = type(cmd.binding).__name__ if cmd.binding else ""
                if cog in HIDDEN:
                    continue
                mention = f"</{cmd.qualified_name}:{ids[top.name]}>" if top.name in ids else f"`/{cmd.qualified_name}`"
                groups.setdefault(cog, []).append(f"{_usage(cmd, mention)}\n{cmd.description}")

        embed = discord.Embed(
            title="Kommandon",
            description=(
                "Allt boten kan göra. Hakparentes betyder valfritt. "
                "Har du inte länkat ditt konto än? Börja med `/länka`."
            ),
            color=COLOR,
        )
        order = [cog for cog, _ in SECTIONS] + sorted(set(groups) - {cog for cog, _ in SECTIONS})
        headings = dict(SECTIONS)
        for cog in order:
            if cog in groups:
                embed.add_field(name=headings.get(cog, "Övrigt"), value="\n".join(groups[cog])[:1024], inline=False)
        embed.set_footer(text="Matcher, rankändringar, patch notes och veckorapporten postas automatiskt.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="hjälp", description="Alla botens kommandon")
    async def help_sv(self, interaction: discord.Interaction):
        await self._send(interaction)

    @app_commands.command(name="help", description="Alla botens kommandon")
    async def help_en(self, interaction: discord.Interaction):
        await self._send(interaction)


async def setup(bot):
    await bot.add_cog(Help(bot))
