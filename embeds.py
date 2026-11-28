"""Delad presentation av en medlems akt (används av /profil och forumposterna)."""
import discord

import stats
from deadlock_api import rank_image_url


def hero_label(heroes: dict[int, str], hero_id) -> str:
    return heroes.get(hero_id) or f"Hjälte #{hero_id}"


def profile_embed(name: str, mention: str, p: dict, heroes: dict[int, str], color: int = 0x8B0000) -> discord.Embed:
    t = p["total"]
    games = t["games"]
    embed = discord.Embed(title=f"Akt: {name}", description=mention, color=color)
    embed.add_field(name="Rank", value=stats.rank_label(p["badge"]))
    image = rank_image_url(p["badge"])
    if image:
        embed.set_thumbnail(url=image)
    if games:
        winrate = round(100 * t["wins"] / games)
        kd = t["kills"] / max(t["deaths"], 1)
        embed.add_field(name="Vinstprocent", value=f"{winrate} %")
        embed.add_field(name="Matcher", value=f"{games} ({t['wins']} V / {games - t['wins']} F)")
        embed.add_field(name="K/D/A", value=f"{t['kills']}/{t['deaths']}/{t['assists']} (K/D {kd:.2f})")
        streak = p.get("streak", 0)
        if streak >= 2:
            embed.add_field(name="Streak", value=f"{streak} vinster i rad")
        elif streak <= -2:
            embed.add_field(name="Streak", value=f"{-streak} förluster i rad")
        mains = [
            f"{hero_label(heroes, h['hero_id'])}: {h['games']} matcher, {round(100 * h['wins'] / h['games'])} % vinster"
            for h in p["heroes"]
        ]
        embed.add_field(name="Mains", value="\n".join(mains), inline=False)
    else:
        embed.description += "\nInga matcher i arkivet. Antingen ett rent samvete eller ett privat konto."
    embed.set_footer(text="Baserat på de matcher förbundet hunnit arkivera.")
    return embed
