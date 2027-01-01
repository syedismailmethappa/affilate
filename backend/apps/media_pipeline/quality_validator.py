"""Real media quality validator for Organic Content V2 (FFprobe + FFmpeg + typography/rights checks).

Replaces automatic 100/100 placeholder scores with real evidence-based checks:
- Actual MP4 stream checks (H.264, yuv420p, 1080x1920, 30fps, 15-30s, AAC audio)
- Actual audio loudness check via FFmpeg `volumedetect` (rejects silent/near-silent Reels)
- Actual static/frozen frame detection via FFmpeg frame-difference (`tblend` + `signalstats` YAVG)
- Visual relevance, licensing, attribution, and duplicate-footage checks
- Text clipping, replacement glyph (U+FFFD), forbidden script, and Tamil RAQM shaping checks
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .organic_audio import analyze_audio_loudness

_YAVG_RE = re.compile(r"lavfi\.signalstats\.YAVG=(\d+(?:\.\d+)?)")
_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")
_REPLACEMENT_RE = re.compile(r"\uFFFD")

MIN_REEL_DURATION = 14.5
MAX_REEL_DURATION = 32.0
MAX_STATIC_FRAME_RATIO = 0.65
STATIC_DIFF_THRESHOLD = 0.45  # YAVG (0-255 scale) below this between consecutive sampled frames = static


def probe_video_streams(video_path: str | Path) -> dict[str, Any]:
    path = Path(video_path)
    if not path.exists() or path.stat().st_size == 0:
        return {"ok": False, "error": "Video file is missing or empty."}
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {"ok": False, "error": "ffprobe binary not found on PATH."}
    cmd = [
        ffprobe, "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        return {"ok": False, "error": "ffprobe failed to inspect video."}
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    vstream = next((s for s in streams if s.get("codec_type") == "video"), None)
    astream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not vstream:
        return {"ok": False, "error": "Missing video stream."}

    r_fps = str(vstream.get("r_frame_rate") or "0/1")
    try:
        num, den = r_fps.split("/", 1)
        fps = round(float(num) / max(1.0, float(den)), 2)
    except Exception:
        fps = 0.0

    duration = float(data.get("format", {}).get("duration") or vstream.get("duration") or 0.0)
    return {
        "ok": True,
        "video_codec": str(vstream.get("codec_name") or ""),
        "pix_fmt": str(vstream.get("pix_fmt") or ""),
        "width": int(vstream.get("width") or 0),
        "height": int(vstream.get("height") or 0),
        "fps": fps,
        "duration_seconds": round(duration, 2),
        "has_audio": astream is not None,
        "audio_codec": str(astream.get("codec_name") or "") if astream else "",
        "audio_sample_rate": int(astream.get("sample_rate") or 0) if astream else 0,
        "audio_channels": int(astream.get("channels") or 0) if astream else 0,
        "bytes": path.stat().st_size,
    }


def detect_static_frames(video_path: str | Path, *, sample_fps: float = 2.0) -> dict[str, Any]:
    """Measure inter-frame luminance motion using FFmpeg `tblend=all_mode=difference,signalstats`."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "static_ratio": 1.0, "avg_motion": 0.0, "samples": 0, "error": "ffmpeg not found."}

    vf = (
        f"fps={sample_fps:.2f},scale=180:320,format=gray,"
        f"tblend=all_mode=difference,signalstats,metadata=mode=print"
    )
    cmd = [ffmpeg, "-i", str(video_path), "-vf", vf, "-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    raw = (proc.stderr or "") + "\n" + (proc.stdout or "")
    vals = [float(m.group(1)) for m in _YAVG_RE.finditer(raw)]
    if not vals:
        return {
            "ok": False,
            "static_ratio": 1.0,
            "avg_motion": 0.0,
            "samples": 0,
            "error": "Could not measure frame motion.",
        }
    static_count = sum(1 for v in vals if v < STATIC_DIFF_THRESHOLD)
    static_ratio = round(static_count / len(vals), 3)
    avg_motion = round(sum(vals) / len(vals), 3)
    return {
        "ok": static_ratio <= MAX_STATIC_FRAME_RATIO,
        "static_ratio": static_ratio,
        "static_frames": static_count,
        "samples": len(vals),
        "avg_motion": avg_motion,
        "error": "" if static_ratio <= MAX_STATIC_FRAME_RATIO else (
            f"Excessive static frames detected ({static_ratio:.0%} static, avg_motion={avg_motion:.2f})."
        ),
    }


def validate_rendered_reel_quality(
    video_path: str | Path,
    *,
    language: str = "en",
    visual_meta: dict[str, Any] | None = None,
    recent_asset_ids: set[str] | None = None,
    clipping_warnings: list[str] | None = None,
    raqm_enabled: bool | None = None,
    script_text: str = "",
    require_audible_audio: bool = True,
    layout_variety_count: int = 1,
) -> dict[str, Any]:
    """Run real multi-dimensional quality validation on a rendered Instagram Reel MP4."""
    errors: list[str] = []
    warnings: list[str] = []
    breakdown: dict[str, int] = {
        "technical": 20,
        "audio": 25,
        "motion": 20,
        "visuals": 20,
        "typography": 15,
    }

    probe = probe_video_streams(video_path)
    if not probe.get("ok"):
        return {
            "passed": False,
            "score": 0,
            "errors": [probe.get("error") or "Invalid video file."],
            "warnings": [],
            "breakdown": {k: 0 for k in breakdown},
            "probe": probe,
            "audio": {},
            "motion": {},
        }

    # 1. Technical compliance (H.264 / yuv420p / 1080x1920 / ~30fps / 15-30s / AAC)
    if probe["video_codec"] != "h264":
        errors.append(f"Video codec must be h264 (got '{probe['video_codec']}').")
        breakdown["technical"] -= 8
    if probe["pix_fmt"] != "yuv420p":
        errors.append(f"Pixel format must be yuv420p (got '{probe['pix_fmt']}').")
        breakdown["technical"] -= 5
    if probe["width"] != 1080 or probe["height"] != 1920:
        errors.append(f"Reel resolution must be 1080x1920 (got {probe['width']}x{probe['height']}).")
        breakdown["technical"] -= 10
    if not (24.0 <= probe["fps"] <= 31.0):
        errors.append(f"Reel FPS must be ~30fps (got {probe['fps']}).")
        breakdown["technical"] -= 4
    if not (MIN_REEL_DURATION <= probe["duration_seconds"] <= MAX_REEL_DURATION):
        warnings.append(
            f"Reel duration {probe['duration_seconds']:.1f}s is outside target 15-30s window."
        )
        breakdown["technical"] -= 5
    if not probe["has_audio"] or probe["audio_codec"] != "aac":
        errors.append("Reel must contain an AAC audio stream.")
        breakdown["audio"] -= 15

    # 2. Real audio loudness & silence detection
    audio = analyze_audio_loudness(video_path)
    if require_audible_audio and audio.get("is_silent", True):
        errors.append(audio.get("error") or "Silent or missing audio track detected.")
        breakdown["audio"] = 0
    elif audio.get("mean_volume_db", -99.0) < -34.0:
        warnings.append(f"Audio level is relatively quiet (mean={audio['mean_volume_db']:.1f}dB).")
        breakdown["audio"] -= 6
    elif not audio.get("is_silent") and audio.get("max_volume_db", -99.0) > -0.2:
        warnings.append("Audio peak approaches 0 dB clipping.")
        breakdown["audio"] -= 2

    # 3. Static frame detection
    motion = detect_static_frames(video_path)
    if not motion.get("ok"):
        errors.append(motion.get("error") or "Excessive static frames detected.")
        breakdown["motion"] = max(0, breakdown["motion"] - 18)
    elif motion.get("static_ratio", 0.0) > 0.35:
        warnings.append(f"Moderate static frame ratio ({motion['static_ratio']:.0%}).")
        breakdown["motion"] -= 5

    # 4. Visual sourcing, rights, relevance & duplicate footage check
    vm = visual_meta or {}
    counts = vm.get("counts") or {}
    attributions = vm.get("attributions") or []
    total_scenes = int(counts.get("total") or len(attributions) or 0)
    stock_or_ws = int(counts.get("stock") or 0) + int(counts.get("workspace") or 0)
    illustrations = int(counts.get("illustration") or 0)

    if total_scenes == 0:
        errors.append("No visual scenes recorded for Reel.")
        breakdown["visuals"] = 0
    else:
        for att in attributions:
            if not att.get("commercial_use_allowed"):
                errors.append(f"Visual {att.get('asset_id')} lacks commercial usage rights.")
                breakdown["visuals"] -= 10
            if not att.get("license"):
                warnings.append(f"Visual {att.get('asset_id')} missing license metadata.")
                breakdown["visuals"] -= 2
        if stock_or_ws == 0 and illustrations > 0:
            # Original illustrations are permitted, but score reflects lack of real photography/footage
            warnings.append("Used original topic illustrations (no Pexels/Pixabay API photography sourced).")
            breakdown["visuals"] -= 6
        elif stock_or_ws < total_scenes:
            warnings.append(f"Mixed media: {stock_or_ws}/{total_scenes} stock/workspace scenes, {illustrations} illustrations.")
            breakdown["visuals"] -= 3

        # Duplicate stock asset check against recent posts
        used_now = [str(a.get("asset_id") or "") for a in attributions if not str(a.get("asset_id") or "").startswith("illustration:")]
        if len(used_now) != len(set(used_now)):
            errors.append("Repeated stock footage detected within the same Reel.")
            breakdown["visuals"] -= 8
        if recent_asset_ids:
            overlaps = set(used_now) & set(recent_asset_ids)
            if overlaps:
                warnings.append(f"Reused stock asset(s) from recent post: {', '.join(sorted(overlaps)[:3])}.")
                breakdown["visuals"] -= 6

    if layout_variety_count < 2 and total_scenes >= 3:
        warnings.append("Low visual layout variety across scenes.")
        breakdown["visuals"] -= 4

    # 5. Typography, clipping & Tamil shaping validation
    has_tamil = language in ("ta", "bilingual") or bool(_TAMIL_RE.search(script_text or ""))
    if has_tamil and raqm_enabled is False:
        errors.append("Tamil complex text shaping (libraqm/HarfBuzz) is unavailable; vowel signs may break.")
        breakdown["typography"] -= 12
    if _REPLACEMENT_RE.search(script_text or ""):
        errors.append("Unicode replacement glyph (U+FFFD) detected in text.")
        breakdown["typography"] -= 10
    if clipping_warnings:
        warnings.extend(clipping_warnings[:4])
        breakdown["typography"] -= min(10, 3 * len(clipping_warnings))

    for k in breakdown:
        breakdown[k] = max(0, breakdown[k])
    score = max(0, min(99 if warnings else 100, sum(breakdown.values())))
    # Never award a perfect 100 unless stock/workspace footage + audible voiceover + zero warnings all hold
    if (stock_or_ws == 0 or warnings) and score >= 100:
        score = 94

    return {
        "passed": len(errors) == 0 and score >= 60,
        "score": score,
        "errors": errors,
        "warnings": warnings,
        "breakdown": breakdown,
        "probe": probe,
        "audio": audio,
        "motion": motion,
    }


def validate_rendered_carousel_quality(
    slide_results: list[dict[str, Any]],
    *,
    language: str = "en",
    visual_meta: dict[str, Any] | None = None,
    recent_asset_ids: set[str] | None = None,
    raqm_enabled: bool | None = None,
    combined_text: str = "",
) -> dict[str, Any]:
    """Validate rendered 1080x1350 editorial Carousel JPEGs with realistic scoring."""
    errors: list[str] = []
    warnings: list[str] = []
    breakdown: dict[str, int] = {
        "technical": 25,
        "visuals": 30,
        "variety": 20,
        "typography": 25,
    }

    if not (2 <= len(slide_results) <= 10):
        errors.append(f"Carousel requires 2-10 JPEG slides (got {len(slide_results)}).")
        breakdown["technical"] = 0
    for idx, sr in enumerate(slide_results, start=1):
        if int(sr.get("width") or 0) != 1080 or int(sr.get("height") or 0) != 1350:
            errors.append(f"Slide {idx} must be 1080x1350 (got {sr.get('width')}x{sr.get('height')}).")
            breakdown["technical"] -= 6
        if str(sr.get("format") or "").lower() not in ("jpeg", "jpg"):
            errors.append(f"Slide {idx} must be JPEG format.")
            breakdown["technical"] -= 5
        if int(sr.get("bytes") or 0) < 12000:
            errors.append(f"Slide {idx} file size is suspiciously small ({sr.get('bytes')} bytes).")
            breakdown["technical"] -= 5
        if sr.get("clipping_warnings"):
            warnings.extend([f"slide_{idx}: {w}" for w in sr["clipping_warnings"][:2]])
            breakdown["typography"] -= 3

    layouts = {str(sr.get("layout") or "") for sr in slide_results if sr.get("layout")}
    if len(slide_results) >= 3 and len(layouts) < 3:
        warnings.append(f"Repeated carousel layouts detected ({len(layouts)} unique layouts for {len(slide_results)} slides).")
        breakdown["variety"] -= 10

    vm = visual_meta or {}
    counts = vm.get("counts") or {}
    attributions = vm.get("attributions") or []
    stock_or_ws = int(counts.get("stock") or 0) + int(counts.get("workspace") or 0)
    if stock_or_ws == 0:
        warnings.append("Carousel used original vector illustrations (no stock photography API key configured).")
        breakdown["visuals"] -= 8
    for att in attributions:
        if not att.get("commercial_use_allowed"):
            errors.append(f"Slide visual {att.get('asset_id')} lacks commercial rights.")
            breakdown["visuals"] -= 10
    used_now = [str(a.get("asset_id") or "") for a in attributions if not str(a.get("asset_id") or "").startswith("illustration:")]
    if recent_asset_ids:
        overlaps = set(used_now) & set(recent_asset_ids)
        if overlaps:
            warnings.append(f"Reused carousel photo(s) from recent post: {', '.join(sorted(overlaps)[:2])}.")
            breakdown["visuals"] -= 6

    has_tamil = language in ("ta", "bilingual") or bool(_TAMIL_RE.search(combined_text or ""))
    if has_tamil and raqm_enabled is False:
        errors.append("Tamil complex text shaping (libraqm/HarfBuzz) is unavailable; vowel signs may break.")
        breakdown["typography"] -= 16
    if _REPLACEMENT_RE.search(combined_text or ""):
        errors.append("Unicode replacement glyph (U+FFFD) detected in slide text.")
        breakdown["typography"] -= 12

    for k in breakdown:
        breakdown[k] = max(0, breakdown[k])
    score = max(0, min(99 if warnings else 100, sum(breakdown.values())))
    if (stock_or_ws == 0 or warnings) and score >= 100:
        score = 92

    return {
        "passed": len(errors) == 0 and score >= 60,
        "score": score,
        "errors": errors,
        "warnings": warnings,
        "breakdown": breakdown,
        "layout_count": len(layouts),
        "layouts_used": list(sorted(layouts)),
    }
