import random

import discord
from discord import app_commands
from discord.ext import commands

import stats

EXCUSES = [
    "Hade \"ingen lane\". Som om någon annan hade det.",
    "Fiendens Mid Boss var orimligt bra. Det är alltid Mid Boss fel.",
    "Spelade med randoms. Det förklarar en del, men inte allt.",
    "Pingen var \"konstig\". Pingen är alltid konstig när man förlorar.",
    "Skulle \"bara ta en fight till\". Det var den fighten.",
    "Var trött. Har varit trött sedan 2024.",
    "Tangentbordet hängde sig. Två gånger. I samma teamfight.",
]


class Fun(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @staticmethod
    def _accomplice(account_id: int, target: discord.Member) -> str:
        """Den medlem i samma lag som har sämst gemensam winrate med den som skylls på."""
        mates = stats.last_match_teammates(account_id)
        if not mates:
            return f"Ingen härifrån var med i laget, så {target.display_name} får ta all skuld själv."
        worst = min(mates, key=lambda m: (m["wins"] / m["games"], -m["games"]))
        rate = round(100 * worst["wins"] / worst["games"])
        return (
            f"Medskyldig: <@{worst['discord_id']}>. Ni två har {rate} % winrate ihop på {worst['games']} matcher. "
            "Bara så ni vet."
        )

    @app_commands.command(name="blame", description="Vems fel var förlusten egentligen?")
    @app_commands.describe(medlem="Den som ska få skulden")
    async def blame(self, interaction: discord.Interaction, medlem: discord.Member | None = None):
        target = medlem or interaction.user
        lines = [
            f"**Blame: {target.display_name}**",
            f"Skulden: 40 % lagg, 55 % lagkamraterna, 5 % {target.display_name}. Som vanligt.",
        ]
        account_id = stats.get_account(target.id)
        last = stats.last_match(account_id) if account_id else None
        if last and last["won"]:
            lines.append("Senaste matchen var faktiskt en vinst. Ingen att skylla på den här gången.")
        elif last:
            lines.append(f"Deaths i senaste matchen: {last['deaths']}.")
            if last["deaths"] >= 10:
                lines.append("Tvåsiffrigt. Det kan inte ens lagget ta på sig.")
            lines.append(self._accomplice(account_id, target))
            lines.append(f"Ursäkt: {random.choice(EXCUSES)}")
        else:
            lines.append("Hittade ingen match, men det var säkert en förlust.")
            lines.append(f"Ursäkt: {random.choice(EXCUSES)}")
        lines.append("*Klagomål tas emot i #överklagan. Ingen läser dem.*")
        # Den medskyldige nämns men pingas inte: det här är skitsnack, ingen kallelse.
        await interaction.response.send_message("\n".join(lines), allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Fun(bot))
