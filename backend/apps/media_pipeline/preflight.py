"""Preflight test for Tamil shaping, subtitles, and FFmpeg availability in CI/workers."""
from __future__ import annotations

import shutil
import sys
from apps.content.services.tamil_validator import validate_tamil_script
from apps.media_pipeline.image_renderer import check_raqm_support
from apps.media_pipeline.subtitles import build_ass, build_srt


def run_preflight() -> dict:
    sample_ta = "இன்று சிறந்த தள்ளுபடியில் கிடைக்கும் தயாரிப்பு ₹2,499 மட்டும். 5G மற்றும் AMOLED திரை வசதி."
    validation = validate_tamil_script(sample_ta)
    if not validation.valid:
        raise AssertionError(f"Tamil preflight validation failed: {validation.errors}")
    srt = build_srt(validation.normalized_text, 20.0)
    ass = build_ass(validation.normalized_text, 20.0, language="ta")
    assert "-->" in srt and "Dialogue:" in ass
    return {
        "tamil_valid": validation.valid,
        "raqm_available": check_raqm_support(),
        "ffmpeg_available": bool(shutil.which("ffmpeg")),
        "ffprobe_available": bool(shutil.which("ffprobe")),
        "python": sys.version.split()[0],
    }


if __name__ == "__main__":
    print(run_preflight())
