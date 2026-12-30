"""Narration-only Tamil and English TTS synthesis via configured provider (no copyrighted BGM)."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path

from apps.content.services.tamil_validator import (
    ensure_voice_matches_language,
    validate_tamil_script,
)


def probe_audio_duration(audio_path: str | Path) -> float:
    """Measure exact narration audio duration in seconds using FFprobe."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe binary not found on PATH; cannot measure narration duration.")
    cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        str(audio_path),
    ]
    res = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30)
    data = json.loads(res.stdout or "{}")
    duration = float(data.get("format", {}).get("duration", 0) or 0)
    if duration <= 0:
        raise ValueError("Synthesized narration audio has invalid or zero duration.")
    return round(duration, 3)


async def _synthesize_edge_tts(text: str, voice_name: str, output_path: Path) -> None:
    import edge_tts  # type: ignore

    communicate = edge_tts.Communicate(text=text, voice=voice_name)
    await communicate.save(str(output_path))


def synthesize_narration(
    *,
    script: str,
    language: str,
    voice_name: str,
    output_audio_path: str | Path,
) -> dict:
    """Validate script and synthesize narration audio strictly matching requested language."""
    ensure_voice_matches_language(language, voice_name)
    text_to_speak = (script or "").strip()
    if not text_to_speak:
        raise ValueError("Narration script cannot be empty.")

    if language == "ta":
        result = validate_tamil_script(text_to_speak)
        if not result.valid:
            raise ValueError("; ".join(result.errors))
        text_to_speak = result.normalized_text

    provider = os.environ.get("TTS_PROVIDER", "edge_tts").strip().lower()
    if provider != "edge_tts":
        raise RuntimeError(f"Unsupported TTS_PROVIDER '{provider}'. Supported provider: edge_tts.")

    out = Path(output_audio_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    asyncio.run(_synthesize_edge_tts(text_to_speak, voice_name, out))
    if not out.exists() or out.stat().st_size == 0:
        raise RuntimeError("TTS synthesis completed without producing an audio file.")

    duration_seconds = probe_audio_duration(out)
    return {
        "output_path": str(out),
        "voice_name": voice_name,
        "language": language,
        "provider": provider,
        "duration_seconds": duration_seconds,
        "normalized_script": text_to_speak,
    }
