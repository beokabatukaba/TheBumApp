import asyncio
import io
import os
import logging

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


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

async def _tts_source(interaction: discord.Interaction, text: str) -> discord.FFmpegPCMAudio | None:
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
                voice=VOICE_NAME,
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
    async def sheme(self, interaction: discord.Interaction):
        await interaction.response.send_message("Have mercy on Shem.", ephemeral=True)
        async with interaction.channel.typing():
            text = getShem()
            source = await _tts_source(interaction, text)
        if source is None:
            return
        await send_chunked_message(interaction.channel, text)
        await self.speak_praise(interaction, source)

    @app_commands.command(name="shemme", description="A double reading from the Holy Text.")
    async def shemme(self, interaction: discord.Interaction):
        await interaction.response.send_message("Have mercy on Shem.", ephemeral=True)
        async with interaction.channel.typing():
            text = getShemm()
            source = await _tts_source(interaction, text)
        if source is None:
            return
        await send_chunked_message(interaction.channel, text)
        await self.speak_praise(interaction, source)

    @app_commands.command(name="yee_e", description="Hear ye, hear ye.")
    async def yee_e(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            f"Hear ye, hear ye, for this is the word of our lord.\nUsing voice: {VOICE_NAME}",
            ephemeral=True,
        )
        async with interaction.channel.typing():
            text = getYee()
            source = await _tts_source(interaction, text)
        if source is None:
            return
        await send_chunked_message(interaction.channel, text)
        await self.speak_praise(interaction, source)

    @app_commands.command(name="yeee_e", description="The sacred progenitor scripture.")
    async def yeee_e(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            "Open your ears for the sacred progenitor scripture.", ephemeral=True
        )
        async with interaction.channel.typing():
            text = getYeee()
            source = await _tts_source(interaction, text)
        if source is None:
            return
        await send_chunked_message(interaction.channel, text)
        await self.speak_praise(interaction, source)

    @app_commands.command(name="bee_e", description="Say your dumb shit via Piper TTS.")
    async def bee_e(self, interaction: discord.Interaction, text: str):
        await interaction.response.send_message(
            "Fine, I guess I'll say your dumb shit.", ephemeral=True
        )
        async with interaction.channel.typing():
            source = await _tts_source(interaction, text)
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
