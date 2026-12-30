"""FFmpeg / FFprobe vertical Reel pipeline (1080x1920, H.264, AAC, 30fps, narration-only audio)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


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
    if int(v_stream.get("width", 0)) != 1080 or int(v_stream.get("height", 0)) != 1920:
        raise ValueError("Rendered output dimensions must be 1080x1920.")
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


def render_vertical_reel(
    *,
    poster_image_path: str | Path,
    narration_audio_path: str | Path,
    ass_subtitle_path: str | Path,
    output_mp4_path: str | Path,
    fonts_dir: str | Path | None = None,
) -> dict:
    """Compose a vertical 1080x1920 30fps H.264/AAC Reel using narration-only audio and burned ASS subtitles."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg binary not found on PATH.")

    ass_escaped = _escape_ass_filter_path(ass_subtitle_path)
    ass_filter = f"ass='{ass_escaped}'"
    if fonts_dir and Path(fonts_dir).exists():
        fonts_escaped = _escape_ass_filter_path(fonts_dir)
        ass_filter = f"ass='{ass_escaped}':fontsdir='{fonts_escaped}'"

    out = Path(output_mp4_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-loop", "1",
        "-i", str(poster_image_path),
        "-i", str(narration_audio_path),
        "-vf", f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,{ass_filter}",
        "-c:v", "libx264",
        "-preset", "medium",
        "-r", "30",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-ar", "44100",
        "-shortest",
        "-movflags", "+faststart",
        str(out),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if res.returncode != 0:
        err_tail = (res.stderr or res.stdout or "FFmpeg failed")[-320:]
        raise RuntimeError(f"FFmpeg render error: {err_tail}")
    return probe_video(out)
