"""FFmpeg / FFprobe dynamic vertical Reel pipeline (1080x1920, H.264, AAC, 30 FPS).

Supports two modes:
1. Music-only international tech product showcase (DEFAULT):
   - Zero TTS / voice narration and zero burned speech subtitles
   - Beat-synchronized scene transitions (0–3s Reveal, 3–8s Feature, 8–14s Specs, 14–20s CTA)
   - Selectable animation styles: cinematic_zoom, parallax_drift, dynamic_slide, minimal_luxury
   - Smooth audio fade-in (0.6s) / fade-out (1.2s) and configurable music volume (5%–100%)
2. Legacy narration mode (explicit opt-in only):
   - Burned dual-font Tamil/English ASS subtitles synchronized to TTS audio duration
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Sequence

from .motion_engine import (
    EXTRA_MOTION_STYLES,
    LEGACY_STYLE_ALIASES,
    MOTION_RENDERER_VERSION,
    MOTION_STYLES,
    build_layer_motion_expr,
    hud_entrance_overlay_y,
    normalize_motion_config,
    resolve_motion_style,
    sanitize_continuity_transitions,
)

RENDERER_VERSION = MOTION_RENDERER_VERSION
LEGACY_RENDERER_VERSION = "legacy_flat_v1"

REEL_WIDTH = 1080
REEL_HEIGHT = 1920
REEL_FPS = 30
TARGET_MIN_DURATION_SECONDS = 15.0
TARGET_MAX_DURATION_SECONDS = 25.0

ANIMATION_STYLES: dict[str, dict[str, object]] = {
    **{
        s["id"]: {
            "label": s["label"],
            "description": s["description"],
            "transitions": s["transitions"],
            "default_transition_sec": s["default_transition_sec"],
            "recommended_categories": s["recommended_categories"],
            "composition": s["composition"],
            "index": s["index"],
        }
        for s in MOTION_STYLES
    },
    **{
        k: {
            "label": v["label"],
            "description": v["description"],
            "transitions": v["transitions"],
            "default_transition_sec": v["default_transition_sec"],
            "recommended_categories": v["recommended_categories"],
            "composition": v["composition"],
            "index": v["index"],
        }
        for k, v in EXTRA_MOTION_STYLES.items()
    },
    # Backward-compatible aliases for legacy queued jobs and callers
    **{
        alias: {
            "label": resolve_motion_style(target)["label"],
            "description": resolve_motion_style(target)["description"],
            "transitions": resolve_motion_style(target)["transitions"],
            "default_transition_sec": resolve_motion_style(target)["default_transition_sec"],
            "recommended_categories": resolve_motion_style(target)["recommended_categories"],
            "composition": resolve_motion_style(target)["composition"],
            "alias_of": target,
        }
        for alias, target in LEGACY_STYLE_ALIASES.items()
    },
}

TRANSITION_CYCLE = ("fade", "smoothleft", "smoothup", "slideup")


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


def probe_video(
    video_path: str | Path,
    *,
    expected_width: int = REEL_WIDTH,
    expected_height: int = REEL_HEIGHT,
) -> dict:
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
    if int(v_stream.get("width", 0)) != int(expected_width) or int(v_stream.get("height", 0)) != int(expected_height):
        raise ValueError(f"Rendered output dimensions must be {expected_width}x{expected_height}.")
    if not a_stream or a_stream.get("codec_name") != "aac":
        raise ValueError("Rendered output is missing an AAC audio stream.")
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


def probe_duration_seconds(media_path: str | Path) -> float:
    """Return exact container/video duration in seconds using FFprobe (supports video-only intermediates)."""
    path = Path(media_path)
    if not path.exists() or path.stat().st_size == 0:
        raise ValueError(f"Media file does not exist or is empty: {path}")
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
    fmt_dur = float(data.get("format", {}).get("duration", 0) or 0)
    if fmt_dur > 0:
        return fmt_dur
    for s in data.get("streams", []):
        sd = float(s.get("duration", 0) or 0)
        if sd > 0:
            return sd
    raise ValueError(f"Could not determine duration for media file: {path}")


def _resolve_ffmpeg_threads() -> tuple[int, int]:
    """Return bounded (filter_complex_threads, codec_threads) safe for Windows 9.x & CI runners."""
    cpus = max(1, os.cpu_count() or 2)
    env_filter = os.environ.get("FFMPEG_FILTER_THREADS", "").strip()
    env_codec = os.environ.get("FFMPEG_THREADS", "").strip()
    try:
        filter_t = int(env_filter) if env_filter else min(2, cpus)
    except ValueError:
        filter_t = min(2, cpus)
    try:
        codec_t = int(env_codec) if env_codec else min(4, cpus)
    except ValueError:
        codec_t = min(4, cpus)
    return max(1, min(4, filter_t)), max(1, min(8, codec_t))


def _run_ffmpeg_monitored(
    cmd: Sequence[str],
    *,
    stage_name: str,
    total_timeout: float = 180.0,
    stall_timeout: float = 45.0,
) -> dict:
    """Execute FFmpeg with -nostdin, async pipe draining, progress tracking, and stall termination."""
    run_cmd = list(cmd)
    if "-progress" not in run_cmd and run_cmd and "ffmpeg" in Path(run_cmd[0]).name.lower():
        # Insert progress reporting right before the output path
        run_cmd = run_cmd[:-1] + ["-progress", "pipe:1", run_cmd[-1]]

    popen_kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    t_start = time.monotonic()
    last_progress_at = t_start
    last_frame = 0
    last_out_time_s = 0.0
    progress_lock = threading.Lock()
    stderr_lines: list[str] = []

    proc = subprocess.Popen(run_cmd, **popen_kwargs)

    def _drain_stdout() -> None:
        nonlocal last_progress_at, last_frame, last_out_time_s
        if not proc.stdout:
            return
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line or "=" not in line:
                continue
            key, val = line.split("=", 1)
            now = time.monotonic()
            with progress_lock:
                if key == "frame":
                    try:
                        fnum = int(val)
                        if fnum > last_frame:
                            last_frame = fnum
                            last_progress_at = now
                    except ValueError:
                        pass
                elif key == "out_time_us":
                    try:
                        sec = max(0.0, int(val) / 1_000_000.0)
                        if sec > last_out_time_s:
                            last_out_time_s = sec
                            last_progress_at = now
                    except ValueError:
                        pass
                elif key == "progress" and val == "end":
                    last_progress_at = now

    def _drain_stderr() -> None:
        if not proc.stderr:
            return
        for line in proc.stderr:
            stderr_lines.append(line)
            if len(stderr_lines) > 400:
                del stderr_lines[:200]

    t_out = threading.Thread(target=_drain_stdout, daemon=True)
    t_err = threading.Thread(target=_drain_stderr, daemon=True)
    t_out.start()
    t_err.start()

    stalled = False
    timed_out = False
    while proc.poll() is None:
        now = time.monotonic()
        elapsed = now - t_start
        with progress_lock:
            idle = now - last_progress_at
        if elapsed >= total_timeout:
            timed_out = True
            break
        if idle >= stall_timeout:
            stalled = True
            break
        time.sleep(0.1)

    if stalled or timed_out:
        try:
            proc.terminate()
            proc.wait(timeout=3.0)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except Exception:
                pass

    t_out.join(timeout=2.0)
    t_err.join(timeout=2.0)

    elapsed_s = round(time.monotonic() - t_start, 3)
    stderr_text = "".join(stderr_lines)
    with progress_lock:
        frame_val = last_frame
        out_t_val = round(last_out_time_s, 3)

    if stalled or timed_out:
        reason = f"stalled (no progress for {stall_timeout:.0f}s)" if stalled else f"timed out ({total_timeout:.0f}s)"
        return {
            "returncode": -1,
            "stderr": (
                f"[{stage_name}] FFmpeg {reason} after {elapsed_s:.2f}s "
                f"(last_frame={frame_val}, last_out_time_s={out_t_val}). {stderr_text[-400:]}"
            ),
            "elapsed_seconds": elapsed_s,
            "last_frame": frame_val,
            "last_out_time_s": out_t_val,
            "stalled": stalled,
            "timed_out": timed_out,
        }

    return {
        "returncode": int(proc.returncode or 0),
        "stderr": stderr_text,
        "elapsed_seconds": elapsed_s,
        "last_frame": frame_val,
        "last_out_time_s": out_t_val,
        "stalled": False,
        "timed_out": False,
    }


def compute_scene_durations(
    total_duration: float,
    scene_count: int,
    transition_duration: float = 0.45,
) -> tuple[list[float], float]:
    """Compute exact per-scene durations so xfade overlaps land precisely on total_duration."""
    n = max(1, int(scene_count))
    total = max(1.0, float(total_duration))
    if n == 1:
        return [round(total, 3)], 0.0

    max_safe_trans = min(float(transition_duration), total / (n * 3.0))
    eff_trans = round(max(0.15, max_safe_trans), 3) if total >= 3.0 else 0.0

    combined_duration = total + (n - 1) * eff_trans
    if n >= 3:
        raw_weights = [1.15] + [1.0] * (n - 2) + [1.1]
    else:
        raw_weights = [1.0] * n
    weight_sum = sum(raw_weights)
    durations = [round((w / weight_sum) * combined_duration, 3) for w in raw_weights]
    drift = round(combined_duration - sum(durations), 3)
    durations[-1] = round(max(0.5, durations[-1] + drift), 3)
    return durations, eff_trans


def compute_showcase_scene_timings(
    total_duration: float,
    scene_count: int,
    *,
    bpm: int = 120,
    transition_duration: float = 0.48,
) -> tuple[list[float], float, list[float]]:
    """Compute beat-synchronized 4-stage tech showcase timings (0-3s, 3-8s, 8-14s, 14-20s).

    Proportional target weights for 4 scenes match:
      Scene 1 (Reveal):       3/20 = 0.15
      Scene 2 (Hero Feature): 5/20 = 0.25
      Scene 3 (Specs):        6/20 = 0.30
      Scene 4 (CTA):          6/20 = 0.30
    Each transition cut snaps gently to the nearest musical beat (without breaking min segment length).
    Returns (clip_durations, eff_transition_duration, beat_cut_points).
    """
    n = max(1, int(scene_count))
    total = max(1.0, float(total_duration))
    if n == 1:
        return [round(total, 3)], 0.0, []

    max_safe_trans = min(float(transition_duration), total / (n * 3.5))
    eff_trans = (
        round(max(0.18, max_safe_trans), 3)
        if total >= 3.5
        else (round(max(0.08, max_safe_trans), 3) if float(transition_duration) > 0 and total >= 1.5 else 0.0)
    )

    # Target showcase cut fractions (excluding overlap)
    if n == 4:
        fracs = [0.15, 0.25, 0.30, 0.30]
    elif n == 3:
        fracs = [0.22, 0.42, 0.36]
    elif n == 5:
        fracs = [0.15, 0.22, 0.20, 0.18, 0.25]
    else:
        fracs = [1.0 / n] * n

    beat_sec = 60.0 / max(60.0, min(180.0, float(bpm or 120)))
    # Cumulative ideal transition cut timestamps (0 < cut < total)
    ideal_cuts: list[float] = []
    acc = 0.0
    for f in fracs[:-1]:
        acc += f * total
        ideal_cuts.append(acc)

    # Snap each cut to nearest musical beat within safe bounds
    snapped_cuts: list[float] = []
    prev_cut = 0.0
    min_seg = max(1.8, eff_trans * 2.5) if total >= (n * 2.2) else max(0.32, eff_trans * 2.0)
    for idx, ideal in enumerate(ideal_cuts):
        remaining_after = (n - 1 - idx) * min_seg
        low = prev_cut + min_seg
        high = max(low, total - remaining_after)
        nearest_beat = round(ideal / beat_sec) * beat_sec
        candidate = nearest_beat if (low <= nearest_beat <= high) else max(low, min(high, ideal))
        snapped_cuts.append(round(candidate, 3))
        prev_cut = snapped_cuts[-1]

    # Convert visible segment lengths into pre-overlap clip lengths for xfade
    boundaries = [0.0] + snapped_cuts + [total]
    visible_durs = [boundaries[i + 1] - boundaries[i] for i in range(n)]
    min_clip = 0.6 if total >= (n * 2.2) else 0.32
    clip_durs: list[float] = []
    for i, vd in enumerate(visible_durs):
        # Each interior cut overlaps eff_trans between clip[i] and clip[i+1]
        pad = eff_trans if i < n - 1 else 0.0
        clip_durs.append(round(max(min_clip, vd + pad), 3))

    return clip_durs, eff_trans, snapped_cuts


def _motion_expr_for_scene(scene_idx: int, frames: int, animation_style: str = "cinematic_zoom") -> str:
    """Return a smooth, jitter-free Ken Burns zoom/pan/parallax expression at 30 FPS."""
    total_f = max(1, frames)
    style = animation_style if animation_style in ANIMATION_STYLES else "cinematic_zoom"
    variant = scene_idx % 4

    if style == "minimal_luxury":
        if variant % 2 == 0:
            return (
                f"zoompan=z='min(1.0+0.032*on/{total_f},1.032)':"
                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        return (
            f"zoompan=z='max(1.032-0.032*on/{total_f},1.0)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )

    if style == "parallax_drift":
        if variant == 0:
            return (
                f"zoompan=z='min(1.02+0.055*on/{total_f},1.075)':"
                f"x='(iw-iw/zoom)*(0.2+0.6*on/{total_f})':"
                f"y='(ih-ih/zoom)*(0.15+0.5*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 1:
            return (
                f"zoompan=z='1.065':"
                f"x='(iw-iw/zoom)*(0.8-0.6*on/{total_f})':"
                f"y='(ih-ih/zoom)*(0.85-0.7*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 2:
            return (
                f"zoompan=z='max(1.075-0.05*on/{total_f},1.025)':"
                f"x='(iw-iw/zoom)*(0.15+0.7*on/{total_f})':"
                f"y='ih/2-(ih/zoom/2)':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        return (
            f"zoompan=z='min(1.01+0.05*on/{total_f},1.06)':"
            f"x='iw/2-(iw/zoom/2)':"
            f"y='(ih-ih/zoom)*(0.8-0.6*on/{total_f})':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )

    if style == "dynamic_slide":
        if variant == 0:
            return (
                f"zoompan=z='min(1.0+0.09*on/{total_f},1.09)':"
                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 1:
            return (
                f"zoompan=z='1.07':"
                f"x='(iw-iw/zoom)*(on/{total_f})':"
                f"y='(ih-ih/zoom)*(1-on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 2:
            return (
                f"zoompan=z='max(1.085-0.075*on/{total_f},1.01)':"
                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        return (
            f"zoompan=z='1.06':"
            f"x='(iw-iw/zoom)*(1-on/{total_f})':y='ih/2-(ih/zoom/2)':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )

    if style == "ugc_handheld":
        if variant == 0:
            # Scene 1 (0-3s): Natural reveal push-in with subtle handheld vertical float
            return (
                f"zoompan=z='min(1.015+0.055*on/{total_f},1.07)':"
                f"x='(iw-iw/zoom)*(0.48+0.04*sin(2*PI*on/{total_f}))':"
                f"y='(ih-ih/zoom)*(0.52-0.06*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 1:
            # Scene 2 (3-8s): Close-up product demonstration macro pan
            return (
                f"zoompan=z='min(1.06+0.04*on/{total_f},1.10)':"
                f"x='(iw-iw/zoom)*(0.35+0.30*on/{total_f})':"
                f"y='(ih-ih/zoom)*(0.42+0.06*sin(3*PI*on/{total_f}))':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 2:
            # Scene 3 (8-14s): Detailed product views with smooth horizontal handheld glide
            return (
                f"zoompan=z='1.075':"
                f"x='(iw-iw/zoom)*(0.72-0.44*on/{total_f})':"
                f"y='(ih-ih/zoom)*(0.56-0.12*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        # Scene 4 (14-20s): Gentle settle back for final showcase + CTA space
        return (
            f"zoompan=z='max(1.07-0.05*on/{total_f},1.02)':"
            f"x='(iw-iw/zoom)*(0.50+0.03*sin(2*PI*on/{total_f}))':"
            f"y='ih/2-(ih/zoom/2)':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )

    # Default: cinematic_zoom
    if variant == 0:
        return (
            f"zoompan=z='min(1.0+0.065*on/{total_f},1.065)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )
    if variant == 1:
        return (
            f"zoompan=z='1.05':"
            f"x='iw/2-(iw/zoom/2)':y='(ih-ih/zoom)*(1-on/{total_f})':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )
    if variant == 2:
        return (
            f"zoompan=z='max(1.065-0.06*on/{total_f},1.005)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )
    return (
        f"zoompan=z='1.045':"
        f"x='(iw-iw/zoom)*(on/{total_f})':y='ih/2-(ih/zoom/2)':"
        f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
    )


def build_music_showcase_ffmpeg_cmd(
    *,
    ffmpeg_bin: str,
    scene_paths: Sequence[str | Path],
    music_audio_path: str | Path,
    output_mp4_path: str | Path,
    total_duration: float,
    bpm: int = 120,
    animation_style: str = "cinematic_zoom",
    music_volume: float = 0.75,
    fade_in_seconds: float = 0.6,
    fade_out_seconds: float = 1.2,
    enable_transitions: bool = True,
) -> list[str]:
    """Build FFmpeg command for a music-only 1080x1920 30fps H.264/AAC tech showcase Reel.

    No TTS voice and no speech subtitles are included. Audio applies smooth fade-in, fade-out,
    and clamped music volume. Visual cuts snap to the track BPM grid.
    """
    valid_paths = [Path(p) for p in scene_paths if p]
    if not valid_paths:
        raise ValueError("At least one scene image path is required to render a Reel.")

    style_key = animation_style if animation_style in ANIMATION_STYLES else "cinematic_zoom"
    style_meta = ANIMATION_STYLES[style_key]
    transitions = tuple(style_meta["transitions"])  # type: ignore[arg-type]
    default_trans = float(style_meta["default_transition_sec"])  # type: ignore[arg-type]

    safe_dur = max(5.0, float(total_duration))
    safe_vol = max(0.05, min(1.0, float(music_volume)))
    safe_fi = max(0.1, min(2.0, float(fade_in_seconds)))
    safe_fo = max(0.2, min(3.0, float(fade_out_seconds)))
    fade_out_start = max(0.0, safe_dur - safe_fo)

    durations, eff_trans, _ = compute_showcase_scene_timings(
        total_duration=safe_dur,
        scene_count=len(valid_paths),
        bpm=bpm,
        transition_duration=default_trans if enable_transitions else 0.0,
    )
    use_xfade = bool(enable_transitions and len(valid_paths) > 1 and eff_trans > 0)
    if not use_xfade:
        durations, eff_trans, _ = compute_showcase_scene_timings(
            total_duration=safe_dur,
            scene_count=len(valid_paths),
            bpm=bpm,
            transition_duration=0.0,
        )

    cmd: list[str] = [ffmpeg_bin, "-y"]
    for sp in valid_paths:
        cmd.extend(["-i", str(sp)])
    audio_idx = len(valid_paths)
    # Loop uploaded short instrumental loops seamlessly up to safe_dur
    cmd.extend(["-stream_loop", "-1", "-i", str(music_audio_path)])

    filter_parts: list[str] = []
    for idx, dur in enumerate(durations):
        frames = max(REEL_FPS, int(round(dur * REEL_FPS)))
        motion = _motion_expr_for_scene(idx, frames, animation_style=style_key)
        filter_parts.append(
            f"[{idx}:v]scale=1240:2204:force_original_aspect_ratio=increase,"
            f"crop=1240:2204,{motion},setsar=1,format=yuv420p[s{idx}]"
        )

    if len(valid_paths) == 1:
        merged_label = "s0"
    elif use_xfade:
        prev = "s0"
        cum_offset = durations[0] - eff_trans
        for idx in range(1, len(valid_paths)):
            trans_name = transitions[(idx - 1) % len(transitions)]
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

    # Trim audio strictly to exact video duration with smooth fade-in, fade-out, and volume
    filter_parts.append(
        f"[{audio_idx}:a]atrim=0:{safe_dur:.3f},asetpts=PTS-STARTPTS,"
        f"volume={safe_vol:.2f},"
        f"afade=t=in:st=0:d={safe_fi:.2f},"
        f"afade=t=out:st={fade_out_start:.2f}:d={safe_fo:.2f}[aout]"
    )

    cmd.extend([
        "-filter_complex", ";".join(filter_parts),
        "-map", f"[{merged_label}]",
        "-map", "[aout]",
        "-t", f"{safe_dur:.3f}",
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "21",
        "-r", str(REEL_FPS),
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-ar", "44100",
        "-ac", "2",
        "-movflags", "+faststart",
        str(output_mp4_path),
    ])
    return cmd


def render_music_showcase_reel(
    *,
    scene_paths: Sequence[str | Path],
    music_audio_path: str | Path,
    output_mp4_path: str | Path,
    total_duration: float = 20.0,
    bpm: int = 120,
    animation_style: str = "cinematic_zoom",
    music_volume: float = 0.75,
) -> dict:
    """Render a beat-synced music-only 1080x1920 30 FPS H.264/AAC tech showcase Reel."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg binary not found on PATH.")

    out = Path(output_mp4_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    style_key = animation_style if animation_style in ANIMATION_STYLES else "cinematic_zoom"
    _, _, beat_cuts = compute_showcase_scene_timings(
        total_duration=total_duration,
        scene_count=len(scene_paths),
        bpm=bpm,
        transition_duration=float(ANIMATION_STYLES[style_key]["default_transition_sec"]),  # type: ignore[arg-type]
    )

    used_transitions = len(scene_paths) > 1
    cmd = build_music_showcase_ffmpeg_cmd(
        ffmpeg_bin=ffmpeg,
        scene_paths=scene_paths,
        music_audio_path=music_audio_path,
        output_mp4_path=out,
        total_duration=total_duration,
        bpm=bpm,
        animation_style=style_key,
        music_volume=music_volume,
        enable_transitions=used_transitions,
    )
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=360)
    if res.returncode != 0 and used_transitions:
        used_transitions = False
        fallback_cmd = build_music_showcase_ffmpeg_cmd(
            ffmpeg_bin=ffmpeg,
            scene_paths=scene_paths,
            music_audio_path=music_audio_path,
            output_mp4_path=out,
            total_duration=total_duration,
            bpm=bpm,
            animation_style=style_key,
            music_volume=music_volume,
            enable_transitions=False,
        )
        res = subprocess.run(fallback_cmd, capture_output=True, text=True, timeout=360)

    if res.returncode != 0:
        err_tail = (res.stderr or res.stdout or "FFmpeg failed")[-360:]
        raise RuntimeError(f"FFmpeg music showcase render error: {err_tail}")

    probe = probe_video(out)
    dur = float(probe.get("duration_seconds") or 0)
    probe["scene_count"] = len(scene_paths)
    probe["animation_style"] = style_key
    probe["has_transitions"] = used_transitions
    probe["beat_synced"] = used_transitions
    probe["beat_cut_points"] = beat_cuts
    probe["bpm"] = bpm
    probe["music_only"] = True
    probe["subtitles_burned"] = False
    probe["layered_cinematic"] = False
    probe["renderer_version"] = LEGACY_RENDERER_VERSION
    probe["ffmpeg_version"] = get_ffmpeg_version(ffmpeg)
    probe["git_commit_sha"] = get_git_commit_sha()
    probe["target_15_25s_met"] = TARGET_MIN_DURATION_SECONDS <= dur <= TARGET_MAX_DURATION_SECONDS
    return probe


def get_ffmpeg_version(ffmpeg_bin: str | None = None) -> str:
    """Return the first line of `ffmpeg -version`, or 'Unknown' if unavailable."""
    exe = ffmpeg_bin or shutil.which("ffmpeg")
    if not exe:
        return "Unknown"
    try:
        res = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=5)
        lines = (res.stdout or res.stderr or "").splitlines()
        return lines[0].strip() if res.returncode == 0 and lines else "Unknown"
    except Exception:
        return "Unknown"


def _get_ffmpeg_version(ffmpeg_bin: str) -> str:
    return get_ffmpeg_version(ffmpeg_bin)


def get_git_commit_sha() -> str:
    """Resolve short Git commit SHA from CI/Render env vars or local git metadata."""
    for env_key in ("GITHUB_SHA", "RENDER_GIT_COMMIT", "GIT_COMMIT_SHA", "COMMIT_SHA"):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            return val[:12]
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        sha = (res.stdout or "").strip()
        if res.returncode == 0 and sha:
            return sha
    except Exception:
        pass
    return "unknown"


def _extract_first_ffmpeg_error(stderr_text: str) -> str:
    lines = (stderr_text or "").splitlines()
    for line in lines:
        lower = line.lower()
        if any(kw in lower for kw in ["error", "invalid", "option", "failed", "no such", "not found"]):
            return line.strip()
    return lines[-1].strip() if lines else "Unknown FFmpeg error"


def _subject_motion_expr_for_scene(
    scene_idx: int,
    frames: int,
    animation_style: str = "cinematic_zoom",
) -> str:
    """Return unmistakable independent product hero zoom/float/slide motion at 30 FPS.

    Applies larger push/pull depth (8–14%) and smooth sinusoidal floating/gliding (18–28px)
    tailored per animation style so foreground subjects visibly separate from backgrounds.
    """
    total_f = max(1, frames)
    style = animation_style if animation_style in ANIMATION_STYLES else "cinematic_zoom"
    variant = scene_idx % 4

    if style == "minimal_luxury":
        if variant == 0:
            return (
                f"zoompan=z='min(1.0+0.08*on/{total_f},1.08)':"
                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)+18*sin(2*PI*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 1:
            return (
                f"zoompan=z='max(1.09-0.07*on/{total_f},1.02)':"
                f"x='iw/2-(iw/zoom/2)+16*sin(2*PI*on/{total_f})':y='ih/2-(ih/zoom/2)':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 2:
            return (
                f"zoompan=z='min(1.01+0.075*on/{total_f},1.085)':"
                f"x='iw/2-(iw/zoom/2)-16*cos(2*PI*on/{total_f})':y='ih/2-(ih/zoom/2)+14*sin(2*PI*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        return (
            f"zoompan=z='max(1.08-0.06*on/{total_f},1.02)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)-18*sin(2*PI*on/{total_f})':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )

    if style == "parallax_drift":
        if variant == 0:
            return (
                f"zoompan=z='min(1.02+0.10*on/{total_f},1.12)':"
                f"x='(iw-iw/zoom)*(0.18+0.64*on/{total_f})+20*sin(2*PI*on/{total_f})':"
                f"y='(ih-ih/zoom)*(0.65-0.30*on/{total_f})-16*cos(2*PI*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 1:
            return (
                f"zoompan=z='max(1.13-0.09*on/{total_f},1.04)':"
                f"x='(iw-iw/zoom)*(0.82-0.64*on/{total_f})-18*sin(2*PI*on/{total_f})':"
                f"y='(ih-ih/zoom)*(0.25+0.50*on/{total_f})+18*sin(2*PI*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 2:
            return (
                f"zoompan=z='min(1.01+0.10*on/{total_f},1.11)':"
                f"x='(iw-iw/zoom)*(0.20+0.60*on/{total_f})':"
                f"y='ih/2-(ih/zoom/2)+22*sin(2*PI*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        return (
            f"zoompan=z='max(1.11-0.08*on/{total_f},1.03)':"
            f"x='iw/2-(iw/zoom/2)+20*cos(2*PI*on/{total_f})':"
            f"y='(ih-ih/zoom)*(0.75-0.50*on/{total_f})':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )

    if style == "dynamic_slide":
        if variant == 0:
            return (
                f"zoompan=z='min(1.02+0.12*on/{total_f},1.14)':"
                f"x='(iw-iw/zoom)*(0.12+0.76*on/{total_f})':"
                f"y='ih/2-(ih/zoom/2)-24*sin(2*PI*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 1:
            return (
                f"zoompan=z='1.12':"
                f"x='(iw-iw/zoom)*(0.88-0.76*on/{total_f})':"
                f"y='(ih-ih/zoom)*(0.15+0.70*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 2:
            return (
                f"zoompan=z='max(1.14-0.11*on/{total_f},1.03)':"
                f"x='(iw-iw/zoom)*(0.20+0.60*on/{total_f})':"
                f"y='ih/2-(ih/zoom/2)+20*cos(2*PI*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        return (
            f"zoompan=z='min(1.02+0.10*on/{total_f},1.12)':"
            f"x='(iw-iw/zoom)*(0.82-0.64*on/{total_f})':"
            f"y='ih/2-(ih/zoom/2)-18*sin(2*PI*on/{total_f})':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )

    if style == "ugc_handheld":
        if variant == 0:
            return (
                f"zoompan=z='min(1.02+0.10*on/{total_f},1.12)':"
                f"x='(iw-iw/zoom)*(0.48+0.12*sin(2*PI*on/{total_f}))':"
                f"y='(ih-ih/zoom)*(0.56-0.14*on/{total_f})+16*sin(3*PI*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 1:
            return (
                f"zoompan=z='min(1.06+0.08*on/{total_f},1.14)':"
                f"x='(iw-iw/zoom)*(0.25+0.50*on/{total_f})':"
                f"y='(ih-ih/zoom)*(0.42+0.12*sin(3*PI*on/{total_f}))':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        if variant == 2:
            return (
                f"zoompan=z='1.11':"
                f"x='(iw-iw/zoom)*(0.78-0.56*on/{total_f})':"
                f"y='(ih-ih/zoom)*(0.60-0.20*on/{total_f})+14*cos(2*PI*on/{total_f})':"
                f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
            )
        return (
            f"zoompan=z='max(1.11-0.08*on/{total_f},1.03)':"
            f"x='(iw-iw/zoom)*(0.50+0.10*sin(2*PI*on/{total_f}))':"
            f"y='ih/2-(ih/zoom/2)-16*sin(2*PI*on/{total_f})':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )

    # Default: cinematic_zoom
    if variant == 0:
        return (
            f"zoompan=z='min(1.0+0.12*on/{total_f},1.12)':"
            f"x='iw/2-(iw/zoom/2)+20*sin(2*PI*on/{total_f})':"
            f"y='ih/2-(ih/zoom/2)-18*cos(2*PI*on/{total_f})':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )
    if variant == 1:
        return (
            f"zoompan=z='min(1.03+0.09*on/{total_f},1.12)':"
            f"x='iw/2-(iw/zoom/2)-22*sin(2*PI*on/{total_f})':"
            f"y='(ih-ih/zoom)*(0.80-0.60*on/{total_f})':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )
    if variant == 2:
        return (
            f"zoompan=z='max(1.13-0.10*on/{total_f},1.03)':"
            f"x='(iw-iw/zoom)*(0.25+0.50*on/{total_f})':"
            f"y='ih/2-(ih/zoom/2)+22*sin(2*PI*on/{total_f})':"
            f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
        )
    return (
        f"zoompan=z='min(1.01+0.10*on/{total_f},1.11)':"
        f"x='(iw-iw/zoom)*(0.75-0.50*on/{total_f})':"
        f"y='ih/2-(ih/zoom/2)-18*sin(2*PI*on/{total_f})':"
        f"d={total_f}:s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}"
    )


def build_cinematic_layered_ffmpeg_cmd(
    *,
    ffmpeg_bin: str,
    scene_layers: Sequence[dict[str, str | Path]],
    music_audio_path: str | Path,
    output_mp4_path: str | Path,
    total_duration: float = 20.0,
    bpm: int = 120,
    animation_style: str = "cinematic_zoom",
    music_volume: float = 0.75,
    enable_transitions: bool = True,
    motion_config: dict | None = None,
    output_width: int = REEL_WIDTH,
    output_height: int = REEL_HEIGHT,
    fps: int = REEL_FPS,
    preset: str = "medium",
) -> list[str]:
    """Build the FFmpeg command for Premium Product Motion V3 layered RGBA compositing.

    Independently animates:
      - Background ([bg{i}]): offset drift + Dynamic Background Engine blur/hue/vignette
      - Shadow ([shd{i}]): optional independent cast shadow/rim glow plane drifting opposite
      - Subject ([subj{i}]): pure authorized product cutout/frame (zero hue/blur/stretch)
      - HUD ([hud{i}]): animated typography, feature cards & verified counters (slide-in + alpha fade)
    """
    n_scenes = len(scene_layers)
    if n_scenes == 0:
        raise ValueError("At least one scene layer specification is required.")

    out_w = max(2, int(output_width) & ~1)
    out_h = max(2, int(output_height) & ~1)
    out_fps = max(1, int(fps))
    bg_w = max(out_w, int(round(out_w * 1240 / REEL_WIDTH)) & ~1)
    bg_h = max(out_h, int(round(out_h * 2204 / REEL_HEIGHT)) & ~1)
    is_test_res = (out_w < REEL_WIDTH or out_h < REEL_HEIGHT)

    norm_motion = normalize_motion_config(motion_config) if motion_config else {"mode": "manual", "style": None, "speed": 1.0, "intensity": 0.75}
    raw_style = norm_motion.get("style") or animation_style or "cinematic_zoom"
    resolved_style = resolve_motion_style(str(raw_style))
    style_key = str(resolved_style["id"])
    motion_speed = float(norm_motion["speed"])
    motion_intensity = float(norm_motion["intensity"])
    default_trans = float(resolved_style["default_transition_sec"])
    safe_dur = max(1.5, float(total_duration)) if is_test_res else max(5.0, float(total_duration))

    durations, eff_trans, _ = compute_showcase_scene_timings(
        total_duration=safe_dur,
        scene_count=n_scenes,
        bpm=bpm,
        transition_duration=default_trans if enable_transitions else 0.0,
    )
    use_xf = bool(enable_transitions and n_scenes > 1 and eff_trans > 0)
    if not use_xf:
        durations, eff_trans, _ = compute_showcase_scene_timings(
            total_duration=safe_dur,
            scene_count=n_scenes,
            bpm=bpm,
            transition_duration=0.0,
        )

    filter_threads, codec_threads = _resolve_ffmpeg_threads()
    cmd: list[str] = [
        ffmpeg_bin,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-filter_complex_threads",
        str(filter_threads),
    ]
    input_cursor = 0
    scene_input_indices: list[tuple[int, int, int, int | None]] = []
    for idx_s, s in enumerate(scene_layers):
        dur_s = durations[idx_s]
        bg_i = input_cursor
        cmd.extend(["-threads", str(min(2, codec_threads)), "-i", str(s["bg_path"])])
        input_cursor += 1

        subj_i = input_cursor
        cmd.extend(["-threads", str(min(2, codec_threads)), "-i", str(s["subject_path"])])
        input_cursor += 1

        hud_i = input_cursor
        cmd.extend(
            [
                "-threads",
                str(min(2, codec_threads)),
                "-loop",
                "1",
                "-framerate",
                str(out_fps),
                "-t",
                f"{dur_s:.3f}",
                "-i",
                str(s["hud_path"]),
            ]
        )
        input_cursor += 1

        shd_path = s.get("shadow_path") if isinstance(s, dict) else None
        if shd_path:
            shd_i: int | None = input_cursor
            cmd.extend(["-threads", str(min(2, codec_threads)), "-i", str(shd_path)])
            input_cursor += 1
        else:
            shd_i = None

        scene_input_indices.append((bg_i, subj_i, hud_i, shd_i))

    audio_idx = input_cursor
    cmd.extend(["-stream_loop", "-1", "-t", f"{safe_dur + 0.5:.3f}", "-i", str(music_audio_path)])

    filter_parts: list[str] = []
    blur_scale = max(0.25, float(out_w) / float(REEL_WIDTH))
    for idx in range(n_scenes):
        dur = durations[idx]
        frames = max(4, int(round(dur * out_fps)))
        bg_i, subj_i, hud_i, shd_i = scene_input_indices[idx]
        bg_spec = scene_layers[idx].get("bg_spec") if isinstance(scene_layers[idx], dict) else None

        # 1. Background layer: static blur BEFORE zoompan (vastly faster), then drift + hue/vignette
        bg_motion = build_layer_motion_expr(
            layer="bg",
            scene_idx=idx,
            frames=frames,
            style_id=style_key,
            speed=motion_speed,
            intensity=motion_intensity,
            output_width=out_w,
            output_height=out_h,
            fps=out_fps,
        )
        bg_pre_filters: list[str] = []
        bg_post_filters: list[str] = []
        if isinstance(bg_spec, dict):
            bg_int = max(0.0, min(1.0, float(bg_spec.get("gradient_intensity", 0.75))))
            blur_val = max(0, min(100, int(bg_spec.get("bg_blur", 0))))
            spot_pos = str(bg_spec.get("spotlight_position") or "top")
            if blur_val >= 8:
                sigma = round(max(0.5, (blur_val / 100.0) * 8.0 * blur_scale), 2)
                bg_pre_filters.append(f"gblur=sigma={sigma:.2f}")
            if bg_int >= 0.15:
                hue_deg = round(3.0 + bg_int * 10.0, 2)
                sat_amp = round(0.04 + bg_int * 0.10, 3)
                bg_post_filters.append(
                    f"hue=h='{hue_deg}*sin(2*PI*t/6.0)':s='1+{sat_amp}*sin(2*PI*t/4.5)'"
                )
            spot_anchors = {
                "top": ("w/2", "h*0.24"),
                "center": ("w/2", "h*0.46"),
                "left": ("w*0.24", "h*0.38"),
                "right": ("w*0.76", "h*0.38"),
                "bottom": ("w/2", "h*0.76"),
            }
            vx, vy = spot_anchors.get(spot_pos, ("w/2", "h*0.24"))
            if not bg_spec.get("is_light", False):
                bg_post_filters.append(f"vignette=angle=PI/5:x0={vx}:y0={vy}")
        pre_chain = ("," + ",".join(bg_pre_filters)) if bg_pre_filters else ""
        post_chain = ("," + ",".join(bg_post_filters)) if bg_post_filters else ""
        filter_parts.append(
            f"[{bg_i}:v]scale={bg_w}:{bg_h}:force_original_aspect_ratio=increase,"
            f"crop={bg_w}:{bg_h}{pre_chain},{bg_motion}{post_chain},setsar=1,setpts=PTS-STARTPTS,format=rgba[bg{idx}]"
        )

        # 2. Optional independent shadow/rim layer (opposite drift & breathing depth)
        base_lbl = f"bg{idx}"
        if shd_i is not None:
            shd_motion = build_layer_motion_expr(
                layer="shadow",
                scene_idx=idx,
                frames=frames,
                style_id=style_key,
                speed=motion_speed,
                intensity=motion_intensity,
                output_width=out_w,
                output_height=out_h,
                fps=out_fps,
            )
            filter_parts.append(
                f"[{shd_i}:v]scale={out_w}:{out_h},"
                f"{shd_motion},setsar=1,setpts=PTS-STARTPTS,format=rgba[shd{idx}]"
            )
            filter_parts.append(f"[{base_lbl}][shd{idx}]overlay=eof_action=repeat:format=auto[bsh{idx}]")
            base_lbl = f"bsh{idx}"

        # 3. Product hero cutout / framed authorized photo (zero blur/hue/vignette, exact aspect ratio)
        subj_motion = build_layer_motion_expr(
            layer="subject",
            scene_idx=idx,
            frames=frames,
            style_id=style_key,
            speed=motion_speed,
            intensity=motion_intensity,
            output_width=out_w,
            output_height=out_h,
            fps=out_fps,
        )
        filter_parts.append(
            f"[{subj_i}:v]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease,"
            f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2,{subj_motion},setsar=1,setpts=PTS-STARTPTS,format=rgba[subj{idx}]"
        )
        filter_parts.append(f"[{base_lbl}][subj{idx}]overlay=eof_action=repeat:format=auto[bs{idx}]")

        # 4. HUD text, animated feature cards & verified counters (independent slide-up + alpha fade)
        hud_fade_dur = round(min(0.50, max(0.12 if is_test_res else 0.18, (dur * 0.16) / max(0.5, motion_speed))), 2)
        hud_y_expr = hud_entrance_overlay_y(dur, speed=motion_speed, intensity=motion_intensity)
        filter_parts.append(
            f"[{hud_i}:v]scale={out_w}:{out_h},"
            f"setsar=1,setpts=PTS-STARTPTS,format=rgba,fade=t=in:st=0:d={hud_fade_dur:.2f}:alpha=1[hud{idx}]"
        )
        filter_parts.append(
            f"[bs{idx}][hud{idx}]overlay=x=0:y='{hud_y_expr}':eval=frame:eof_action=repeat:format=auto,"
            f"fps={out_fps},setpts=PTS-STARTPTS,format=yuv420p[sc{idx}]"
        )

    if n_scenes == 1:
        merged_label = "sc0"
    elif use_xf:
        prev = "sc0"
        cum_offset = durations[0] - eff_trans
        transitions = sanitize_continuity_transitions(
            tuple(resolved_style["transitions"]),
            preserve_continuity=True,
        )
        for idx in range(1, n_scenes):
            trans_name = transitions[(idx - 1) % len(transitions)]
            out_lbl = f"xf{idx}"
            filter_parts.append(
                f"[{prev}][sc{idx}]xfade=transition={trans_name}:duration={eff_trans:.3f}:"
                f"offset={max(0.0, cum_offset):.3f}[{out_lbl}]"
            )
            prev = out_lbl
            cum_offset += durations[idx] - eff_trans
        merged_label = prev
    else:
        concat_inputs = "".join(f"[sc{idx}]" for idx in range(n_scenes))
        filter_parts.append(f"{concat_inputs}concat=n={n_scenes}:v=1:a=0[vcat]")
        merged_label = "vcat"

    safe_vol = max(0.05, min(1.0, float(music_volume)))
    af_in_dur = round(min(0.6, safe_dur * 0.2), 2)
    af_out_dur = round(min(1.2, safe_dur * 0.35), 2)
    fade_out_start = max(0.0, safe_dur - af_out_dur)
    filter_parts.append(
        f"[{audio_idx}:a]atrim=0:{safe_dur:.3f},asetpts=PTS-STARTPTS,"
        f"volume={safe_vol:.2f},"
        f"afade=t=in:st=0:d={af_in_dur:.2f},"
        f"afade=t=out:st={fade_out_start:.2f}:d={af_out_dur:.2f}[aout]"
    )

    cmd.extend([
        "-filter_complex", ";".join(filter_parts),
        "-map", f"[{merged_label}]",
        "-map", "[aout]",
        "-t", f"{safe_dur:.3f}",
        "-c:v", "libx264",
        "-preset", str(preset),
        "-crf", "20",
        "-threads", str(codec_threads),
        "-r", str(out_fps),
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-ar", "44100",
        "-ac", "2",
        "-movflags", "+faststart",
        str(output_mp4_path),
    ])
    return cmd


def build_scene_layer_ffmpeg_cmd(
    *,
    ffmpeg_bin: str,
    scene: dict[str, str | Path],
    scene_idx: int,
    duration: float,
    output_mp4_path: str | Path,
    style_key: str,
    motion_speed: float = 1.0,
    motion_intensity: float = 0.75,
    output_width: int = REEL_WIDTH,
    output_height: int = REEL_HEIGHT,
    fps: int = REEL_FPS,
) -> tuple[list[str], int, float]:
    """Stage A: Render a single scene independently (3-4 finite PNG inputs, zero audio, zero xfade)."""
    out_w = max(2, int(output_width) & ~1)
    out_h = max(2, int(output_height) & ~1)
    out_fps = max(1, int(fps))
    bg_w = max(out_w, int(round(out_w * 1240 / REEL_WIDTH)) & ~1)
    bg_h = max(out_h, int(round(out_h * 2204 / REEL_HEIGHT)) & ~1)
    is_test_res = (out_w < REEL_WIDTH or out_h < REEL_HEIGHT)

    frames = max(4, int(round(max(0.25, float(duration)) * out_fps)))
    exact_dur = round(frames / float(out_fps), 6)
    filter_threads, codec_threads = _resolve_ffmpeg_threads()
    dec_t = min(2, codec_threads)

    cmd: list[str] = [
        ffmpeg_bin,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-filter_complex_threads",
        str(filter_threads),
    ]

    bg_i = 0
    cmd.extend(["-threads", str(dec_t), "-i", str(scene["bg_path"])])

    subj_i = 1
    cmd.extend(["-threads", str(dec_t), "-i", str(scene["subject_path"])])

    hud_i = 2
    cmd.extend(
        [
            "-threads",
            str(dec_t),
            "-loop",
            "1",
            "-framerate",
            str(out_fps),
            "-t",
            f"{exact_dur:.3f}",
            "-i",
            str(scene["hud_path"]),
        ]
    )

    shd_path = scene.get("shadow_path") if isinstance(scene, dict) else None
    shd_i: int | None = None
    if shd_path:
        shd_i = 3
        cmd.extend(["-threads", str(dec_t), "-i", str(shd_path)])

    filter_parts: list[str] = []
    blur_scale = max(0.25, float(out_w) / float(REEL_WIDTH))
    bg_spec = scene.get("bg_spec") if isinstance(scene, dict) else None

    # 1. Background plate (static blur once before zoompan, then subtle drift + hue/vignette)
    bg_motion = build_layer_motion_expr(
        layer="bg",
        scene_idx=scene_idx,
        frames=frames,
        style_id=style_key,
        speed=motion_speed,
        intensity=motion_intensity,
        output_width=out_w,
        output_height=out_h,
        fps=out_fps,
    )
    bg_pre_filters: list[str] = []
    bg_post_filters: list[str] = []
    if isinstance(bg_spec, dict):
        bg_int = max(0.0, min(1.0, float(bg_spec.get("gradient_intensity", 0.75))))
        blur_val = max(0, min(100, int(bg_spec.get("bg_blur", 0))))
        spot_pos = str(bg_spec.get("spotlight_position") or "top")
        if blur_val >= 8:
            sigma = round(max(0.5, (blur_val / 100.0) * 8.0 * blur_scale), 2)
            bg_pre_filters.append(f"gblur=sigma={sigma:.2f}")
        if bg_int >= 0.15:
            hue_deg = round(3.0 + bg_int * 10.0, 2)
            sat_amp = round(0.04 + bg_int * 0.10, 3)
            bg_post_filters.append(
                f"hue=h='{hue_deg}*sin(2*PI*t/6.0)':s='1+{sat_amp}*sin(2*PI*t/4.5)'"
            )
        spot_anchors = {
            "top": ("w/2", "h*0.24"),
            "center": ("w/2", "h*0.46"),
            "left": ("w*0.24", "h*0.38"),
            "right": ("w*0.76", "h*0.38"),
            "bottom": ("w/2", "h*0.76"),
        }
        vx, vy = spot_anchors.get(spot_pos, ("w/2", "h*0.24"))
        if not bg_spec.get("is_light", False):
            bg_post_filters.append(f"vignette=angle=PI/5:x0={vx}:y0={vy}")
    pre_chain = ("," + ",".join(bg_pre_filters)) if bg_pre_filters else ""
    post_chain = ("," + ",".join(bg_post_filters)) if bg_post_filters else ""
    filter_parts.append(
        f"[{bg_i}:v]scale={bg_w}:{bg_h}:force_original_aspect_ratio=increase,"
        f"crop={bg_w}:{bg_h}{pre_chain},{bg_motion}{post_chain},setsar=1,setpts=PTS-STARTPTS,format=rgba[bg]"
    )

    # 2. Optional independent shadow layer
    base_lbl = "bg"
    if shd_i is not None:
        shd_motion = build_layer_motion_expr(
            layer="shadow",
            scene_idx=scene_idx,
            frames=frames,
            style_id=style_key,
            speed=motion_speed,
            intensity=motion_intensity,
            output_width=out_w,
            output_height=out_h,
            fps=out_fps,
        )
        filter_parts.append(
            f"[{shd_i}:v]scale={out_w}:{out_h},{shd_motion},setsar=1,setpts=PTS-STARTPTS,format=rgba[shd]"
        )
        filter_parts.append(f"[{base_lbl}][shd]overlay=x=0:y=0:eof_action=repeat:format=auto[bsh]")
        base_lbl = "bsh"

    # 3. Pure authorized product cutout/frame (zero blur, hue, vignette, or stretch)
    subj_motion = build_layer_motion_expr(
        layer="subject",
        scene_idx=scene_idx,
        frames=frames,
        style_id=style_key,
        speed=motion_speed,
        intensity=motion_intensity,
        output_width=out_w,
        output_height=out_h,
        fps=out_fps,
    )
    filter_parts.append(
        f"[{subj_i}:v]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease,"
        f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2,{subj_motion},setsar=1,setpts=PTS-STARTPTS,format=rgba[subj]"
    )
    filter_parts.append(f"[{base_lbl}][subj]overlay=x=0:y=0:eof_action=repeat:format=auto[bs]")

    # 4. Smoothly animated finite HUD overlay (fade-in + slide-up)
    hud_fade_dur = round(min(0.50, max(0.12 if is_test_res else 0.18, (exact_dur * 0.16) / max(0.5, motion_speed))), 2)
    hud_y_expr = hud_entrance_overlay_y(exact_dur, speed=motion_speed, intensity=motion_intensity)
    filter_parts.append(
        f"[{hud_i}:v]scale={out_w}:{out_h},"
        f"setsar=1,setpts=PTS-STARTPTS,format=rgba,fade=t=in:st=0:d={hud_fade_dur:.2f}:alpha=1[hud]"
    )
    filter_parts.append(
        f"[bs][hud]overlay=x=0:y='{hud_y_expr}':eval=frame:eof_action=repeat:format=auto,"
        f"fps={out_fps},setpts=PTS-STARTPTS,format=yuv420p[vout]"
    )

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            "-an",
            "-frames:v",
            str(frames),
            "-t",
            f"{exact_dur:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "14",
            "-threads",
            str(codec_threads),
            "-r",
            str(out_fps),
            "-pix_fmt",
            "yuv420p",
            str(output_mp4_path),
        ]
    )
    return cmd, frames, exact_dur


def build_stage_b_join_ffmpeg_cmd(
    *,
    ffmpeg_bin: str,
    scene_mp4_paths: Sequence[Path],
    actual_durations: Sequence[float],
    output_mp4_path: Path,
    transitions: Sequence[str],
    transition_duration: float,
    output_fps: int = REEL_FPS,
    preset: str = "medium",
    enable_transitions: bool = True,
    preserve_subject_continuity: bool = True,
) -> tuple[list[str], float, list[float]]:
    """Stage B: Join pre-rendered scene MP4s with normalized timebases using xfade (or concat fallback)."""
    n_scenes = len(scene_mp4_paths)
    out_fps = max(1, int(output_fps))
    filter_threads, codec_threads = _resolve_ffmpeg_threads()
    dec_t = min(2, codec_threads)

    cmd: list[str] = [
        ffmpeg_bin,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-filter_complex_threads",
        str(filter_threads),
    ]
    for p in scene_mp4_paths:
        cmd.extend(["-threads", str(dec_t), "-i", str(p)])

    filter_parts: list[str] = []
    for idx in range(n_scenes):
        filter_parts.append(
            f"[{idx}:v]fps={out_fps},settb=1/{out_fps},setpts=PTS-STARTPTS,setsar=1,format=yuv420p[sv{idx}]"
        )

    min_dur = min(actual_durations) if actual_durations else 0.5
    eff_trans = 0.0
    if enable_transitions and n_scenes > 1 and transition_duration > 0:
        eff_trans = round(min(float(transition_duration), max(0.0, min_dur * 0.42)), 3)
        if eff_trans < 0.06:
            eff_trans = 0.0

    safe_transitions = sanitize_continuity_transitions(
        transitions,
        preserve_continuity=preserve_subject_continuity,
    )

    offsets: list[float] = []
    if n_scenes == 1:
        merged_label = "sv0"
    elif eff_trans > 0:
        prev = "sv0"
        running_dur = float(actual_durations[0])
        for idx in range(1, n_scenes):
            offset = round(max(0.0, running_dur - eff_trans), 3)
            offsets.append(offset)
            trans_name = str(safe_transitions[(idx - 1) % len(safe_transitions)])
            out_lbl = f"xf{idx}"
            filter_parts.append(
                f"[{prev}][sv{idx}]xfade=transition={trans_name}:duration={eff_trans:.3f}:offset={offset:.3f}[{out_lbl}]"
            )
            prev = out_lbl
            running_dur = offset + float(actual_durations[idx])
        merged_label = prev
    else:
        concat_inputs = "".join(f"[sv{idx}]" for idx in range(n_scenes))
        filter_parts.append(f"{concat_inputs}concat=n={n_scenes}:v=1:a=0[vcat]")
        merged_label = "vcat"

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            f"[{merged_label}]",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            str(preset),
            "-crf",
            "20",
            "-threads",
            str(codec_threads),
            "-r",
            str(out_fps),
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output_mp4_path),
        ]
    )
    return cmd, eff_trans, offsets


def build_stage_c_mux_ffmpeg_cmd(
    *,
    ffmpeg_bin: str,
    video_mp4_path: Path,
    music_audio_path: str | Path,
    output_mp4_path: Path,
    target_duration: float,
    music_volume: float = 0.75,
) -> list[str]:
    """Stage C: Stream-copy joined video and mux strictly finite faded instrumental audio."""
    safe_dur = max(0.5, float(target_duration))
    safe_vol = max(0.05, min(1.0, float(music_volume)))
    af_in_dur = round(min(0.6, safe_dur * 0.2), 2)
    af_out_dur = round(min(1.2, safe_dur * 0.35), 2)
    fade_out_start = max(0.0, safe_dur - af_out_dur)
    filter_threads, codec_threads = _resolve_ffmpeg_threads()
    audio_filter = (
        f"[1:a]atrim=0:{safe_dur:.3f},asetpts=PTS-STARTPTS,"
        f"volume={safe_vol:.2f},"
        f"afade=t=in:st=0:d={af_in_dur:.2f},"
        f"afade=t=out:st={fade_out_start:.2f}:d={af_out_dur:.2f}[aout]"
    )
    return [
        ffmpeg_bin,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-filter_complex_threads",
        str(filter_threads),
        "-i",
        str(video_mp4_path),
        "-stream_loop",
        "-1",
        "-t",
        f"{safe_dur + 0.5:.3f}",
        "-i",
        str(music_audio_path),
        "-filter_complex",
        audio_filter,
        "-map",
        "0:v:0",
        "-map",
        "[aout]",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-threads",
        str(min(2, codec_threads)),
        "-t",
        f"{safe_dur:.3f}",
        "-shortest",
        "-movflags",
        "+faststart",
        str(output_mp4_path),
    ]


def render_cinematic_layered_reel(
    *,
    scene_layers: Sequence[dict[str, str | Path]],
    music_audio_path: str | Path,
    output_mp4_path: str | Path,
    total_duration: float = 20.0,
    bpm: int = 120,
    animation_style: str = "cinematic_zoom",
    music_volume: float = 0.75,
    motion_config: dict | None = None,
    output_width: int = REEL_WIDTH,
    output_height: int = REEL_HEIGHT,
    fps: int = REEL_FPS,
    preset: str = "medium",
) -> dict:
    """Render a Premium Product Motion V3 commercial using a sequential 4-stage FFmpeg pipeline.

    Stage A: Render each scene independently with background, shadow, product & HUD layers.
    Stage B: Join rendered scenes with normalized timebases via xfade (concat fallback).
    Stage C: Stream-copy video and mux finite faded instrumental soundtrack.
    Stage D: Validate final MP4 with FFprobe and return full timing diagnostics.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg binary not found on PATH.")

    out = Path(output_mp4_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    n_scenes = len(scene_layers)
    if n_scenes == 0:
        raise ValueError("At least one scene layer specification is required.")

    out_w = max(2, int(output_width) & ~1)
    out_h = max(2, int(output_height) & ~1)
    out_fps = max(1, int(fps))
    is_test_res = (out_w < REEL_WIDTH or out_h < REEL_HEIGHT)
    eff_dur = max(1.5, float(total_duration)) if is_test_res else max(5.0, float(total_duration))

    norm_motion = normalize_motion_config(motion_config) if motion_config else {"mode": "manual", "style": None, "speed": 1.0, "intensity": 0.75}
    raw_style = norm_motion.get("style") or animation_style or "cinematic_zoom"
    resolved_style = resolve_motion_style(str(raw_style))
    style_key = str(resolved_style["id"])
    motion_speed = float(norm_motion["speed"])
    motion_intensity = float(norm_motion["intensity"])
    default_trans = float(resolved_style["default_transition_sec"])
    transitions = sanitize_continuity_transitions(
        tuple(resolved_style["transitions"]),
        preserve_continuity=True,
    )
    ffmpeg_ver = get_ffmpeg_version(ffmpeg)
    git_sha = get_git_commit_sha()
    filter_threads, codec_threads = _resolve_ffmpeg_threads()

    clip_durs, planned_trans, beat_cuts = compute_showcase_scene_timings(
        total_duration=eff_dur,
        scene_count=n_scenes,
        bpm=bpm,
        transition_duration=default_trans if n_scenes > 1 else 0.0,
    )

    t_pipeline_start = time.monotonic()
    stage_a_seconds = 0.0
    stage_b_seconds = 0.0
    stage_c_seconds = 0.0
    stage_a_scene_timings: list[float] = []
    actual_durations: list[float] = []
    used_transitions = n_scenes > 1 and planned_trans > 0
    xfade_offsets: list[float] = []
    eff_trans = 0.0

    with tempfile.TemporaryDirectory(prefix="ap_motion_v3_") as tmp_dir:
        tmp = Path(tmp_dir)
        scene_mp4_paths: list[Path] = []

        # Stage A: Render each scene independently
        for idx, scene in enumerate(scene_layers):
            scene_mp4 = tmp / f"scene_{idx:02d}.mp4"
            cmd_a, _frames, _exact_dur = build_scene_layer_ffmpeg_cmd(
                ffmpeg_bin=ffmpeg,
                scene=scene,
                scene_idx=idx,
                duration=clip_durs[idx],
                output_mp4_path=scene_mp4,
                style_key=style_key,
                motion_speed=motion_speed,
                motion_intensity=motion_intensity,
                output_width=out_w,
                output_height=out_h,
                fps=out_fps,
            )
            res_a = _run_ffmpeg_monitored(
                cmd_a,
                stage_name=f"stage_a_scene_{idx}",
                total_timeout=150.0,
                stall_timeout=45.0,
            )
            stage_a_scene_timings.append(res_a["elapsed_seconds"])
            stage_a_seconds += res_a["elapsed_seconds"]
            if res_a["returncode"] != 0:
                first_err = _extract_first_ffmpeg_error(res_a["stderr"])
                raise RuntimeError(
                    f"FFmpeg Stage A failed on scene {idx} ({ffmpeg_ver}): {first_err} | details: {res_a['stderr'][-360:]}"
                )
            actual_durations.append(probe_duration_seconds(scene_mp4))
            scene_mp4_paths.append(scene_mp4)

        # Stage B: Join rendered scenes with xfade (or concat fallback without re-rendering Stage A)
        joined_mp4 = tmp / "joined_scenes.mp4"
        cmd_b, eff_trans, xfade_offsets = build_stage_b_join_ffmpeg_cmd(
            ffmpeg_bin=ffmpeg,
            scene_mp4_paths=scene_mp4_paths,
            actual_durations=actual_durations,
            output_mp4_path=joined_mp4,
            transitions=transitions,
            transition_duration=planned_trans,
            output_fps=out_fps,
            preset=preset,
            enable_transitions=used_transitions,
        )
        res_b = _run_ffmpeg_monitored(
            cmd_b,
            stage_name="stage_b_xfade_join" if used_transitions else "stage_b_single_copy",
            total_timeout=180.0,
            stall_timeout=45.0,
        )
        stage_b_seconds += res_b["elapsed_seconds"]
        if res_b["returncode"] != 0 and used_transitions:
            used_transitions = False
            cmd_b_fb, eff_trans, xfade_offsets = build_stage_b_join_ffmpeg_cmd(
                ffmpeg_bin=ffmpeg,
                scene_mp4_paths=scene_mp4_paths,
                actual_durations=actual_durations,
                output_mp4_path=joined_mp4,
                transitions=transitions,
                transition_duration=0.0,
                output_fps=out_fps,
                preset=preset,
                enable_transitions=False,
            )
            res_b = _run_ffmpeg_monitored(
                cmd_b_fb,
                stage_name="stage_b_concat_fallback",
                total_timeout=180.0,
                stall_timeout=45.0,
            )
            stage_b_seconds += res_b["elapsed_seconds"]

        if res_b["returncode"] != 0:
            first_err = _extract_first_ffmpeg_error(res_b["stderr"])
            raise RuntimeError(
                f"FFmpeg Stage B join failed ({ffmpeg_ver}): {first_err} | details: {res_b['stderr'][-360:]}"
            )

        joined_dur = probe_duration_seconds(joined_mp4)
        used_transitions = bool(used_transitions and eff_trans > 0 and n_scenes > 1)

        # Stage C: Stream-copy video and mux strictly finite faded instrumental soundtrack
        cmd_c = build_stage_c_mux_ffmpeg_cmd(
            ffmpeg_bin=ffmpeg,
            video_mp4_path=joined_mp4,
            music_audio_path=music_audio_path,
            output_mp4_path=out,
            target_duration=joined_dur,
            music_volume=music_volume,
        )
        res_c = _run_ffmpeg_monitored(
            cmd_c,
            stage_name="stage_c_audio_mux",
            total_timeout=60.0,
            stall_timeout=30.0,
        )
        stage_c_seconds = res_c["elapsed_seconds"]
        if res_c["returncode"] != 0:
            first_err = _extract_first_ffmpeg_error(res_c["stderr"])
            raise RuntimeError(
                f"FFmpeg Stage C audio mux failed ({ffmpeg_ver}): {first_err} | details: {res_c['stderr'][-360:]}"
            )

    # Stage D: Validate final MP4 with FFprobe
    t_d = time.monotonic()
    probe = probe_video(out, expected_width=out_w, expected_height=out_h)
    stage_d_seconds = round(time.monotonic() - t_d, 3)
    render_elapsed = round(time.monotonic() - t_pipeline_start, 3)

    dur = float(probe.get("duration_seconds") or 0)
    probe["scene_count"] = n_scenes
    probe["animation_style"] = style_key
    probe["motion_style"] = style_key
    probe["motion_speed"] = norm_motion["speed"]
    probe["motion_intensity"] = norm_motion["intensity"]
    probe["motion_mode"] = norm_motion["mode"]
    probe["beat_synced"] = used_transitions
    probe["beat_cut_points"] = beat_cuts
    probe["bpm"] = bpm
    probe["music_only"] = True
    probe["subtitles_burned"] = False
    probe["layered_cinematic"] = True
    probe["independent_shadow_layer"] = any(isinstance(s, dict) and bool(s.get("shadow_path")) for s in scene_layers)
    probe["renderer_version"] = RENDERER_VERSION
    probe["pipeline"] = "staged_v3"
    probe["ffmpeg_version"] = ffmpeg_ver
    probe["ffmpeg_filter_threads"] = filter_threads
    probe["ffmpeg_codec_threads"] = codec_threads
    probe["git_commit_sha"] = git_sha
    probe["has_transitions"] = used_transitions
    probe["transition_duration_seconds"] = eff_trans
    probe["scene_durations"] = [round(d, 3) for d in actual_durations]
    probe["xfade_offsets"] = xfade_offsets
    probe["stage_timings_seconds"] = {
        "stage_a_total": round(stage_a_seconds, 3),
        "stage_a_scenes": stage_a_scene_timings,
        "stage_b_join": round(stage_b_seconds, 3),
        "stage_c_mux": round(stage_c_seconds, 3),
        "stage_d_probe": stage_d_seconds,
    }
    probe["render_elapsed_seconds"] = render_elapsed
    probe["render_preset"] = str(preset)
    probe["target_15_25s_met"] = TARGET_MIN_DURATION_SECONDS <= dur <= TARGET_MAX_DURATION_SECONDS
    return probe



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
    """Legacy narration + burned ASS subtitle command builder (opt-in music_only=False)."""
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
        frames = max(REEL_FPS, int(round(dur * REEL_FPS)))
        motion = _motion_expr_for_scene(idx, frames, animation_style="cinematic_zoom")
        filter_parts.append(
            f"[{idx}:v]scale=1200:2134:force_original_aspect_ratio=increase,"
            f"crop=1200:2134,{motion},setsar=1,format=yuv420p[s{idx}]"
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
    cmd.extend([
        "-filter_complex", ";".join(filter_parts),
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
    """Legacy narration + ASS subtitle vertical Reel renderer."""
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
    probe["music_only"] = False
    probe["subtitles_burned"] = True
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
    """Backward-compatible single-poster vertical Reel renderer."""
    return render_dynamic_reel(
        scene_paths=[poster_image_path],
        narration_audio_path=narration_audio_path,
        ass_subtitle_path=ass_subtitle_path,
        output_mp4_path=output_mp4_path,
        total_duration=float(total_duration or 15.0),
        fonts_dir=fonts_dir,
        transition_duration=0.0,
    )
