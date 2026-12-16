"""TTS backend routing for TheBumApp.

Piper voices are served by the Wyoming piper container (default :10200).
Qwen3-TTS voices are served by the local audio.cpp server (default :10400)
and are selected by voice names with the ``qwen3-`` prefix.
"""

import asyncio
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from wyoming_client import wyoming_tts

PIPER_HOST = os.getenv("PIPER_HOST", "127.0.0.1")
PIPER_PORT = int(os.getenv("PIPER_PORT", "10200"))
PIPER_DATA_DIR = os.getenv("PIPER_DATA_DIR", "/home/christotron/project_GLaDOS/piper/data")

QWEN_TTS_URL = os.getenv("QWEN_TTS_URL", "http://127.0.0.1:10400").rstrip("/")
QWEN_TTS_MODEL = os.getenv("QWEN_TTS_MODEL", "qwen3-custom")
QWEN_TTS_TIMEOUT = float(os.getenv("QWEN_TTS_TIMEOUT", "300"))

# Voice name shown to Discord -> preset alias configured in qwen3tts/server.json
QWEN_VOICES = {
    # Zizek voices, served by the desktop qwen-tts server via the ssh tunnel
    # (qwen-tts-tunnel.service on christotron -> desktop 127.0.0.1:10400).
    "qwen3-zizek": "zizek",              # zero-shot clone, 20 s reference (preferred)
    "qwen3-zizek-ref10": "zizek-ref10",  # zero-shot clone, 10 s reference
    "qwen3-zizek-ref8": "zizek-ref8",    # zero-shot clone, old 8 s reference
    "qwen3-zizek-e4": "zizek-e4",        # SFT checkpoint epoch 4
    "qwen3-zizek-e6": "zizek-e6",        # SFT checkpoint epoch 6
    # Built-in CustomVoice speakers (need the local audio.cpp server on :10400).
    "qwen3-vivian": "vivian",
    "qwen3-ryan": "ryan",
    "qwen3-serena": "serena",
    "qwen3-aiden": "aiden",
    "qwen3-dylan": "dylan",
    "qwen3-eric": "eric",
    "qwen3-ono_anna": "ono_anna",
    "qwen3-sohee": "sohee",
    "qwen3-uncle_fu": "uncle_fu",
}


def is_qwen_voice(voice: str | None) -> bool:
    return bool(voice) and voice in QWEN_VOICES


def voice_timeout(voice: str | None, piper_timeout: float) -> float:
    return QWEN_TTS_TIMEOUT if is_qwen_voice(voice) else piper_timeout


def voice_label(voice: str) -> str:
    if is_qwen_voice(voice):
        return f"{voice} (Qwen3 1.7B)"
    return voice


def available_voices() -> list[tuple[str, float]]:
    """(voice name, mtime) for every deployable voice, Qwen3 first, then Piper newest first."""
    qwen = [(name, 1e18 - idx) for idx, name in enumerate(QWEN_VOICES)]
    try:
        piper = [
            (path.name[: -len(".onnx")], path.stat().st_mtime)
            for path in Path(PIPER_DATA_DIR).glob("*.onnx")
            if Path(f"{path}.json").exists()
        ]
    except OSError:
        piper = []
    piper.sort(key=lambda item: item[1], reverse=True)
    return qwen + piper


def resolve_voice(requested: str | None, default_voice: str) -> tuple[str | None, str | None]:
    """Map a Discord-supplied voice argument onto a loadable voice name.

    Returns (voice_name, error). No argument keeps the default voice.
    """
    if not requested or not requested.strip():
        return default_voice, None

    wanted = requested.strip()
    for suffix in (".onnx.json", ".onnx"):
        if wanted.lower().endswith(suffix):
            wanted = wanted[: -len(suffix)]
            break

    names = [name for name, _ in available_voices()]
    for name in names:
        if name.lower() == wanted.lower():
            return name, None

    listing = ", ".join(f"`{name}`" for name in names[:12]) or "no voices found in the data dir"
    return None, f"No voice named `{requested.strip()}`. Available: {listing}"


def _qwen_request(text: str, voice: str) -> bytes:
    payload = json.dumps(
        {
            "model": QWEN_TTS_MODEL,
            "input": text,
            "voice": QWEN_VOICES[voice],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{QWEN_TTS_URL}/v1/audio/speech",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=QWEN_TTS_TIMEOUT) as resp:
            data = resp.read()
            ctype = resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"Qwen3-TTS HTTP {exc.code}: {body}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Qwen3-TTS server unreachable at {QWEN_TTS_URL}: {exc.reason}"
        ) from None
    if not data.startswith(b"RIFF"):
        raise RuntimeError(f"Qwen3-TTS returned non-WAV data ({ctype}): {data[:120]!r}")
    return data


async def synthesize_wav(text: str, voice: str) -> bytes:
    """Return WAV bytes from whichever backend owns ``voice``."""
    if is_qwen_voice(voice):
        return await asyncio.to_thread(_qwen_request, text, voice)
    return await wyoming_tts(
        text,
        host=PIPER_HOST,
        port=PIPER_PORT,
        voice=voice,
    )
