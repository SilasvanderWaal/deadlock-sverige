"""Synkar en medlems Discord-profil mot deras Deadlock-data.

* Rank-badge: en roll per rank-nivå (skapas vid behov), och bara en åt gången.
* Profilpost: ett foruminlägg per medlem i PROFILE_FORUM_ID med rank, statistik och
  de tre mains som forumtaggar.
"""
import hashlib
import json
import logging

import discord

import stats
from config import settings
from embeds import profile_embed

log = logging.getLogger(__name__)

# En färg per rank-nivå (Initiate ... Eternus), spelets egna färger enligt /v1/assets/ranks.
RANK_COLORS = [0x6A3E1E, 0x882355, 0x5C6DAB, 0x719C47, 0xDDA326, 0xEE4F57,
               0xB47FEB, 0x955138, 0x7C7C7C, 0xC39751, 0x5CE9A9]
MAX_FORUM_TAGS = 20  # Discords gräns per forumkanal


async def _ensure_role(guild: discord.Guild, tier: int) -> discord.Role:
    name = stats.RANK_NAMES[tier - 1]
    role = discord.utils.get(guild.roles, name=name)
    if role is None:
        role = await guild.create_role(
            name=name, colour=discord.Colour(RANK_COLORS[tier - 1]), reason="Rank-badge för Deadlock-medlemmar"
        )
    return role


async def _sync_rank_role(guild: discord.Guild, member: discord.Member, badge) -> str:
    tier = stats.rank_tier(badge)
    if tier is None:
        return "Rank-roll: ingen rank än, så inga roller ändrades."
    desired = await _ensure_role(guild, tier)
    rank_names = set(stats.RANK_NAMES)
    stale = [r for r in member.roles if r.name in rank_names and r.id != desired.id]
    if stale:
        await member.remove_roles(*stale, reason="Ny rank")
    if desired not in member.roles:
        await member.add_roles(desired, reason="Rank-badge")
    return f"Rank-roll: {desired.name}"


async def _tags_for(forum: discord.ForumChannel, names: list[str]):
    """Hittar (och skapar vid behov) forumtaggar för hjältenamn. Returnerar (taggar, saknade namn)."""
    known = {t.name.lower(): t for t in forum.available_tags}
    tags, missing = [], []
    for name in names:
        key = name[:20].lower()
        tag = known.get(key)
        if tag is None and len(known) < MAX_FORUM_TAGS:
            try:
                tag = await forum.create_tag(name=name[:20], reason="Main hero")
                known[key] = tag
            except (discord.Forbidden, discord.HTTPException):
                log.warning("Kunde inte skapa forumtagg %r", name)
        (tags if tag else missing).append(tag or name)
    return tags, missing


async def _sync_profile_post(bot, member, p: dict, heroes: dict[int, str]):
    forum = bot.get_channel(settings.profile_forum_id) or await bot.fetch_channel(settings.profile_forum_id)
    if not isinstance(forum, discord.ForumChannel):
        return "Profilpost: PROFILE_FORUM_ID pekar inte på en forumkanal.", None

    names = [heroes[h["hero_id"]] for h in p["heroes"] if h["hero_id"] in heroes]
    tags, missing = await _tags_for(forum, names)
    embed = profile_embed(member.display_name, member.mention, p, heroes)
    title = member.display_name[:100]

    thread = None
    post = stats.get_profile_post(member.id)
    if post and post["thread_id"]:
        try:
            thread = await bot.fetch_channel(post["thread_id"])
        except (discord.NotFound, discord.Forbidden):
            thread = None

    if thread is None:
        created = await forum.create_thread(
            name=title, embed=embed, applied_tags=tags[:5], auto_archive_duration=10080,
            reason="Profilpost för Deadlock-medlem",
        )
        thread, action = created.thread, "skapad"
    else:
        await thread.edit(name=title, archived=False, applied_tags=tags[:5])
        starter = await thread.fetch_message(thread.id)  # forumpostens första meddelande har trådens id
        await starter.edit(embed=embed)
        action = "uppdaterad"

    note = f"Profilpost: {action}"
    if missing:
        note += f" (saknar tagg för {', '.join(missing)}: forumet har max {MAX_FORUM_TAGS} taggar eller så saknas behörighet)"
    return note, thread.id


async def sync_member(bot, guild: discord.Guild, member: discord.Member, force: bool = False) -> list[str]:
    """Returnerar en lista med statusrader. Tom lista = inget behövde göras."""
    account_id = stats.get_account(member.id)
    if not account_id:
        return []
    stats.set_display_name(member.id, member.display_name)  # hemsidan har ingen kontakt med Discord
    p = stats.profile(account_id)
    heroes = await bot.api.hero_names()
    # Fingeravtryck av allt profilposten bygger på (matcher, K/D/A, streak, mains, rank, namn): en ny match ändrar
    # det alltid, så posten uppdateras efter varje match men inte i onödan.
    shown = {"profile": p, "name": member.display_name}
    state = hashlib.sha1(json.dumps(shown, sort_keys=True, default=str).encode()).hexdigest()[:16]
    post = stats.get_profile_post(member.id)
    if not force and post and post["state"] == state:
        return []

    notes, ok, thread_id = [], True, None
    try:
        notes.append(await _sync_rank_role(guild, member, p["badge"]))
    except discord.Forbidden:
        ok = False
        notes.append("Rank-roll: saknar behörighet. Ge boten *Manage Roles* och flytta botens roll över rank-rollerna.")
    except discord.HTTPException:
        ok = False
        log.exception("Rank-roll misslyckades")
        notes.append("Rank-roll: Discord svarade med fel, försöker igen vid nästa uppdatering.")

    if settings.profile_forum_id:
        try:
            note, thread_id = await _sync_profile_post(bot, member, p, heroes)
            notes.append(note)
        except discord.Forbidden:
            ok = False
            notes.append("Profilpost: saknar behörighet i forumkanalen (skicka inlägg, skapa trådar, hantera kanal för taggar).")
        except discord.HTTPException:
            ok = False
            log.exception("Profilpost misslyckades")
            notes.append("Profilpost: Discord svarade med fel (kräver forumet en tagg och saknas den?).")
    elif force:
        notes.append("Profilpost: ingen forumkanal är inställd (PROFILE_FORUM_ID saknas). Säg till den som driver boten.")

    if ok:
        stats.set_profile_post(member.id, thread_id, state)
    return notes


async def sync_by_id(bot, guild: discord.Guild | None, discord_id: int) -> None:
    """Bakgrundsjobbens väg in: slår upp medlemmen och synkar. Fel loggas men stoppar inget."""
    if guild is None:
        return
    try:
        member = guild.get_member(discord_id) or await guild.fetch_member(discord_id)
        await sync_member(bot, guild, member)
    except discord.NotFound:
        log.info("Medlem %s finns inte kvar på servern", discord_id)
    except Exception:
        log.exception("Profilsynk misslyckades för %s", discord_id)
