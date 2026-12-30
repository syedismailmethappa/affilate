"""Narration-only Tamil and English TTS synthesis via edge-tts (no copyrighted BGM)."""
from __future__ import annotations

import asyncio
from pathlib import Path

from apps.content.services.tamil_validator import (
    ensure_voice_matches_language,
    validate_tamil_script,
)


async def _synthesize(text: str, voice_name: str, output_path: Path) -> None:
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
    text_to_speak = script
    if language == "ta":
        result = validate_tamil_script(script)
        if not result.valid:
            raise ValueError("; ".join(result.errors))
        text_to_speak = result.normalized_text

    out = Path(output_audio_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    asyncio.run(_synthesize(text_to_speak, voice_name, out))
    return {"output_path": str(out), "voice_name": voice_name, "language": language}
