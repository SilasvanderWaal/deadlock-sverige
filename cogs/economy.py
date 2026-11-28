"""Nöje: förbundskronor, vadslagning, veckans utmaningar och prestationsroller.

Ett jobb var 15:e minut avgör vad och delar ut belöningar för klarade utmaningar. Måndagar från 09:00
(svensk tid) roteras prestationsrollerna, veckobidraget betalas ut och veckans utmaningar kungörs.
Varje veckosteg har en egen nyckel i `meta`, så en omstart gör inget två gånger.
"""
import logging
import time
from datetime import datetime, timedelta
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands, tasks

import stats
from cogs.reports import REPORT_HOUR, REPORT_WEEKDAY, TZ, WEEK
from config import settings
from embeds import hero_label

log = logging.getLogger(__name__)

COLOR, GOLD = 0x8B0000, 0xB8860B
ROLE_COLORS = {"Veckans MVP": 0xB8860B, "Gravgrävare": 0x2F2F2F, "Obesegrad": 0x2E7D32, "Förlustombud": 0x5D4037}
ROLE_VACANT = {
    "Veckans MVP": f"vakant (ingen hade minst {stats.MIN_GAMES_RATE} matcher)",
    "Gravgrävare": "vakant (inga dödsfall registrerade, vilket är misstänkt)",
    "Obesegrad": f"vakant (ingen vann {stats.UNBEATEN_STREAK} i rad)",
    "Förlustombud": f"vakant (ingen förlorade {stats.LOSS_ROLE_STREAK} i rad, styrelsen är förvånad)",
}


def week_bounds(now: datetime | None = None) -> tuple[str, int, int]:
    """(ISO-vecka, måndag 00:00, nästa måndag 00:00) i svensk tid."""
    now = now or datetime.now(TZ)
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    iso = now.isocalendar()
    return f"{iso.year}-W{iso.week:02d}", int(monday.timestamp()), int((monday + timedelta(days=7)).timestamp())


def kr(n: int) -> str:
    return f"{n:,} kr".replace(",", " ")


class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.economy_loop.start()

    async def cog_unload(self):
        self.economy_loop.cancel()

    async def _channel(self):
        cid = settings.report_channel_id or settings.match_channel_id
        if not cid:
            return None
        return self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)

    # --- bakgrundsjobb ------------------------------------------------------------

    @tasks.loop(minutes=15)
    async def economy_loop(self):
        try:
            channel = await self._channel()
            await self._settle(channel)
            await self._weekly(channel)
            await self._challenges(channel)
        except discord.Forbidden:
            log.error("Ekonomi: saknar behörighet i rapportkanalen")
        except Exception:
            log.exception("Ekonomijobbet misslyckades")

    @economy_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    async def _settle(self, channel) -> None:
        settled = stats.settle_bets()
        if not settled or channel is None:
            return
        heroes = await self.bot.api.hero_names()
        lines = []
        for b in settled:
            wanted = "vinna" if b["outcome"] else "förlora"
            head = f"<@{b['bettor_id']}> satsade {kr(b['stake'])} på att <@{b['target_id']}> skulle {wanted}"
            if b["status"] == "refunded":
                lines.append(f"{head}. Ingen match inom ett dygn: insatsen återbetalas.")
                continue
            m = b["match"]
            result = "vann" if m["won"] else "förlorade"
            stat = f"{result} som {hero_label(heroes, m['hero_id'])}, {m['kills']}/{m['deaths']}/{m['assists']}"
            if b["status"] == "won":
                lines.append(f"{head}. Medlemmen {stat}. Utbetalning: **{kr(b['payout'])}**.")
            else:
                lines.append(f"{head}. Medlemmen {stat}. Insatsen tillfaller förbundets kassa.")
        embed = discord.Embed(title="Vadslagning avgjord", description="\n".join(lines)[:4000], color=GOLD)
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    async def _weekly(self, channel) -> None:
        now = datetime.now(TZ)
        if now.weekday() != REPORT_WEEKDAY or now.hour < REPORT_HOUR:
            return
        week, _, _ = week_bounds(now)
        if stats.get_meta("roles_week") != week:
            guild = self.bot.home_guild()
            if guild is not None:
                embed = await self.rotate_roles(guild)
                if channel and embed:
                    await channel.send(embed=embed)
                stats.set_meta("roles_week", week)
        if stats.get_meta("allowance_week") != week:
            n = stats.pay_allowance()
            stats.set_meta("allowance_week", week)
            if channel and n:
                await channel.send(embed=discord.Embed(
                    description=f"Veckobidraget om {kr(stats.WEEKLY_ALLOWANCE)} har betalats ut till {n} medlemmar. "
                    "Styrelsen förutsätter att det spelas bort under veckan.",
                    color=GOLD,
                ))
        if stats.get_meta("challenges_week") != week:
            if channel:
                await channel.send(embed=self.challenges_embed(week, *week_bounds(now)[1:], announce=True))
            stats.set_meta("challenges_week", week)

    async def _challenges(self, channel) -> None:
        now = datetime.now(TZ)
        weeks = [week_bounds(now)]
        if now.weekday() == 0:  # under måndagen: även förra veckan, för matcher som API:et levererat sent
            weeks.append(week_bounds(now - timedelta(days=1)))
        awarded = [a for week, since, until in weeks for a in stats.award_challenges(week, since, until)]
        if awarded and channel:
            lines = [f"<@{a['discord_id']}> klarade \"{a['text']}\" och tilldelas {kr(a['reward'])}." for a in awarded]
            await channel.send(embed=discord.Embed(title="Utmaning avklarad", description="\n".join(lines), color=GOLD))

    async def rotate_roles(self, guild: discord.Guild) -> discord.Embed | None:
        """Ger veckans prestationsroller till vinnarna och tar dem från förra veckans innehavare."""
        winners = stats.achievement_winners(int(time.time()) - WEEK)
        lines, problems = [], []
        for name in stats.ACHIEVEMENT_ROLES:
            winner = winners[name]
            try:
                role = discord.utils.get(guild.roles, name=name) or await guild.create_role(
                    name=name, colour=discord.Colour(ROLE_COLORS[name]), reason="Prestationsroll"
                )
                for old in stats.role_holders(name):
                    if old == winner:
                        continue
                    try:
                        member = guild.get_member(old) or await guild.fetch_member(old)
                        await member.remove_roles(role, reason="Prestationsrollen roterad")
                    except discord.NotFound:
                        pass
                if winner:
                    member = guild.get_member(winner) or await guild.fetch_member(winner)
                    if role not in member.roles:
                        await member.add_roles(role, reason="Veckans prestationsroll")
                stats.set_role_holder(name, winner)
            except discord.Forbidden:
                problems.append(name)
                continue
            except discord.HTTPException:
                log.exception("Prestationsroll %s misslyckades", name)
                problems.append(name)
                continue
            lines.append(f"**{name}**: " + (f"<@{winner}>" if winner else ROLE_VACANT[name]))
        embed = discord.Embed(title="Veckans prestationsroller", description="\n".join(lines), color=GOLD)
        if problems:
            embed.set_footer(text=f"Kunde inte dela ut: {', '.join(problems)}. Boten behöver Manage Roles och en roll ovanför dessa.")
        return embed

    def challenges_embed(self, week: str, since: int, until: int, announce: bool = False) -> discord.Embed:
        progress = stats.challenge_progress(week, since, until)
        title = f"Veckans utmaningar ({week})"
        embed = discord.Embed(
            title=title, color=COLOR,
            description="Styrelsen har fastställt veckans utmaningar. Belöningen betalas ut automatiskt."
            if announce else f"Avgörs söndag kväll. Senast kontrollerat <t:{int(time.time())}:R>.",
        )
        for ch in progress:
            done = [m for m in ch["members"] if m["done"]]
            if announce:
                value = f"Belöning: {kr(ch['reward'])}"
            else:
                # Alla medlemmar visas, även de på noll: listan är förbundets närvaroprotokoll
                footer = f"Belöning: {kr(ch['reward'])}" + (f", klarad av {len(done)}" if done else "")
                lines = []
                for m in ch["members"]:
                    line = f"<@{m['discord_id']}>: {min(m['progress'], ch['goal'])}/{ch['goal']}" + (" (klar)" if m["done"] else "")
                    if sum(len(x) + 1 for x in lines) + len(line) + len(footer) + 40 > 1024:  # Discords fältgräns
                        lines.append(f"… och {len(ch['members']) - len(lines)} till")
                        break
                    lines.append(line)
                value = "\n".join(lines or ["Inga medlemmar registrerade."]) + "\n" + footer
            embed.add_field(name=ch["text"], value=value, inline=False)
        return embed

    # --- kommandon -------------------------------------------------------------------

    @app_commands.command(name="satsa", description="Satsa förbundskronor på en medlems nästa match")
    @app_commands.describe(medlem="Medlemmen vars nästa match avgör", utfall="Vinst eller förlust", belopp="Insats i kronor")
    async def bet(
        self,
        interaction: discord.Interaction,
        medlem: discord.Member,
        utfall: Literal["vinst", "förlust"],
        belopp: app_commands.Range[int, stats.MIN_STAKE, 1_000_000],
    ):
        try:
            bet = stats.place_bet(interaction.user.id, medlem.id, 1 if utfall == "vinst" else 0, belopp)
        except stats.BetError as e:
            await interaction.response.send_message(str(e), ephemeral=True)
            return
        await interaction.response.send_message(
            f"Vadet är registrerat: {interaction.user.mention} satsar {kr(belopp)} på {utfall} för {medlem.mention} "
            f"i nästa match. Odds {bet['odds']:.2f}, möjlig utbetalning {kr(bet['payout'])}. "
            f"Kvar på kontot: {kr(bet['balance'])}.\n*Matcher som redan pågår räknas inte. Ingen match inom ett dygn ger återbetalning.*",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="plånbok", description="Saldo i förbundskronor, och förbundets rikaste")
    @app_commands.describe(medlem="Medlemmen (standard: du själv)")
    async def wallet(self, interaction: discord.Interaction, medlem: discord.Member | None = None):
        target = medlem or interaction.user
        embed = discord.Embed(title=f"Plånbok: {target.display_name}", color=GOLD)
        embed.description = f"Saldo: **{kr(stats.balance(target.id))}**"
        mine = [b for b in stats.open_bets() if b["bettor_id"] == target.id]
        if mine:
            embed.add_field(
                name="Öppna vad",
                value="\n".join(
                    f"{kr(b['stake'])} på {'vinst' if b['outcome'] else 'förlust'} för <@{b['target_id']}> (odds {b['odds']:.2f})"
                    for b in mine
                ),
                inline=False,
            )
        embed.add_field(
            name="Förbundets rikaste",
            value="\n".join(f"{i}. <@{r['discord_id']}>: {kr(r['balance'])}" for i, r in enumerate(stats.richest(5), 1)),
            inline=False,
        )
        embed.set_footer(text=f"Startkapital {kr(stats.START_BALANCE)}, veckobidrag {kr(stats.WEEKLY_ALLOWANCE)} på måndagar.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="vad", description="Alla öppna vad i förbundet")
    async def open_bets(self, interaction: discord.Interaction):
        bets = stats.open_bets()
        if not bets:
            await interaction.response.send_message("Inga öppna vad. Förbundet är, för ovanlighetens skull, försiktigt.")
            return
        lines = [
            f"<@{b['bettor_id']}>: {kr(b['stake'])} på {'vinst' if b['outcome'] else 'förlust'} för <@{b['target_id']}>, "
            f"odds {b['odds']:.2f}, lagt <t:{b['placed_at']}:R>"
            for b in bets
        ]
        await interaction.response.send_message(
            embed=discord.Embed(title="Öppna vad", description="\n".join(lines)[:4000], color=GOLD)
        )

    @app_commands.command(name="utmaningar", description="Veckans utmaningar och hur det går")
    async def challenges(self, interaction: discord.Interaction):
        week, since, until = week_bounds()
        await interaction.response.send_message(embed=self.challenges_embed(week, since, until))


async def setup(bot):
    await bot.add_cog(Economy(bot))
