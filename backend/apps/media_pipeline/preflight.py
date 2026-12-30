"""Preflight test for Tamil shaping, font fallback, subtitles, and FFmpeg availability in CI/workers.

When run with --require-raqm and/or --require-ffmpeg, exits non-zero so GitHub Actions
halts BEFORE claiming any AutomationJob from the queue.
"""
from __future__ import annotations

import argparse
import shutil
import sys

from apps.content.services.tamil_validator import validate_tamil_script
from apps.media_pipeline.image_renderer import check_raqm_support, get_font_diagnostics
from apps.media_pipeline.subtitles import build_ass, build_srt


def run_preflight(*, require_raqm: bool = False, require_ffmpeg: bool = False) -> dict:
    sample_ta = "இன்று சிறந்த தள்ளுபடியில் கிடைக்கும் தயாரிப்பு ₹2,499 மட்டும். 5G மற்றும் AMOLED திரை வசதி."
    validation = validate_tamil_script(sample_ta)
    if not validation.valid:
        raise AssertionError(f"Tamil preflight validation failed: {validation.errors}")
    srt = build_srt(validation.normalized_text, 20.0, language="ta")
    ass = build_ass(validation.normalized_text, 20.0, language="ta")
    assert "-->" in srt and "Dialogue:" in ass

    raqm_available = check_raqm_support()
    font_diag = get_font_diagnostics()
    ffmpeg_available = bool(shutil.which("ffmpeg"))
    ffprobe_available = bool(shutil.which("ffprobe"))

    if require_raqm and not raqm_available:
        raise RuntimeError(
            "Pillow RAQM/HarfBuzz/FriBidi shaping is unavailable. "
            "Install libharfbuzz0b libfribidi0 libraqm0 before claiming render jobs."
        )
    if require_ffmpeg and not (ffmpeg_available and ffprobe_available):
        raise RuntimeError(
            "ffmpeg and/or ffprobe binaries are missing from PATH. "
            "Cannot execute video rendering job."
        )

    return {
        "tamil_valid": validation.valid,
        "raqm_available": raqm_available,
        "fonts_ready": font_diag["fonts_ready"],
        "tamil_font": font_diag["tamil_font"],
        "latin_font": font_diag["latin_font"],
        "ffmpeg_available": ffmpeg_available,
        "ffprobe_available": ffprobe_available,
        "python": sys.version.split()[0],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AffiliatePilot AI media pipeline preflight")
    parser.add_argument("--require-raqm", action="store_true", help="Fail if Pillow RAQM shaping is missing")
    parser.add_argument("--require-ffmpeg", action="store_true", help="Fail if ffmpeg/ffprobe are missing")
    args = parser.parse_args(argv)
    result = run_preflight(require_raqm=args.require_raqm, require_ffmpeg=args.require_ffmpeg)
    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
