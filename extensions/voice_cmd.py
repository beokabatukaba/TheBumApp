import asyncio
import io
import os
import logging
from pathlib import Path

import discord
from discord.ext import commands
from discord import app_commands

from utils import getShem, getShemm, getYee, getYeee, send_chunked_message
from resources.constants import *
from wyoming_client import wyoming_tts

# ---------------------------------------------------------------------------
# Configuration — override via environment variables if needed
# ---------------------------------------------------------------------------

VOICE_NAME  = os.getenv("PIPER_VOICE", "en_US-PordanJetersonMoM2017-stg2-ep986-medium")
PIPER_HOST  = os.getenv("PIPER_HOST",  "127.0.0.1")
PIPER_PORT  = int(os.getenv("PIPER_PORT", "10200"))
TTS_TIMEOUT = float(os.getenv("TTS_TIMEOUT", "30"))

# Directory the Piper container mounts as /data. Only voices found here are
# offered, so a mistyped argument can never send the server off to download a
# model or point it at an arbitrary path.
PIPER_DATA_DIR = os.getenv("PIPER_DATA_DIR", "/home/christotron/project_GLaDOS/piper/data")

VOICE_ARG_HELP = (
    "Voice to speak with, from the piper data dir "
    f"(default: {VOICE_NAME})"
)


# ---------------------------------------------------------------------------
# Voice selection
# ---------------------------------------------------------------------------

def _available_voices() -> list[tuple[str, float]]:
    """(voice name, mtime) for every deployable voice, newest first."""
    try:
        voices = [
            (path.name[: -len(".onnx")], path.stat().st_mtime)
            for path in Path(PIPER_DATA_DIR).glob("*.onnx")
            if Path(f"{path}.json").exists()
        ]
    except OSError:
        return []
    # Newest first: a freshly exported epoch is what you usually want to try.
    return sorted(voices, key=lambda item: item[1], reverse=True)


def _resolve_voice(requested: str | None) -> tuple[str | None, str | None]:
    """Map a Discord-supplied voice argument onto a loadable voice name.

    Returns (voice_name, error). No argument keeps the PIPER_VOICE default.
    """
    if not requested or not requested.strip():
        return VOICE_NAME, None

    wanted = requested.strip()
    for suffix in (".onnx.json", ".onnx"):
        if wanted.lower().endswith(suffix):
            wanted = wanted[: -len(suffix)]
            break

    names = [name for name, _ in _available_voices()]
    for name in names:
        if name.lower() == wanted.lower():
            return name, None

    listing = ", ".join(f"`{name}`" for name in names[:8]) or "no voices found in the data dir"
    return None, f"No voice named `{requested.strip()}`. Available: {listing}"


async def _voice_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    needle = current.lower().strip()
    return [
        app_commands.Choice(name=name, value=name)
        for name, _ in _available_voices()
        if needle in name.lower()
    ][:25]


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

async def _tts_source(
    interaction: discord.Interaction, text: str, voice: str | None = None
) -> discord.FFmpegPCMAudio | None:
    """
    Call Wyoming Piper and wrap the returned WAV bytes in an FFmpegPCMAudio
    source ready for Discord playback.

    Returns None (after informing the user) on timeout or synthesis failure,
    so a Piper outage surfaces as a readable message instead of a silent hang.
    """
    try:
        wav_bytes = await asyncio.wait_for(
            wyoming_tts(
                text,
                host=PIPER_HOST,
                port=PIPER_PORT,
                voice=voice or VOICE_NAME,
            ),
            timeout=TTS_TIMEOUT,
        )
    except asyncio.TimeoutError:
        logging.error("Piper synthesis timed out after %.0fs", TTS_TIMEOUT)
        await interaction.followup.send(
            f"Piper did not respond within {TTS_TIMEOUT:.0f}s.", ephemeral=True
        )
        return None
    except Exception as e:
        logging.exception("Piper synthesis failed")
        await interaction.followup.send(f"TTS failed: {e}", ephemeral=True)
        return None
    buf = io.BytesIO(wav_bytes)
    buf.seek(0)
    return discord.FFmpegPCMAudio(buf, pipe=True)


# ---------------------------------------------------------------------------
# Cog setup
# ---------------------------------------------------------------------------

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Voice_Commands(bot))


class Voice_Commands(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def yeejoin(self, interaction: discord.Interaction):
        """Join the user's current voice channel (or reuse an existing connection)."""
        channel = interaction.user.voice.channel if interaction.user.voice else None
        if not channel:
            await interaction.channel.send("You are not connected to a voice channel.")
            return None

        # Discord silently ignores voice-state requests for channels the bot
        # cannot see or connect to (the handshake then hangs until timeout),
        # so check permissions up front and say so instead.
        guild = interaction.guild
        me = guild.me if guild is not None else None
        if me is None:
            await interaction.channel.send("This command only works in a server.")
            return None
        perms = channel.permissions_for(me)
        if not perms.connect or not perms.speak:
            await interaction.channel.send(
                f"I cannot join **{channel.name}**: I am missing the Connect/Speak "
                "permission there. Check the channel or category permissions for my role."
            )
            return None

        if interaction.client.voice_clients:
            if channel in [vc.channel for vc in interaction.client.voice_clients]:
                logging.info("Already in correct channel.")
                return interaction.client.voice_clients[0]
            else:
                await interaction.client.voice_clients[0].disconnect()

        logging.info("Connecting to new channel.")
        return await channel.connect(timeout=60.0, reconnect=True)

    async def speak_praise(self, interaction: discord.Interaction, source: discord.FFmpegPCMAudio):
        """Join voice and play an audio source."""
        logging.info("Joining voice channel…")
        voice_client = await self.yeejoin(interaction)
        if voice_client is None:
            return
        logging.info("Speaking praise…")
        if voice_client.is_playing():
            await interaction.followup.send(
                "I am already speaking. Try again when this reading finishes.",
                ephemeral=True,
            )
            return
        voice_client.play(
            source,
            after=lambda e: logging.error("Player error: %s", e) if e else None,
        )

    # ------------------------------------------------------------------
    # Slash commands
    # ------------------------------------------------------------------

    @app_commands.command(name="sheme", description="A reading from the Holy Text.")
    @app_commands.describe(voice=VOICE_ARG_HELP)
    @app_commands.autocomplete(voice=_voice_autocomplete)
    async def sheme(self, interaction: discord.Interaction, voice: str | None = None):
        selected, error = _resolve_voice(voice)
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        note = f"\nUsing voice: `{selected}`" if voice else ""
        await interaction.response.send_message(f"Have mercy on Shem.{note}", ephemeral=True)
        async with interaction.channel.typing():
            text = getShem()
            source = await _tts_source(interaction, text, selected)
        if source is None:
            return
        await send_chunked_message(interaction.channel, text)
        await self.speak_praise(interaction, source)

    @app_commands.command(name="shemme", description="A double reading from the Holy Text.")
    @app_commands.describe(voice=VOICE_ARG_HELP)
    @app_commands.autocomplete(voice=_voice_autocomplete)
    async def shemme(self, interaction: discord.Interaction, voice: str | None = None):
        selected, error = _resolve_voice(voice)
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        note = f"\nUsing voice: `{selected}`" if voice else ""
        await interaction.response.send_message(f"Have mercy on Shem.{note}", ephemeral=True)
        async with interaction.channel.typing():
            text = getShemm()
            source = await _tts_source(interaction, text, selected)
        if source is None:
            return
        await send_chunked_message(interaction.channel, text)
        await self.speak_praise(interaction, source)

    @app_commands.command(name="yee_e", description="Hear ye, hear ye.")
    @app_commands.describe(voice=VOICE_ARG_HELP)
    @app_commands.autocomplete(voice=_voice_autocomplete)
    async def yee_e(self, interaction: discord.Interaction, voice: str | None = None):
        selected, error = _resolve_voice(voice)
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        await interaction.response.send_message(
            f"Hear ye, hear ye, for this is the word of our lord.\nUsing voice: {selected}",
            ephemeral=True,
        )
        async with interaction.channel.typing():
            text = getYee()
            source = await _tts_source(interaction, text, selected)
        if source is None:
            return
        await send_chunked_message(interaction.channel, text)
        await self.speak_praise(interaction, source)

    @app_commands.command(name="yeee_e", description="The sacred progenitor scripture.")
    @app_commands.describe(voice=VOICE_ARG_HELP)
    @app_commands.autocomplete(voice=_voice_autocomplete)
    async def yeee_e(self, interaction: discord.Interaction, voice: str | None = None):
        selected, error = _resolve_voice(voice)
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        note = f"\nUsing voice: `{selected}`" if voice else ""
        await interaction.response.send_message(
            f"Open your ears for the sacred progenitor scripture.{note}", ephemeral=True
        )
        async with interaction.channel.typing():
            text = getYeee()
            source = await _tts_source(interaction, text, selected)
        if source is None:
            return
        await send_chunked_message(interaction.channel, text)
        await self.speak_praise(interaction, source)

    @app_commands.command(name="bee_e", description="Say your dumb shit via Piper TTS.")
    @app_commands.describe(voice=VOICE_ARG_HELP)
    @app_commands.autocomplete(voice=_voice_autocomplete)
    async def bee_e(self, interaction: discord.Interaction, text: str, voice: str | None = None):
        selected, error = _resolve_voice(voice)
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        note = f"\nUsing voice: `{selected}`" if voice else ""
        await interaction.response.send_message(
            f"Fine, I guess I'll say your dumb shit.{note}", ephemeral=True
        )
        async with interaction.channel.typing():
            source = await _tts_source(interaction, text, selected)
        if source is None:
            return
        await send_chunked_message(interaction.channel, text)
        await self.speak_praise(interaction, source)

    @app_commands.command(name="yeevolume", description="Change the playback volume.")
    async def yeevolume(self, interaction: discord.Interaction, volume: int):
        # Interaction has no .voice_client in this discord.py build; use the
        # client's voice_clients list like the rest of the codebase.
        voice_client = interaction.client.voice_clients[0] if interaction.client.voice_clients else None
        if voice_client is None or voice_client.source is None:
            return await interaction.response.send_message(
                "Not connected to a voice channel, or nothing is playing.", ephemeral=True
            )
        if not isinstance(voice_client.source, discord.PCMVolumeTransformer):
            voice_client.source = discord.PCMVolumeTransformer(voice_client.source)
        voice_client.source.volume = max(0.0, min(3.0, volume / 100))
        await interaction.response.send_message(f"Changed volume to {volume}%.", ephemeral=True)

    @app_commands.command(name="yeestop", description="Stop playback and disconnect.")
    async def yeestop(self, interaction: discord.Interaction):
        await interaction.response.send_message("Aww :(.", ephemeral=True)
        if interaction.client.voice_clients:
            logging.info("Discovered existing voice client. Stopping.")
            interaction.client.voice_clients[0].stop()
