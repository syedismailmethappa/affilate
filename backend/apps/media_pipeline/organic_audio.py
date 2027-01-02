"""Zero-cost Organic V2 Voiceover Synthesis, Audibility Validation & Auto-Ducked Audio Mixing.

Supports:
- Primary TTS: edge-tts (free, natural Tamil `ta-IN-PallaviNeural`/`ta-IN-ValluvarNeural` & English
  `en-IN-NeerjaNeural`/`en-IN-PrabhatNeural`).
- Optional local offline fallback: espeak-ng / espeak (only when TTS_PROVIDER=auto or espeak and
  edge-tts is unavailable/rate-limited).
- Strict FFmpeg `volumedetect` loudness check (rejects silent/near-silent narration tracks).
- Automatic background music ducking via FFmpeg `sidechaincompress` using original procedural
  tracks from `apps.media_pipeline.music_library` or commercially licensed workspace audio.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from apps.content.services.tamil_validator import (
    ensure_voice_matches_language,
    validate_tamil_script,
)
from .music_library import select_soundtrack_for_product, synthesize_instrumental_wav

logger = logging.getLogger(__name__)

DEFAULT_VOICE_BY_LANGUAGE: dict[str, str] = {
    "en": "en-IN-NeerjaNeural",
    "ta": "ta-IN-PallaviNeural",
    "bilingual": "en-IN-NeerjaNeural",
}

VOICE_BY_LANG_GENDER: dict[tuple[str, str], str] = {
    ("en", "female"): "en-IN-NeerjaNeural",
    ("en", "male"): "en-IN-PrabhatNeural",
    ("ta", "female"): "ta-IN-PallaviNeural",
    ("ta", "male"): "ta-IN-ValluvarNeural",
    ("bilingual", "female"): "en-IN-NeerjaNeural",
    ("bilingual", "male"): "en-IN-PrabhatNeural",
}

CATEGORY_TO_MUSIC_STYLE_MAP: dict[str, str] = {
    "smartphone_tips": "smartphones",
    "gadget_buying_guides": "electronics",
    "home_kitchen_tips": "home_kitchen",
    "shopping_mistakes": "accessories",
    "money_saving_tips": "books",
    "tech_facts": "computers",
    "product_selection_guides": "accessories",
    "tamil_english_education": "books",
    "electronics_basics": "electronics",
    "audio_accessories": "smartphones",
    "mobile_camera_tips": "computers",
    "digital_safety": "computers",
    "appliance_maintenance": "home_kitchen",
    "productivity_tools": "computers",
    "everyday_shortcuts": "smartphones",
    "myth_vs_fact": "accessories",
    "smart_home_basics": "electronics",
    "student_tech_guides": "books",
}

MIN_MEAN_VOLUME_DB = -48.0
MIN_MAX_VOLUME_DB = -20.0

_MEAN_VOL_RE = re.compile(r"mean_volume:\s*(-?inf|-?\d+(?:\.\d+)?)\s*dB", re.IGNORECASE)
_MAX_VOL_RE = re.compile(r"max_volume:\s*(-?inf|-?\d+(?:\.\d+)?)\s*dB", re.IGNORECASE)


def resolve_organic_voice(
    language: str,
    preferred_voice: str | None = None,
    gender: str = "female",
) -> str:
    lang = (language or "en").strip().lower()
    if preferred_voice and preferred_voice.strip():
        return preferred_voice.strip()
    gen = (gender or "female").strip().lower()
    if gen not in ("female", "male"):
        gen = "female"
    if gen == "male":
        return VOICE_BY_LANG_GENDER.get((lang, "male"), DEFAULT_VOICE_BY_LANGUAGE.get(lang, "en-IN-PrabhatNeural"))
    env_key = "ORGANIC_DEFAULT_TTS_TA" if lang == "ta" else "ORGANIC_DEFAULT_TTS_EN"
    override = os.environ.get(env_key, "").strip()
    if override:
        return override
    return VOICE_BY_LANG_GENDER.get((lang, "female"), DEFAULT_VOICE_BY_LANGUAGE.get(lang, "en-IN-NeerjaNeural"))


def analyze_audio_loudness(audio_path: str | Path) -> dict[str, Any]:
    """Measure real audio loudness & duration with FFmpeg `volumedetect` and FFprobe."""
    path = Path(audio_path)
    if not path.exists() or path.stat().st_size == 0:
        return {
            "ok": False,
            "is_silent": True,
            "duration_seconds": 0.0,
            "mean_volume_db": -99.0,
            "max_volume_db": -99.0,
            "error": "Audio file is missing or empty.",
        }

    ffprobe = shutil.which("ffprobe")
    ffmpeg = shutil.which("ffmpeg")
    if not ffprobe or not ffmpeg:
        return {
            "ok": False,
            "is_silent": True,
            "duration_seconds": 0.0,
            "mean_volume_db": -99.0,
            "max_volume_db": -99.0,
            "error": "ffmpeg/ffprobe binaries are required for audio verification.",
        }

    probe_cmd = [
        ffprobe, "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    probe_proc = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=30)
    if probe_proc.returncode != 0:
        return {
            "ok": False,
            "is_silent": True,
            "duration_seconds": 0.0,
            "mean_volume_db": -99.0,
            "max_volume_db": -99.0,
            "error": "ffprobe failed to read audio stream.",
        }
    pdata = json.loads(probe_proc.stdout or "{}")
    audio_streams = [s for s in (pdata.get("streams") or []) if s.get("codec_type") == "audio"]
    if not audio_streams:
        return {
            "ok": False,
            "is_silent": True,
            "duration_seconds": 0.0,
            "mean_volume_db": -99.0,
            "max_volume_db": -99.0,
            "error": "No audio stream present in media file.",
        }
    duration = float(pdata.get("format", {}).get("duration") or audio_streams[0].get("duration") or 0.0)
    codec_name = str(audio_streams[0].get("codec_name") or "")
    sample_rate = int(audio_streams[0].get("sample_rate") or 0)
    channels = int(audio_streams[0].get("channels") or 0)

    vol_cmd = [ffmpeg, "-i", str(path), "-af", "volumedetect", "-f", "null", "-"]
    vol_proc = subprocess.run(vol_cmd, capture_output=True, text=True, timeout=45)
    stderr = vol_proc.stderr or ""
    mean_match = _MEAN_VOL_RE.search(stderr)
    max_match = _MAX_VOL_RE.search(stderr)

    def _parse_db(m: re.Match[str] | None) -> float:
        if not m:
            return -99.0
        raw = m.group(1).lower()
        return -99.0 if "inf" in raw else float(raw)

    mean_db = _parse_db(mean_match)
    max_db = _parse_db(max_match)
    is_silent = (mean_db < MIN_MEAN_VOLUME_DB) or (max_db < MIN_MAX_VOLUME_DB) or duration <= 0.1
    return {
        "ok": not is_silent,
        "is_silent": is_silent,
        "duration_seconds": round(duration, 3),
        "mean_volume_db": round(mean_db, 2),
        "max_volume_db": round(max_db, 2),
        "codec_name": codec_name,
        "sample_rate": sample_rate,
        "channels": channels,
        "error": "" if not is_silent else f"Audio is silent or too quiet (mean={mean_db:.1f}dB, max={max_db:.1f}dB).",
    }


async def _run_edge_tts(text: str, voice_name: str, output_path: Path, rate: str = "+4%") -> None:
    import edge_tts  # type: ignore

    communicate = edge_tts.Communicate(text=text, voice=voice_name, rate=rate)
    await communicate.save(str(output_path))


def _run_espeak_fallback(
    text: str,
    language: str,
    output_wav: Path,
    *,
    voice_speed: float = 1.0,
) -> None:
    espeak_bin = shutil.which("espeak-ng") or shutil.which("espeak")
    if not espeak_bin:
        raise RuntimeError("Neither edge-tts nor local espeak-ng is available for narration synthesis.")
    voice = "ta" if language == "ta" else "en"
    wpm = max(125, min(200, int(round(155 * max(0.85, min(1.25, float(voice_speed or 1.0)))))))
    proc = subprocess.run(
        [espeak_bin, "-v", voice, "-s", str(wpm), "-w", str(output_wav), text],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0 or not output_wav.exists() or output_wav.stat().st_size == 0:
        raise RuntimeError(f"espeak-ng failed: {(proc.stderr or '')[-240:]}")


def synthesize_organic_narration(
    *,
    script: str,
    language: str,
    output_path: str | Path,
    voice_name: str | None = None,
    voice_gender: str = "female",
    voice_speed: float = 1.0,
    provider: str | None = None,
) -> dict[str, Any]:
    """Synthesize conversational Tamil/English narration and verify real audible output."""
    lang = (language or "en").strip().lower()
    if lang not in ("en", "ta", "bilingual"):
        lang = "en"
    resolved_voice = resolve_organic_voice(lang, voice_name, gender=voice_gender)
    if lang == "ta":
        ensure_voice_matches_language("ta", resolved_voice)

    clean_script = re.sub(r"\s+", " ", (script or "").strip())
    if not clean_script:
        raise ValueError("Narration script is empty.")

    if lang == "ta":
        tv = validate_tamil_script(clean_script)
        if not tv.valid:
            raise ValueError("; ".join(tv.errors))
        clean_script = tv.normalized_text

    speed_clamped = max(0.85, min(1.25, float(voice_speed or 1.0)))
    pct_delta = int(round((speed_clamped - 1.0) * 100)) + 4
    rate_str = f"{pct_delta:+d}%"

    chosen_provider = (provider or os.environ.get("TTS_PROVIDER", "auto")).strip().lower()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    used_provider = ""
    errors: list[str] = []

    if chosen_provider in ("auto", "edge_tts"):
        try:
            asyncio.run(_run_edge_tts(clean_script, resolved_voice, out, rate=rate_str))
            used_provider = "edge_tts"
        except Exception as exc:
            errors.append(f"edge_tts:{type(exc).__name__}:{str(exc)[:120]}")
            if chosen_provider == "edge_tts":
                raise RuntimeError(f"edge_tts synthesis failed: {exc}") from exc

    if not used_provider and chosen_provider in ("auto", "espeak", "espeak-ng"):
        wav_target = out.with_suffix(".wav")
        _run_espeak_fallback(clean_script, lang, wav_target, voice_speed=speed_clamped)
        out = wav_target
        used_provider = "espeak-ng"

    if not used_provider:
        raise RuntimeError(f"Unsupported TTS_PROVIDER '{chosen_provider}'. Use auto, edge_tts, or espeak-ng.")

    loudness = analyze_audio_loudness(out)
    if not loudness["ok"]:
        raise RuntimeError(f"Narration audio failed audibility check: {loudness['error']}")

    return {
        "output_path": str(out),
        "provider": used_provider,
        "voice_name": resolved_voice if used_provider == "edge_tts" else ("ta" if lang == "ta" else "en"),
        "voice_gender": voice_gender,
        "voice_speed": speed_clamped,
        "language": lang,
        "duration_seconds": loudness["duration_seconds"],
        "mean_volume_db": loudness["mean_volume_db"],
        "max_volume_db": loudness["max_volume_db"],
        "normalized_script": clean_script,
        "fallback_notes": errors,
    }


def build_ducked_audio_mix_cmd(
    *,
    ffmpeg_bin: str,
    narration_path: str | Path,
    music_path: str | Path,
    output_path: str | Path,
    total_duration: float,
    music_base_volume: float = 0.24,
    fade_out_seconds: float = 1.2,
) -> list[str]:
    """Build safe FFmpeg command mixing voiceover + background music with automatic sidechain ducking."""
    dur = max(1.0, float(total_duration))
    fade_start = max(0.2, dur - max(0.4, float(fade_out_seconds)))
    # Filter graph:
    # - Voice: normalize gently & split into main + sidechain trigger
    # - Music: loop/trim, base volume attenuation, fade-in/out, duck smoothly via sidechaincompress
    # - Mix voice + ducked music -> soft limiter -> stereo 44.1kHz AAC/WAV
    filter_complex = (
        f"[0:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"volume=1.18,asplit=2[vo_main][vo_sc];"
        f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
        f"volume={music_base_volume:.3f},"
        f"afade=t=in:st=0:d=0.45,afade=t=out:st={fade_start:.3f}:d={fade_out_seconds:.2f}[bgm_pre];"
        f"[bgm_pre][vo_sc]sidechaincompress=threshold=0.03:ratio=7:attack=25:release=320:makeup=1.0[bgm_ducked];"
        f"[vo_main][bgm_ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
        f"alimiter=limit=0.95[aout]"
    )
    return [
        ffmpeg_bin,
        "-y",
        "-i", str(narration_path),
        "-stream_loop", "-1",
        "-i", str(music_path),
        "-filter_complex", filter_complex,
        "-map", "[aout]",
        "-t", f"{dur:.3f}",
        "-ar", "44100",
        "-ac", "2",
        "-c:a", "aac" if str(output_path).lower().endswith((".m4a", ".aac")) else "pcm_s16le",
        str(output_path),
    ]


def mix_narration_with_background_music(
    *,
    narration_path: str | Path,
    output_path: str | Path,
    category: str = "smartphone_tips",
    duration_seconds: float | None = None,
    music_base_volume: float = 0.24,
    last_used_track_id: str | None = None,
    uploaded_tracks: list[dict[str, Any]] | None = None,
    custom_music_path: str | Path | None = None,
) -> dict[str, Any]:
    """Generate/select original royalty-free BGM and auto-duck it beneath the narration track."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg binary not found on PATH; cannot mix narration and music.")

    narr_stats = analyze_audio_loudness(narration_path)
    if not narr_stats["ok"]:
        raise RuntimeError(f"Cannot mix silent narration: {narr_stats['error']}")

    target_dur = max(1.0, float(duration_seconds or narr_stats["duration_seconds"]))
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    music_file: Path | None = Path(custom_music_path) if custom_music_path else None
    track_meta: dict[str, Any] = {}

    if music_file is None or not music_file.exists():
        selected = select_soundtrack_for_product(
            category=CATEGORY_TO_MUSIC_STYLE_MAP.get(category, "other"),
            uploaded_tracks=uploaded_tracks or (),
            last_used_track_id=last_used_track_id,
        )
        synth_wav = out.parent / "organic_bgm_original.wav"
        synth_info = synthesize_instrumental_wav(
            track_id=str(selected["id"]) if str(selected.get("id", "")).startswith("builtin:") else "builtin:modern_chill:a",
            duration_seconds=max(5.0, target_dur + 1.0),
            output_path=synth_wav,
            fade_in_seconds=0.35,
            fade_out_seconds=1.2,
        )
        music_file = synth_wav
        track_meta = {
            "music_track_id": synth_info["track_id"],
            "music_title": synth_info["title"],
            "music_style": synth_info["style"],
            "music_bpm": synth_info["bpm"],
            "music_source": "builtin_original",
            "music_license": "AffiliatePilot Original Synthesis (Commercial Use Permitted)",
        }
    else:
        track_meta = {
            "music_track_id": "workspace_authorized",
            "music_title": music_file.name,
            "music_source": "workspace_authorized",
            "music_license": "Workspace Authorized Licensed Track",
        }

    cmd = build_ducked_audio_mix_cmd(
        ffmpeg_bin=ffmpeg,
        narration_path=narration_path,
        music_path=music_file,
        output_path=out,
        total_duration=target_dur,
        music_base_volume=music_base_volume,
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if proc.returncode != 0 or not out.exists():
        tail = (proc.stderr or proc.stdout or "")[-360:]
        raise RuntimeError(f"FFmpeg audio ducking mix failed: {tail}")

    mix_stats = analyze_audio_loudness(out)
    if not mix_stats["ok"]:
        raise RuntimeError(f"Mixed audio failed audibility check: {mix_stats['error']}")

    return {
        "output_path": str(out),
        "ducking_applied": True,
        "music_base_volume": music_base_volume,
        "duration_seconds": mix_stats["duration_seconds"],
        "mean_volume_db": mix_stats["mean_volume_db"],
        "max_volume_db": mix_stats["max_volume_db"],
        **track_meta,
    }


def generate_music_only_track(
    *,
    output_path: str | Path,
    category: str = "smartphone_tips",
    duration_seconds: float = 22.0,
    last_used_track_id: str | None = None,
    uploaded_tracks: list[dict[str, Any]] | None = None,
    custom_music_path: str | Path | None = None,
) -> dict[str, Any]:
    """Generate/encode an audible royalty-free instrumental Reel track when voice_mode=music_only."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg binary not found on PATH; cannot build music-only track.")

    dur = max(15.0, min(30.0, float(duration_seconds or 22.0)))
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    music_file: Path | None = Path(custom_music_path) if custom_music_path else None
    track_meta: dict[str, Any] = {}

    if music_file is None or not music_file.exists():
        selected = select_soundtrack_for_product(
            category=CATEGORY_TO_MUSIC_STYLE_MAP.get(category, "other"),
            uploaded_tracks=uploaded_tracks or (),
            last_used_track_id=last_used_track_id,
        )
        synth_wav = out.parent / "organic_bgm_music_only.wav"
        synth_info = synthesize_instrumental_wav(
            track_id=str(selected["id"]) if str(selected.get("id", "")).startswith("builtin:") else "builtin:modern_chill:a",
            duration_seconds=dur + 0.8,
            output_path=synth_wav,
            fade_in_seconds=0.45,
            fade_out_seconds=1.2,
        )
        music_file = synth_wav
        track_meta = {
            "music_track_id": synth_info["track_id"],
            "music_title": synth_info["title"],
            "music_style": synth_info["style"],
            "music_bpm": synth_info["bpm"],
            "music_source": "builtin_original",
            "music_license": "AffiliatePilot Original Synthesis (Commercial Use Permitted)",
        }
    else:
        track_meta = {
            "music_track_id": "workspace_authorized",
            "music_title": music_file.name,
            "music_source": "workspace_authorized",
            "music_license": "Workspace Authorized Licensed Track",
        }

    fade_start = max(1.0, dur - 1.2)
    cmd = [
        ffmpeg, "-y",
        "-stream_loop", "-1",
        "-i", str(music_file),
        "-t", f"{dur:.3f}",
        "-af", f"volume=0.82,afade=t=in:st=0:d=0.45,afade=t=out:st={fade_start:.3f}:d=1.2",
        "-ar", "44100", "-ac", "2",
        "-c:a", "aac" if str(out).lower().endswith((".m4a", ".aac")) else "pcm_s16le",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not out.exists():
        raise RuntimeError(f"FFmpeg music-only encode failed: {(proc.stderr or '')[-300:]}")

    stats = analyze_audio_loudness(out)
    if not stats["ok"]:
        raise RuntimeError(f"Music-only track failed audibility check: {stats['error']}")

    return {
        "output_path": str(out),
        "ducking_applied": False,
        "voice_mode": "music_only",
        "duration_seconds": stats["duration_seconds"],
        "mean_volume_db": stats["mean_volume_db"],
        "max_volume_db": stats["max_volume_db"],
        **track_meta,
    }
