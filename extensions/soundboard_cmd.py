"""Native Discord soundboard commands.

/soundboard          - play EVERY soundboard sound in this server at once
/playsound <sound>   - play one soundboard sound from this server
/sounds              - list this server's soundboard sounds

These use Discord's native soundboard API (VoiceChannel.send_sound), not the
bot's own voice stream, so the sounds play as the server's real soundboard
entries and overlap each other in the channel.

Discord requires the bot to be connected to the voice channel, with a voice
state that is not deafened, self-deafened, muted, or suppressed, and to hold
Speak + Use Soundboard in the channel.
"""
import asyncio
import logging
import os
import time
from typing import cast

import discord
from discord import app_commands
from discord.ext import commands

# Spread the burst slightly so a 20+ sound server does not arrive as one
# instantaneous blob. Discord publishes no per-bot cooldown for this endpoint;
# discord.py serialises the rate-limit bucket and retries any 429 on its own.
STAGGER_SECONDS = float(os.getenv("SOUNDBOARD_STAGGER", "0.08"))

# Short-lived per-guild cache of soundboard sounds. Slash-command autocomplete
# fires on every keystroke, and each uncached lookup is a REST call.
_CACHE_TTL = 60.0
_sound_cache: dict[int, tuple[float, list[discord.SoundboardSound]]] = {}


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Soundboard_Commands(bot))


def _find_sound(
    sounds: list[discord.SoundboardSound], wanted: str
) -> discord.SoundboardSound | None:
    needle = (wanted or "").strip().lower()
    if not needle:
        return None
    for sound in sounds:
        if sound.name.lower() == needle:
            return sound
    for sound in sounds:
        if needle in sound.name.lower():
            return sound
    return None


class Soundboard_Commands(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _guild_sounds(
        self, guild: discord.Guild, *, fresh: bool = False
    ) -> list[discord.SoundboardSound]:
        now = time.monotonic()
        cached = _sound_cache.get(guild.id)
        if not fresh and cached and now - cached[0] < _CACHE_TTL:
            return cached[1]
        sounds = await guild.fetch_soundboard_sounds()
        _sound_cache[guild.id] = (now, sounds)
        return sounds

    async def _join(
        self, interaction: discord.Interaction
    ) -> tuple[discord.VoiceClient | None, discord.VoiceChannel | None, str | None]:
        """Join the caller's voice channel. Returns (voice_client, channel, error)."""
        if interaction.guild is None or interaction.guild.me is None:
            return None, None, "This command only works in a server."
        if not isinstance(interaction.user, discord.Member) or interaction.user.voice is None:
            return None, None, "You are not connected to a voice channel."

        channel = interaction.user.voice.channel
        # send_sound() exists only on VoiceChannel; a stage channel rejects the
        # endpoint with error 50024, so say so instead of letting it fail.
        if not isinstance(channel, discord.VoiceChannel):
            return None, None, (
                "Soundboard playback only works in voice channels, not stage channels."
            )

        perms = channel.permissions_for(interaction.guild.me)
        missing = []
        if not perms.connect:
            missing.append("Connect")
        if not perms.speak:
            missing.append("Speak")
        if not perms.use_soundboard:
            missing.append("Use Soundboard")
        if missing:
            return None, None, (
                f"I cannot play sounds in **{channel.name}**: I am missing "
                f"{', '.join(missing)} there. Check the channel or category "
                "permissions for my role."
            )

        for vc in interaction.client.voice_clients:
            if vc.channel == channel:
                logging.info("Already in correct channel.")
                return cast(discord.VoiceClient, vc), channel, None
        for vc in interaction.client.voice_clients:
            await vc.disconnect()

        try:
            vc = await channel.connect(timeout=60.0, reconnect=True)
        except asyncio.TimeoutError:
            return None, None, "Discord did not answer the voice handshake in time."
        logging.info("Connected to %s for soundboard playback.", channel.name)
        return cast(discord.VoiceClient, vc), channel, None

    async def _fire(
        self, channel: discord.VoiceChannel, sound: discord.SoundboardSound
    ) -> tuple[str, str | None]:
        try:
            await channel.send_sound(sound)
            return sound.name, None
        except discord.Forbidden as exc:
            return sound.name, f"forbidden: {exc}"
        except discord.HTTPException as exc:
            return sound.name, f"HTTP {exc.status}: {exc.text}"

    # ------------------------------------------------------------------
    # Autocomplete
    # ------------------------------------------------------------------

    async def _sound_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        guild = interaction.guild
        if guild is None:
            return []
        try:
            sounds = await self._guild_sounds(guild)
        except discord.HTTPException:
            return []
        needle = current.lower().strip()
        return [
            app_commands.Choice(name=sound.name, value=sound.name)
            for sound in sounds
            if needle in sound.name.lower()
        ][:25]

    # ------------------------------------------------------------------
    # Slash commands
    # ------------------------------------------------------------------

    @app_commands.command(
        name="soundboard",
        description="Play every soundboard sound in this server at once.",
    )
    async def soundboard(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        vc, channel, error = await self._join(interaction)
        if error or vc is None or channel is None:
            return await interaction.followup.send(
                error or "Could not join the voice channel.", ephemeral=True
            )

        try:
            sounds = await self._guild_sounds(interaction.guild, fresh=True)
        except discord.HTTPException as exc:
            logging.exception("Failed to fetch soundboard sounds")
            return await interaction.followup.send(
                f"Could not read this server's soundboard: {exc}", ephemeral=True
            )

        playable = [s for s in sounds if s.available]
        skipped = len(sounds) - len(playable)
        if not playable:
            return await interaction.followup.send(
                "This server has no available soundboard sounds.", ephemeral=True
            )

        tasks = []
        for index, sound in enumerate(playable):
            if index and STAGGER_SECONDS:
                await asyncio.sleep(STAGGER_SECONDS)
            tasks.append(asyncio.create_task(self._fire(channel, sound)))
        results = await asyncio.gather(*tasks)

        played = [name for name, err in results if err is None]
        failed = [(name, err) for name, err in results if err is not None]
        for name, err in failed:
            logging.error("Soundboard sound %r failed: %s", name, err)

        summary = f"Played {len(played)} soundboard sound(s) at once."
        if skipped:
            summary += f" Skipped {skipped} unavailable."
        if failed:
            summary += f"\nFailed ({len(failed)}): " + ", ".join(
                f"`{name}`" for name, _ in failed
            )
        await interaction.followup.send(summary, ephemeral=True)

    @app_commands.command(
        name="playsound", description="Play one soundboard sound from this server."
    )
    @app_commands.describe(sound="The soundboard sound to play")
    @app_commands.autocomplete(sound=_sound_autocomplete)
    async def playsound(self, interaction: discord.Interaction, sound: str):
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        if guild is None:
            return await interaction.followup.send(
                "This command only works in a server.", ephemeral=True
            )
        try:
            sounds = await self._guild_sounds(guild)
        except discord.HTTPException as exc:
            logging.exception("Failed to fetch soundboard sounds")
            return await interaction.followup.send(
                f"Could not read this server's soundboard: {exc}", ephemeral=True
            )

        chosen = _find_sound(sounds, sound)
        if chosen is None:
            listing = ", ".join(f"`{s.name}`" for s in sounds[:25]) or "none"
            return await interaction.followup.send(
                f"No soundboard sound named `{sound}`. Available: {listing}",
                ephemeral=True,
            )
        if not chosen.available:
            return await interaction.followup.send(
                f"`{chosen.name}` is currently unavailable (server boost level).",
                ephemeral=True,
            )

        vc, channel, error = await self._join(interaction)
        if error or vc is None or channel is None:
            return await interaction.followup.send(
                error or "Could not join the voice channel.", ephemeral=True
            )

        name, err = await self._fire(channel, chosen)
        if err:
            logging.error("Soundboard sound %r failed: %s", name, err)
            return await interaction.followup.send(
                f"Could not play `{name}`: {err}", ephemeral=True
            )
        await interaction.followup.send(f"Played `{name}`.", ephemeral=True)

    @app_commands.command(
        name="sounds", description="List this server's soundboard sounds."
    )
    async def sounds(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        if guild is None:
            return await interaction.followup.send(
                "This command only works in a server.", ephemeral=True
            )
        try:
            sounds = await self._guild_sounds(guild, fresh=True)
        except discord.HTTPException as exc:
            logging.exception("Failed to fetch soundboard sounds")
            return await interaction.followup.send(
                f"Could not read this server's soundboard: {exc}", ephemeral=True
            )
        if not sounds:
            return await interaction.followup.send(
                "This server has no soundboard sounds.", ephemeral=True
            )
        lines = [
            f"`{s.name}`" + ("" if s.available else " (unavailable)") for s in sounds
        ]
        await interaction.followup.send(
            f"{len(sounds)} soundboard sound(s):\n" + ", ".join(lines),
            ephemeral=True,
        )
