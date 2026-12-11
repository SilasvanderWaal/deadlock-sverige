"""Nöje: kronor, bets, veckans utmaningar och prestationsroller.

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

import channels
import stats
from cogs.reports import REPORT_HOUR, REPORT_WEEKDAY, TZ, WEEK
from embeds import hero_label

log = logging.getLogger(__name__)

COLOR, GOLD = 0x8B0000, 0xB8860B
ROLE_COLORS = {"Veckans MVP": 0xB8860B, "Feeder": 0x2F2F2F, "Unstoppable": 0x2E7D32, "Tiltad": 0x5D4037}
ROLE_VACANT = {
    "Veckans MVP": f"ingen den här veckan (kräver minst {stats.MIN_GAMES_RATE} matcher)",
    "Feeder": f"ingen den här veckan (kräver minst {stats.MIN_GAMES_RATE} matcher)",
    "Unstoppable": f"ingen den här veckan (kräver {stats.UNBEATEN_STREAK} vinster i rad)",
    "Tiltad": f"ingen den här veckan (kräver {stats.LOSS_ROLE_STREAK} förluster i rad), otroligt nog",
}


def week_bounds(now: datetime | None = None) -> tuple[str, int, int]:
    """(ISO-vecka, måndag 00:00, nästa måndag 00:00) i svensk tid."""
    now = now or datetime.now(TZ)
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    iso = now.isocalendar()
    return f"{iso.year}-W{iso.week:02d}", int(monday.timestamp()), int((monday + timedelta(days=7)).timestamp())


def role_line(name: str, result: dict | None) -> str:
    """En rad i "Veckans roller", med varför (används även av förhandsvisningen)."""
    if not result:
        return f"**{name}**: {ROLE_VACANT[name]}"
    return f"**{name}**: <@{result['discord_id']}>, {result['reason']}"


def kr(n: int) -> str:
    return f"{n:,} kr".replace(",", " ")


# /satsa: utfall -> (marknad, 1 vinst/över eller 0 förlust/under)
OUTCOMES = {
    "vinst": ("win", 1), "förlust": ("win", 0),
    "över deaths": ("deaths", 1), "under deaths": ("deaths", 0),
    "över kills": ("kills", 1), "under kills": ("kills", 0),
    "lång match": ("length", 1), "kort match": ("length", 0),
}
MARKET_NAMES = {"win": "Vinst eller förlust", "deaths": "Deaths", "kills": "Kills", "length": "Matchlängd"}


def bet_summary(b: dict) -> str:
    """Ett öppet vad i /bets och /plånbok."""
    return f"{kr(b['stake'])} på {stats.bet_text(b['kind'], b['outcome'], b['line'])} för <@{b['target_id']}> (odds {b['odds']:.2f})"


class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.economy_loop.start()

    async def cog_unload(self):
        self.economy_loop.cancel()

    # --- bakgrundsjobb ------------------------------------------------------------

    @tasks.loop(minutes=15)
    async def economy_loop(self):
        try:
            bets = await channels.resolve(self.bot, channels.BETS)
            await self._settle(bets)
            await self._weekly(bets, await channels.resolve(self.bot, channels.ACHIEVEMENTS))
            await self._challenges(bets)
        except discord.Forbidden:
            log.error("Ekonomi: saknar behörighet i bets- eller achievements-kanalen")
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
            what = stats.bet_text(b["kind"], b["outcome"], b["line"])
            head = f"<@{b['bettor_id']}> satsade {kr(b['stake'])} på {what} för <@{b['target_id']}>"
            m = b["match"]
            if b["status"] == "refunded":
                why = "Matchen saknar matchlängd i datan" if m else "Ingen match inom ett dygn"
                lines.append(f"{head}. {why}, så du får tillbaka pengarna.")
                continue
            result = "vinst" if m["won"] else "förlust"
            stat = f"{result} som {hero_label(heroes, m['hero_id'])}, {m['kills']}/{m['deaths']}/{m['assists']}"
            if m.get("duration_s"):
                stat += f" på {m['duration_s'] // 60} min"
            if b["status"] == "won":
                lines.append(f"{head}. Det blev {stat}. Du vinner **{kr(b['payout'])}**.")
            else:
                lines.append(f"{head}. Det blev {stat}. The house always wins!")
        embed = discord.Embed(title="Bets avgjorda", description="\n".join(lines)[:4000], color=GOLD)
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    async def _weekly(self, channel, roles_channel) -> None:
        """Måndagens utskick: prestationsroller i roles_channel, veckopeng och utmaningar i channel (bets)."""
        now = datetime.now(TZ)
        if now.weekday() != REPORT_WEEKDAY or now.hour < REPORT_HOUR:
            return
        week, _, _ = week_bounds(now)
        if stats.get_meta("roles_week") != week:
            guild = self.bot.home_guild()
            if guild is not None:
                embed = await self.rotate_roles(guild)
                if roles_channel and embed:
                    await roles_channel.send(embed=embed)
                stats.set_meta("roles_week", week)
        if stats.get_meta("allowance_week") != week:
            n = stats.pay_allowance()
            stats.set_meta("allowance_week", week)
            if channel and n:
                await channel.send(embed=discord.Embed(
                    description=f"Veckopengen på {kr(stats.WEEKLY_ALLOWANCE)} har betalats ut till {n} personer. "
                    "Den lär vara bortspelad till i morgon.",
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
            lines = [f"<@{a['discord_id']}> klarade \"{a['text']}\" och får {kr(a['reward'])}." for a in awarded]
            await channel.send(embed=discord.Embed(title="Utmaning klarad", description="\n".join(lines), color=GOLD))

    async def rotate_roles(self, guild: discord.Guild) -> discord.Embed | None:
        """Ger veckans prestationsroller till vinnarna och tar dem från förra veckans innehavare."""
        results = stats.achievement_results(int(time.time()) - WEEK)
        winners = {name: r["discord_id"] if r else None for name, r in results.items()}
        lines, problems = [], []
        for name in stats.ACHIEVEMENT_ROLES:
            winner = winners[name]
            try:
                role = discord.utils.get(guild.roles, name=name)
                legacy = stats.LEGACY_ROLE_NAMES.get(name)
                if role is None and legacy and (old_role := discord.utils.get(guild.roles, name=legacy)):
                    role = await old_role.edit(name=name, reason="Prestationsrollen har bytt namn") or old_role
                if role is None:
                    role = await guild.create_role(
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
            lines.append(role_line(name, results[name]))
        embed = discord.Embed(title="Veckans roller", description="\n".join(lines), color=GOLD)
        if problems:
            embed.set_footer(text=f"Kunde inte dela ut: {', '.join(problems)}. Boten behöver Manage Roles och en roll ovanför dessa.")
        return embed

    def challenges_embed(self, week: str, since: int, until: int, announce: bool = False) -> discord.Embed:
        progress = stats.challenge_progress(week, since, until)
        title = f"Veckans utmaningar ({week})"
        embed = discord.Embed(
            title=title, color=COLOR,
            description="Nya utmaningar för veckan. Klarar du en får du pengarna direkt."
            if announce else f"Avgörs söndag kväll. Senast kontrollerat <t:{int(time.time())}:R>.",
        )
        for ch in progress:
            done = [m for m in ch["members"] if m["done"]]
            if announce:
                value = f"Belöning: {kr(ch['reward'])}"
            else:
                # Alla visas, även de på noll: så syns det vem som inte ens försöker
                footer = f"Belöning: {kr(ch['reward'])}" + (f", klarad av {len(done)}" if done else "")
                lines = []
                for m in ch["members"]:
                    line = f"<@{m['discord_id']}>: {min(m['progress'], ch['goal'])}/{ch['goal']}" + (" (klar)" if m["done"] else "")
                    if sum(len(x) + 1 for x in lines) + len(line) + len(footer) + 40 > 1024:  # Discords fältgräns
                        lines.append(f"… och {len(ch['members']) - len(lines)} till")
                        break
                    lines.append(line)
                value = "\n".join(lines or ["Ingen har länkat något konto än."]) + "\n" + footer
            embed.add_field(name=ch["text"], value=value, inline=False)
        return embed

    # --- kommandon -------------------------------------------------------------------

    @app_commands.command(name="satsa", description="Betta kronor på någons nästa match")
    @app_commands.describe(
        medlem="Vems nästa match du bettar på",
        utfall="Vinst, förlust eller över/under på deaths, kills eller matchlängd (se /odds för linjerna)",
        belopp="Hur mycket du satsar",
    )
    async def bet(
        self,
        interaction: discord.Interaction,
        medlem: discord.Member,
        utfall: Literal[
            "vinst", "förlust", "över deaths", "under deaths", "över kills", "under kills", "lång match", "kort match"
        ],
        belopp: app_commands.Range[int, stats.MIN_STAKE, 1_000_000],
    ):
        kind, outcome = OUTCOMES[utfall]
        try:
            bet = stats.place_bet(interaction.user.id, medlem.id, outcome, belopp, kind=kind)
        except stats.BetError as e:
            await interaction.response.send_message(str(e), ephemeral=True)
            return
        what = stats.bet_text(kind, outcome, bet["line"])
        await interaction.response.send_message(
            f"Bet lagt: {interaction.user.mention} satsar {kr(belopp)} på {what} för {medlem.mention} "
            f"i nästa match. Odds {bet['odds']:.2f}, möjlig utbetalning {kr(bet['payout'])}. "
            f"Kvar på kontot: {kr(bet['balance'])}.\n*Matcher som redan pågår räknas inte. Spelas ingen match inom ett dygn får du tillbaka pengarna.*",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="plånbok", description="Hur mycket kronor du har, och vem som är rikast")
    @app_commands.describe(medlem="Vems plånbok (standard: du själv)")
    async def wallet(self, interaction: discord.Interaction, medlem: discord.Member | None = None):
        target = medlem or interaction.user
        embed = discord.Embed(title=f"Plånbok: {target.display_name}", color=GOLD)
        embed.description = f"Saldo: **{kr(stats.balance(target.id))}**"
        mine = [b for b in stats.open_bets() if b["bettor_id"] == target.id]
        if mine:
            embed.add_field(
                name="Öppna bets",
                value="\n".join(bet_summary(b) for b in mine)[:1024],
                inline=False,
            )
        embed.add_field(
            name="Rikast på servern",
            value="\n".join(f"{i}. <@{r['discord_id']}>: {kr(r['balance'])}" for i, r in enumerate(stats.richest(5), 1)),
            inline=False,
        )
        embed.set_footer(text=f"Alla börjar med {kr(stats.START_BALANCE)}. Veckopeng på {kr(stats.WEEKLY_ALLOWANCE)} varje måndag.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="bets", description="Alla öppna bets")
    async def open_bets(self, interaction: discord.Interaction):
        bets = stats.open_bets()
        if not bets:
            await interaction.response.send_message("Inga öppna bets. Alla är försiktiga för en gångs skull.")
            return
        lines = [f"<@{b['bettor_id']}>: {bet_summary(b)}, lagt <t:{b['placed_at']}:R>" for b in bets]
        await interaction.response.send_message(
            embed=discord.Embed(title="Öppna bets", description="\n".join(lines)[:4000], color=GOLD)
        )

    @app_commands.command(name="odds", description="Linjer och odds för någons nästa match")
    @app_commands.describe(medlem="Vems odds (standard: du själv)")
    async def odds(self, interaction: discord.Interaction, medlem: discord.Member | None = None):
        target = medlem or interaction.user
        account = stats.get_account(target.id)
        if not account:
            await interaction.response.send_message(
                f"{target.display_name} har inte länkat något konto, så det finns inget att betta på.", ephemeral=True
            )
            return
        embed = discord.Embed(
            title=f"Odds: {target.display_name}",
            description="Gäller nästa match som startar efter att du bettat. Linjerna bygger på senaste 30 dagarna, "
            "så de flyttar sig när formen gör det. Linjen låses när du lägger ditt bet.",
            color=GOLD,
        )
        for m in stats.bet_menu(account):
            if m["kind"] == "win":
                value = f"Vinst {m['yes']:.2f} · förlust {m['no']:.2f}"
            elif m["kind"] == "length":
                value = f"Linje {m['line']:g} min: lång match {m['yes']:.2f} · kort match {m['no']:.2f}"
            else:
                value = f"Linje {m['line']:g}: över {m['yes']:.2f} · under {m['no']:.2f}"
            embed.add_field(name=MARKET_NAMES[m["kind"]], value=value, inline=False)
        embed.set_footer(text="Betta med /satsa. På dig själv får du inte betta på förlust, över deaths eller under kills.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="utmaningar", description="Veckans utmaningar och hur det går")
    async def challenges(self, interaction: discord.Interaction):
        week, since, until = week_bounds()
        await interaction.response.send_message(embed=self.challenges_embed(week, since, until))


async def setup(bot):
    await bot.add_cog(Economy(bot))
