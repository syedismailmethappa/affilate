"""FFmpeg / FFprobe dynamic vertical Reel pipeline (1080x1920, H.264, AAC, 30 FPS).

Supports multi-scene storyboard animation with subtle Ken Burns zoom/pan motion, smooth xfade
cross-dissolve transitions synchronized to actual TTS narration duration, and burned dual-font
Tamil/English ASS subtitles.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Sequence

TRANSITION_CYCLE = ("fade", "smoothleft", "fadeblack", "slideup")
REEL_WIDTH = 1080
REEL_HEIGHT = 1920
REEL_FPS = 30
TARGET_MIN_DURATION_SECONDS = 15.0
TARGET_MAX_DURATION_SECONDS = 25.0


def _escape_ass_filter_path(path: str | Path) -> str:
    """Escape file paths safely for FFmpeg libass filter on Linux and Windows."""
    raw = str(Path(path).resolve()).replace("\\", "/")
    raw = raw.replace(":", "\\:")
    raw = raw.replace("'", "\\'")
    return raw


def _parse_fps(rate_str: str | None) -> float:
    if not rate_str:
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            d = float(den)
            return float(num) / d if d > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(rate_str)
    except ValueError:
        return 0.0


def probe_video(video_path: str | Path) -> dict:
    """Validate rendered MP4 stream metadata using FFprobe."""
    path = Path(video_path)
    if not path.exists() or path.stat().st_size == 0:
        raise ValueError("Rendered MP4 file does not exist or is empty.")

    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe binary not found on PATH.")
    cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    res = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30)
    data = json.loads(res.stdout or "{}")
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v_stream or v_stream.get("codec_name") != "h264":
        raise ValueError("Rendered output is missing an H.264 video stream.")
    if int(v_stream.get("width", 0)) != REEL_WIDTH or int(v_stream.get("height", 0)) != REEL_HEIGHT:
        raise ValueError(f"Rendered output dimensions must be {REEL_WIDTH}x{REEL_HEIGHT}.")
    if not a_stream or a_stream.get("codec_name") != "aac":
        raise ValueError("Rendered output is missing an AAC narration audio stream.")
    fps = _parse_fps(v_stream.get("r_frame_rate") or v_stream.get("avg_frame_rate"))
    duration = float(data.get("format", {}).get("duration", 0) or 0)
    if duration <= 0:
        raise ValueError("Rendered MP4 duration is invalid.")
    return {
        "valid": True,
        "width": int(v_stream["width"]),
        "height": int(v_stream["height"]),
        "fps": round(fps, 2),
        "video_codec": v_stream["codec_name"],
        "audio_codec": a_stream["codec_name"],
        "duration_seconds": round(duration, 2),
        "file_size_bytes": path.stat().st_size,
    }


def compute_scene_durations(
    total_duration: float,
    scene_count: int,
    transition_duration: float = 0.45,
) -> tuple[list[float], float]:
    """Compute exact per-scene durations so xfade overlaps land precisely on total_duration.

    Returns (clip_durations, effective_transition_duration).
    """
    n = max(1, int(scene_count))
    total = max(1.0, float(total_duration))
    if n == 1:
        return [round(total, 3)], 0.0

    # Ensure each clip stays long enough to read cleanly around transitions
    max_safe_trans = min(float(transition_duration), total / (n * 3.0))
    eff_trans = round(max(0.15, max_safe_trans), 3) if total >= 3.0 else 0.0

    # Total pre-overlap footage = total + (n - 1) * eff_trans
    combined_duration = total + (n - 1) * eff_trans
    # Give opening hero and final summary slight extra weight for natural pacing
    if n >= 3:
        raw_weights = [1.15] + [1.0] * (n - 2) + [1.1]
    else:
        raw_weights = [1.0] * n
    weight_sum = sum(raw_weights)
    durations = [round((w / weight_sum) * combined_duration, 3) for w in raw_weights]
    # Absorb rounding drift on the final clip
    drift = round(combined_duration - sum(durations), 3)
    durations[-1] = round(max(0.5, durations[-1] + drift), 3)
    return durations, eff_trans


def _motion_expr_for_scene(scene_idx: int, frames: int) -> str:
    """Return a gentle, jitter-free Ken Burns zoom/pan expression at 30 FPS."""
    total_f = max(1, frames)
    variant = scene_idx % 4
    if variant == 0:
        # Subtle slow zoom-in centered
        return (
            f"zoompan=z='min(1.0+0.055*on/{total_f},1.055)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )
    if variant == 1:
        # Gentle vertical drift upward at slight zoom
        return (
            f"zoompan=z='1.045':"
            f"x='iw/2-(iw/zoom/2)':y='(ih-ih/zoom)*(1-on/{total_f})':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )
    if variant == 2:
        # Subtle slow zoom-out reveal
        return (
            f"zoompan=z='max(1.055-0.055*on/{total_f},1.0)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )
    # Gentle horizontal pan across spec card
    return (
        f"zoompan=z='1.04':"
        f"x='(iw-iw/zoom)*(on/{total_f})':y='ih/2-(ih/zoom/2)':"
        f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
    )


def build_dynamic_reel_ffmpeg_cmd(
    *,
    ffmpeg_bin: str,
    scene_paths: Sequence[str | Path],
    narration_audio_path: str | Path,
    ass_subtitle_path: str | Path,
    output_mp4_path: str | Path,
    total_duration: float,
    fonts_dir: str | Path | None = None,
    transition_duration: float = 0.45,
    enable_transitions: bool = True,
) -> list[str]:
    """Build FFmpeg command for multi-scene 1080x1920 30fps H.264/AAC animated Reel."""
    valid_paths = [Path(p) for p in scene_paths if p]
    if not valid_paths:
        raise ValueError("At least one scene image path is required to render a Reel.")

    durations, eff_trans = compute_scene_durations(
        total_duration=total_duration,
        scene_count=len(valid_paths),
        transition_duration=transition_duration if enable_transitions else 0.0,
    )
    use_xfade = bool(enable_transitions and len(valid_paths) > 1 and eff_trans > 0)
    if not use_xfade:
        durations, eff_trans = compute_scene_durations(
            total_duration=total_duration,
            scene_count=len(valid_paths),
            transition_duration=0.0,
        )

    ass_escaped = _escape_ass_filter_path(ass_subtitle_path)
    ass_filter = f"ass='{ass_escaped}'"
    if fonts_dir and Path(fonts_dir).exists():
        fonts_escaped = _escape_ass_filter_path(fonts_dir)
        ass_filter = f"ass='{ass_escaped}':fontsdir='{fonts_escaped}'"

    cmd: list[str] = [ffmpeg_bin, "-y"]
    for sp in valid_paths:
        cmd.extend(["-i", str(sp)])
    audio_idx = len(valid_paths)
    cmd.extend(["-i", str(narration_audio_path)])

    filter_parts: list[str] = []
    for idx, dur in enumerate(durations):
        # Pad total frames slightly (+1) so rounding never falls short of xfade offset
        frames = max(REEL_FPS, int(round(dur * REEL_FPS)))
        motion = _motion_expr_for_scene(idx, frames)
        # Pre-scale slightly above 1080x1920 so zoompan motion stays crisp & smooth
        filter_parts.append(
            f"[{idx}:v]scale=1200:2134:force_original_aspect_ratio=increase,"
            f"crop=1200:2134,{motion},setsar=1,format=yuv420p,settb=AVTB[s{idx}]"
        )

    if len(valid_paths) == 1:
        merged_label = "s0"
    elif use_xfade:
        prev = "s0"
        cum_offset = durations[0] - eff_trans
        for idx in range(1, len(valid_paths)):
            trans_name = TRANSITION_CYCLE[(idx - 1) % len(TRANSITION_CYCLE)]
            out_label = f"xf{idx}"
            filter_parts.append(
                f"[{prev}][s{idx}]xfade=transition={trans_name}:duration={eff_trans:.3f}:"
                f"offset={max(0.0, cum_offset):.3f}[{out_label}]"
            )
            prev = out_label
            cum_offset += durations[idx] - eff_trans
        merged_label = prev
    else:
        concat_inputs = "".join(f"[s{idx}]" for idx in range(len(valid_paths)))
        filter_parts.append(f"{concat_inputs}concat=n={len(valid_paths)}:v=1:a=0[vcat]")
        merged_label = "vcat"

    filter_parts.append(f"[{merged_label}]{ass_filter}[vout]")
    filter_complex = ";".join(filter_parts)

    cmd.extend([
        "-filter_complex", filter_complex,
        "-map", "[vout]",
        "-map", f"{audio_idx}:a",
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "22",
        "-r", str(REEL_FPS),
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-ar", "44100",
        "-shortest",
        "-movflags", "+faststart",
        str(output_mp4_path),
    ])
    return cmd


def render_dynamic_reel(
    *,
    scene_paths: Sequence[str | Path],
    narration_audio_path: str | Path,
    ass_subtitle_path: str | Path,
    output_mp4_path: str | Path,
    total_duration: float,
    fonts_dir: str | Path | None = None,
    transition_duration: float = 0.45,
) -> dict:
    """Render an animated multi-scene 1080x1920 30 FPS H.264/AAC Reel with smooth transitions.

    Falls back gracefully to animated concat (without xfade) if an FFmpeg binary lacks xfade support.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg binary not found on PATH.")

    out = Path(output_mp4_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    used_transitions = len(scene_paths) > 1
    cmd = build_dynamic_reel_ffmpeg_cmd(
        ffmpeg_bin=ffmpeg,
        scene_paths=scene_paths,
        narration_audio_path=narration_audio_path,
        ass_subtitle_path=ass_subtitle_path,
        output_mp4_path=out,
        total_duration=total_duration,
        fonts_dir=fonts_dir,
        transition_duration=transition_duration,
        enable_transitions=used_transitions,
    )
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=360)
    if res.returncode != 0 and used_transitions:
        # Retry with clean animated concat (still dynamic Ken Burns motion, zero static frame)
        used_transitions = False
        fallback_cmd = build_dynamic_reel_ffmpeg_cmd(
            ffmpeg_bin=ffmpeg,
            scene_paths=scene_paths,
            narration_audio_path=narration_audio_path,
            ass_subtitle_path=ass_subtitle_path,
            output_mp4_path=out,
            total_duration=total_duration,
            fonts_dir=fonts_dir,
            transition_duration=0.0,
            enable_transitions=False,
        )
        res = subprocess.run(fallback_cmd, capture_output=True, text=True, timeout=360)

    if res.returncode != 0:
        err_tail = (res.stderr or res.stdout or "FFmpeg failed")[-360:]
        raise RuntimeError(f"FFmpeg render error: {err_tail}")

    probe = probe_video(out)
    dur = float(probe.get("duration_seconds") or 0)
    probe["scene_count"] = len(scene_paths)
    probe["has_transitions"] = used_transitions
    probe["target_15_25s_met"] = TARGET_MIN_DURATION_SECONDS <= dur <= TARGET_MAX_DURATION_SECONDS
    return probe


def render_vertical_reel(
    *,
    poster_image_path: str | Path,
    narration_audio_path: str | Path,
    ass_subtitle_path: str | Path,
    output_mp4_path: str | Path,
    fonts_dir: str | Path | None = None,
    total_duration: float | None = None,
) -> dict:
    """Backward-compatible single-poster vertical Reel renderer with subtle motion."""
    resolved_duration = float(total_duration or 15.0)
    return render_dynamic_reel(
        scene_paths=[poster_image_path],
        narration_audio_path=narration_audio_path,
        ass_subtitle_path=ass_subtitle_path,
        output_mp4_path=output_mp4_path,
        total_duration=resolved_duration,
        fonts_dir=fonts_dir,
        transition_duration=0.0,
    )
