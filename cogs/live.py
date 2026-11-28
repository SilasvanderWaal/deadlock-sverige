"""Live: matchresultatflöde med statistik, rankförändringar och /spelar-nu.

Flödet kör bara när MATCH_CHANNEL_ID är satt. /spelar-nu är det enda kommandot som frågar API:et direkt,
eftersom pågående matcher inte går att läsa ur databasen.
"""
import asyncio
import logging
import time
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

import profile_sync
import stats
from config import settings
from deadlock_api import MATCH_MODE_NAMES, rank_image_url
from embeds import hero_label

log = logging.getLogger(__name__)

WIN_COLOR, LOSS_COLOR, RANK_COLOR = 0x2E7D32, 0x8B0000, 0xB8860B
DETAILS_WAIT_S = 3600  # så länge väntar vi på detaljstatistik innan grundsiffrorna postas
BAD_DEATHS, BAD_KD = 10, 0.5


def num(n: int) -> str:
    """64902 -> '64.9k' (punkt som i resten av boten, t.ex. K/D 1.80)."""
    return f"{n / 1000:.1f}k" if abs(n) >= 1000 else str(n)


def clock(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def player_lines(p: dict, d: dict | None, duration_s: int) -> str:
    """Statistikrader för en medlem. `d` är detaljstatistik från metadata, eller None om den saknas."""
    kd = p["kills"] / max(p["deaths"], 1)
    lines = [f"<@{p['discord_id']}>", f"K/D/A **{p['kills']}/{p['deaths']}/{p['assists']}** (K/D {kd:.2f})"]
    minutes = max(duration_s / 60, 1)
    souls = d["net_worth"] if d else p["net_worth"]
    lines.append(f"Souls {num(souls)} ({souls / minutes:.0f}/min)")
    if d:
        lines.append(f"Hero damage {num(d['player_damage'])} · Damage taken {num(d['damage_taken'])} · Healing {num(d['healing'])}")
        extra = f"Last hits {d['last_hits']} · Denies {d['denies']}"
        if d["accuracy"] is not None:
            extra += f" · Accuracy {100 * d['accuracy']:.0f} %"
        lines.append(extra)
    return "\n".join(lines)


def add_missing_players(group: dict, details: dict, discord_ids: dict[int, int]) -> None:
    """Lägger till medlemmar i samma lag som metadata känner till men vars matchhistorik inte kommit in än.

    Varje medlems historik når API:et separat, ibland med timmars mellanrum. Utan detta postas en stack
    med bara den medlem vars historik råkade komma först, och (match, lag) markeras sedan som postad.
    """
    present = {p["account_id"] for p in group["players"]}
    for acc, d in details.get("players", {}).items():
        if acc in present or acc not in discord_ids or d.get("team") != group["team"]:
            continue
        group["players"].append({
            "discord_id": discord_ids[acc], "account_id": acc,
            **{k: d[k] for k in ("hero_id", "kills", "deaths", "assists", "net_worth")},
        })


def verdict(group: dict) -> str:
    if group["won"]:
        return "Förbundet noterar en vinst. Den har arkiverats som avvikelse."
    worst = max(group["players"], key=lambda p: (p["deaths"], -p["kills"]))
    kd = worst["kills"] / max(worst["deaths"], 1)
    if worst["deaths"] >= BAD_DEATHS or kd < BAD_KD:
        return (
            f"**Förlustärende {datetime.now().year}/{group['match_id'] % 10000:04d}**: "
            f"{worst['deaths']} dödsfall, <@{worst['discord_id']}>. Ärendet är under utredning."
        )
    return "Förlust registrerad. Styrelsen har tagit del av den och går vidare med sitt liv."


def match_embed(group: dict, details: dict | None, heroes: dict[int, str]) -> discord.Embed:
    duration = (details or {}).get("duration_s") or group["duration_s"]
    mode = (details or {}).get("match_mode") or MATCH_MODE_NAMES.get(group["match_mode"], "Match")
    title = f"{'Vinst' if group['won'] else 'Förlust'}: {mode}, {clock(duration)}"
    embed = discord.Embed(
        title=title, description=verdict(group), color=WIN_COLOR if group["won"] else LOSS_COLOR,
        timestamp=datetime.fromtimestamp(group["start_time"] + duration, tz=timezone.utc),
    )
    players = (details or {}).get("players", {})
    for p in sorted(group["players"], key=lambda p: -(p["kills"] + p["assists"])):
        embed.add_field(
            name=hero_label(heroes, p["hero_id"]),
            value=player_lines(p, players.get(p["account_id"]), duration),
            inline=len(group["players"]) > 1,
        )
    if len(group["players"]) > 1 and players:
        top = max(group["players"], key=lambda p: players.get(p["account_id"], {}).get("player_damage", 0))
        embed.add_field(name="Protokollanteckning", value=f"Mest hero damage i stacken: <@{top['discord_id']}>.", inline=False)
    footer = f"Match {group['match_id']}"
    if not players:
        footer += " · Detaljstatistik saknades i API:et"
    embed.set_footer(text=footer)
    return embed


def rank_message(change: dict) -> str:
    old, new = change["old"], change["new"]
    who = f"<@{change['discord_id']}>"
    if not old and new:
        return (
            f"**Kalibreringen är avslutad.** Efter noggrann prövning placeras {who} i **{stats.rank_label(new)}**. "
            "Styrelsen gratulerar, eller beklagar, beroende på förväntningarna."
        )
    if old and not new:
        return f"{who} har förlorat sin rank. Styrelsen avstår från kommentar."
    if new > old:
        return f"Styrelsen noterar att {who} befordrats från {stats.rank_label(old)} till **{stats.rank_label(new)}**. Beslutet kan inte överklagas."
    return f"{who} har degraderats från {stats.rank_label(old)} till **{stats.rank_label(new)}**. Ärendet har arkiverats under § 7, Tyngdlagen."


class Live(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.feed_loop.change_interval(minutes=settings.match_feed_minutes)
        if settings.match_channel_id:
            self.feed_loop.start()

    async def cog_unload(self):
        self.feed_loop.cancel()

    async def _channel(self):
        cid = settings.match_channel_id
        return self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)

    @tasks.loop(minutes=10)
    async def feed_loop(self):
        """Hämtar historik och rank, postar nya matcher och rankförändringar."""
        members = stats.all_members()
        account_ids = [r["account_id"] for r in members]
        changed = []  # medlemmar med ny match: deras profilpost uppdateras direkt, inte först vid nästa stora jobb
        for row in members:
            acc = row["account_id"]
            before = stats.totals(acc)["games"]
            try:
                await stats.refresh_history(self.bot.api, acc)
            except Exception:
                log.exception("Matchflöde: historik misslyckades för %s", acc)
            if stats.totals(acc)["games"] != before:  # även en sen, äldre match räknas
                changed.append(row["discord_id"])
            await asyncio.sleep(1)
        await stats.refresh_ranks(self.bot.api, account_ids)
        changed += [c["discord_id"] for c in stats.rank_changes() if c["discord_id"] not in changed]
        guild = self.bot.home_guild()
        for discord_id in changed:
            await profile_sync.sync_by_id(self.bot, guild, discord_id)
        try:
            channel = await self._channel()
            await self.post_matches(channel, account_ids)
            await self.post_rank_changes(channel)
        except discord.Forbidden:
            log.error("Matchflöde: saknar behörighet i kanal %s", settings.match_channel_id)
        except Exception:
            log.exception("Matchflödet misslyckades")

    @feed_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    async def post_matches(self, channel, account_ids: list[int]) -> None:
        groups = stats.unposted_matches()
        if not groups:
            return
        try:
            details = await self.bot.api.match_details(sorted({g["match_id"] for g in groups}), account_ids)
        except Exception:
            log.exception("Matchflöde: detaljstatistik misslyckades, postar grundsiffror där tiden gått ut")
            details = {}
        heroes = await self.bot.api.hero_names()
        discord_ids = {r["account_id"]: r["discord_id"] for r in stats.all_members()}
        now = int(time.time())
        for g in groups:
            d = details.get(g["match_id"])
            ended = g["start_time"] + g["duration_s"]
            if d is None and now - ended < DETAILS_WAIT_S:
                continue  # API:et har inte analyserat matchen än: försök igen nästa varv
            if d:
                add_missing_players(g, d, discord_ids)
            await channel.send(embed=match_embed(g, d, heroes))
            stats.mark_match_posted(g["match_id"], g["team"])

    async def post_rank_changes(self, channel) -> None:
        for change in stats.rank_changes():
            embed = discord.Embed(description=rank_message(change), color=RANK_COLOR)
            image = rank_image_url(change["new"])
            if image:
                embed.set_thumbnail(url=image)
            await channel.send(embed=embed)
            stats.mark_rank_announced(change["account_id"], change["new"])

    @app_commands.command(name="spelar-nu", description="Vilka medlemmar spelar just nu, och när spelade resten senast?")
    async def playing_now(self, interaction: discord.Interaction):
        await interaction.response.defer()
        members = stats.all_members()
        by_account = {r["account_id"]: r["discord_id"] for r in members}
        try:
            live = await self.bot.api.active_matches(list(by_account))
        except Exception:
            log.exception("Aktiva matcher misslyckades")
            live = None
        heroes = await self.bot.api.hero_names()
        embed = discord.Embed(title="Närvarorapport", color=LOSS_COLOR)
        live_ids = set()
        if live:
            lines = []
            for m in live:
                minutes = max(int(time.time()) - m["start_time"], 0) // 60
                for p in m["players"]:
                    live_ids.add(by_account[p["account_id"]])
                    team = p["team"] if p["team"] in (0, 1) else None
                    souls = m["net_worth"][team] - m["net_worth"][1 - team] if team is not None else 0
                    if souls > 0:
                        lead = f"laget leder med {num(souls)} souls"
                    elif souls < 0:
                        lead = f"laget ligger under med {num(-souls)} souls"
                    else:
                        lead = "jämnt"
                    lines.append(
                        f"<@{by_account[p['account_id']]}>: {hero_label(heroes, p['hero_id'])}, {m['match_mode']}, "
                        f"{minutes} min in, {lead}"
                    )
            embed.add_field(name="I match just nu", value="\n".join(lines), inline=False)
        recent = [r for r in stats.last_played() if r["discord_id"] not in live_ids]
        if recent:
            embed.add_field(
                name="Senast spelat",
                value="\n".join(
                    f"<@{r['discord_id']}>: <t:{r['ended_at']}:R>, {hero_label(heroes, r['hero_id'])} "
                    f"({'vinst' if r['won'] else 'förlust'})"
                    for r in recent[:15]
                ),
                inline=False,
            )
        if live is None:
            embed.description = "API:et svarade inte om pågående matcher. Arkivet nedan gäller ändå."
        elif not live:
            embed.description = "Ingen medlem syns i en pågående match. Förbundet ser bara matcher i spelets Watch-flik (topp 200)."
        await interaction.followup.send(embed=embed)


async def setup(bot):
    await bot.add_cog(Live(bot))
