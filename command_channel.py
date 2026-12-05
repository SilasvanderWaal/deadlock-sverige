"""Kommandokanalen: slash-kommandon körs bara i COMMAND_CHANNEL_ID (och trådar i den).

Används från ForbundTree.interaction_check i bot.py, så att regeln gäller alla kommandon utan att varje cog bryr
sig. Utanför kanalen svarar boten bara den som körde kommandot (ephemeral) med en länk till rätt kanal.
"""
import discord


def redirect_text(interaction: discord.Interaction, channel_id: int | None) -> str | None:
    """Svaret till den som kör ett kommando i fel kanal, eller None om kommandot får köras här.

    Tillåtet: ingen kommandokanal inställd, direktmeddelanden, kommandokanalen och trådar i den, autocomplete
    (annars blir förslagslistan tom innan kommandot ens körts), och moderatorer (Hantera meddelanden), som till
    exempel behöver posta `/matchdata publicera:True` i en infokanal för att fästa den.
    """
    if not channel_id or interaction.guild is None:
        return None
    if interaction.type != discord.InteractionType.application_command:
        return None
    channel = interaction.channel
    if interaction.channel_id == channel_id or getattr(channel, "parent_id", None) == channel_id:
        return None
    if interaction.permissions.manage_messages:
        return None
    return f"Kommandon körs i <#{channel_id}>, så slipper resten av servern se din K/D. Kör det där i stället."
