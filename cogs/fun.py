import random

import discord
from discord import app_commands
from discord.ext import commands

import stats

MITIGATING = [
    "Medlemmen hade enligt egen utsago 'ingen lane'.",
    "Fiendens Mid Boss agerade med oacceptabel effektivitet.",
    "Medlemmen spelade i sällskap av personer som inte är medlemmar i något förbund.",
    "Ping uppgavs vara 'märkligt hög'. Styrelsen har noterat uppgiften och gjort ingenting.",
    "Medlemmen föll för frestelsen att 'bara ta en till fight'.",
]


class Fun(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @staticmethod
    def _co_defendant(account_id: int, target: discord.Member) -> str:
        """Den medlem i samma lag som har sämst gemensam vinstprocent med den åtalade."""
        mates = stats.last_match_teammates(account_id)
        if not mates:
            return "Medlemmen köade utan förbundets stöd. Ingen medåtalad kan utses."
        worst = min(mates, key=lambda m: (m["wins"] / m["games"], -m["games"]))
        rate = round(100 * worst["wins"] / worst["games"])
        return (
            f"Medåtalad: <@{worst['discord_id']}>. Gemensam vinstprocent med {target.display_name}: "
            f"{rate} % på {worst['games']} matcher. Styrelsen noterar sambandet."
        )

    @app_commands.command(name="skuldfördelning", description="Fastställ ansvar för förlusten enligt § 4")
    @app_commands.describe(medlem="Medlemmen vars förlust ska utredas")
    async def blame(self, interaction: discord.Interaction, medlem: discord.Member | None = None):
        target = medlem or interaction.user
        lines = [
            "**PROTOKOLL ÖVER ANSVARSFÖRDELNING**",
            f"Ärende: förlust, {target.display_name}",
            "Fördelning enligt § 4: lagg 40 %, lagkamrater 55 %, egen insats 5 %.",
        ]
        account_id = stats.get_account(target.id)
        last = stats.last_match(account_id) if account_id else None
        if last and last["won"]:
            lines.append("Senaste matchen vanns. Ärendet avskrivs, men styrelsen noterar att det är ovanligt.")
        elif last:
            lines.append(f"Dokumenterade dödsfall i senaste matchen: {last['deaths']}.")
            if last["deaths"] >= 10:
                lines.append("Styrelsen konstaterar att antalet överstiger vad som är försvarbart. Fördelningen står fast.")
            lines.append(self._co_defendant(account_id, target))
            lines.append(f"Förmildrande omständighet: {random.choice(MITIGATING)}")
        else:
            lines.append("Underlag saknas. Styrelsen utgår från förlust.")
            lines.append(f"Förmildrande omständighet: {random.choice(MITIGATING)}")
        lines.append("*Beslutet kan överklagas i #överklagan. Handläggningstid: obestämd.*")
        # Den medåtalade nämns men pingas inte: protokollet är offentligt, inte en kallelse.
        await interaction.response.send_message("\n".join(lines), allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Fun(bot))
