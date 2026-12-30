"""FFmpeg / FFprobe vertical Reel pipeline (1080x1920, H.264, AAC, 30fps, narration-only audio)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


def probe_video(video_path: str | Path) -> dict:
    """Validate rendered MP4 stream metadata using FFprobe."""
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
        str(video_path),
    ]
    res = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30)
    data = json.loads(res.stdout)
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v_stream or v_stream.get("codec_name") != "h264":
        raise ValueError("Rendered output is missing an H.264 video stream.")
    if int(v_stream.get("width", 0)) != 1080 or int(v_stream.get("height", 0)) != 1920:
        raise ValueError("Rendered output dimensions must be 1080x1920.")
    if not a_stream or a_stream.get("codec_name") != "aac":
        raise ValueError("Rendered output is missing an AAC narration audio stream.")
    duration = float(data.get("format", {}).get("duration", 0))
    return {
        "valid": True,
        "width": int(v_stream["width"]),
        "height": int(v_stream["height"]),
        "video_codec": v_stream["codec_name"],
        "audio_codec": a_stream["codec_name"],
        "duration_seconds": round(duration, 2),
    }


def render_vertical_reel(
    *,
    poster_image_path: str | Path,
    narration_audio_path: str | Path,
    ass_subtitle_path: str | Path,
    output_mp4_path: str | Path,
) -> dict:
    """Compose a vertical 1080x1920 30fps H.264/AAC Reel using narration-only audio and burned ASS subtitles."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg binary not found on PATH.")

    ass_escaped = str(ass_subtitle_path).replace("\\", "/").replace(":", "\\:")
    cmd = [
        ffmpeg,
        "-y",
        "-loop", "1",
        "-i", str(poster_image_path),
        "-i", str(narration_audio_path),
        "-vf", f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,ass='{ass_escaped}'",
        "-c:v", "libx264",
        "-preset", "medium",
        "-r", "30",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-shortest",
        "-movflags", "+faststart",
        str(output_mp4_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=300)
    return probe_video(output_mp4_path)
