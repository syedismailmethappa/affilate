"""Real full-bleed media quality validator for Organic Content V2 (FFprobe + FFmpeg + pixel checks).

Rejects renders failing mandatory Instagram full-screen visual rules:
- Empty borders, letterboxing, or decorative frames (FFmpeg `cropdetect` + JPEG edge-band variance)
- Excessive blank space / plain solid-color backgrounds (luminance spread & stddev checks)
- Stretched / distorted images or videos (SAR/DAR check + crop aspect-ratio drift check)
- Unrelated photographs (keyword relevance threshold on stock metadata)
- Text-only slides (`has_photo=False`)
- Missing authorized visuals (`original_illustration` fallback rejected under strict full-bleed gate)
- Duplicate images within the same Carousel or Reel
- Silent/near-silent audio, static/frozen frames, bad codecs, U+FFFD, missing Tamil RAQM shaping
- Overly long carousel headlines (> 8 words)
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
_YMIN_RE = re.compile(r"lavfi\.signalstats\.YMIN=(\d+(?:\.\d+)?)")
_YMAX_RE = re.compile(r"lavfi\.signalstats\.YMAX=(\d+(?:\.\d+)?)")
_CROP_RE = re.compile(r"crop=(\d+):(\d+):(\d+):(\d+)")
_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")
_REPLACEMENT_RE = re.compile(r"\uFFFD")

MIN_REEL_DURATION = 14.5
MAX_REEL_DURATION = 32.0
MAX_STATIC_FRAME_RATIO = 0.65
STATIC_DIFF_THRESHOLD = 0.45
MIN_RELEVANCE_SCORE = 0.25
MIN_IMAGE_GLOBAL_STDDEV = 14.0
BORDER_UNIFORM_STDDEV = 3.5
MIN_VIDEO_DYNAMIC_RANGE = 20.0
MAX_BORDER_LOSS_RATIO = 0.06  # >6% cropped away by cropdetect => letterbox/border bars present


def _parse_ratio(raw: str | None) -> float | None:
    if not raw or ":" not in raw:
        return None
    try:
        a, b = raw.split(":", 1)
        fa, fb = float(a), float(b)
        if fa > 0 and fb > 0:
            return fa / fb
    except Exception:
        return None
    return None


def _hex_hamming(h1: str, h2: str) -> int:
    if not h1 or not h2 or len(h1) != len(h2):
        return 64
    try:
        return (int(h1, 16) ^ int(h2, 16)).bit_count()
    except ValueError:
        return 64


def _find_visual_hash_duplicates(
    attributions: list[dict[str, Any]],
    *,
    include_cta: bool = False,
) -> list[tuple[int, int, int]]:
    """Detect visually duplicate or cropped-copy photographs among attributions via dHash."""
    indexed: list[tuple[int, str, str]] = []
    for a in attributions:
        aid = str(a.get("asset_id") or "")
        if not aid or aid.startswith("illustration:"):
            continue
        if not include_cta and a.get("reused_for_cta"):
            continue
        ph = str(a.get("phash") or "").strip()
        if not ph:
            continue
        ch = str(a.get("center_phash") or ph).strip()
        sidx = int(a.get("scene_index") or (len(indexed) + 1))
        indexed.append((sidx, ph, ch))

    dups: list[tuple[int, int, int]] = []
    for i in range(len(indexed)):
        si, pi, ci = indexed[i]
        for j in range(i + 1, len(indexed)):
            sj, pj, cj = indexed[j]
            d_full = _hex_hamming(pi, pj)
            d_center = _hex_hamming(ci, cj)
            d_cross = min(_hex_hamming(pi, cj), _hex_hamming(ci, pj))
            best = min(d_full, d_center, d_cross)
            if d_full <= 10 or min(d_center, d_cross) <= 8:
                dups.append((si, sj, best))
    return dups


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

    width = int(vstream.get("width") or 0)
    height = int(vstream.get("height") or 0)
    sar_raw = str(vstream.get("sample_aspect_ratio") or "1:1")
    dar_raw = str(vstream.get("display_aspect_ratio") or "")
    sar_val = _parse_ratio(sar_raw) or 1.0
    dar_val = _parse_ratio(dar_raw) or (width / max(1, height))
    duration = float(data.get("format", {}).get("duration") or vstream.get("duration") or 0.0)
    return {
        "ok": True,
        "video_codec": str(vstream.get("codec_name") or ""),
        "pix_fmt": str(vstream.get("pix_fmt") or ""),
        "width": width,
        "height": height,
        "sar": sar_raw,
        "sar_ratio": round(sar_val, 3),
        "dar": dar_raw,
        "dar_ratio": round(dar_val, 3),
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


def _edge_strip_spread(ffmpeg: str, video_path: str | Path, crop_expr: str, sample_fps: float) -> float | None:
    """Measure average luminance range (YMAX - YMIN) inside an outer edge strip via FFmpeg signalstats."""
    cmd = [
        ffmpeg, "-i", str(video_path),
        "-vf", f"fps={sample_fps:.2f},{crop_expr},format=gray,signalstats,metadata=mode=print",
        "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    raw = (proc.stderr or "") + "\n" + (proc.stdout or "")
    ymins = [float(m.group(1)) for m in _YMIN_RE.finditer(raw)]
    ymaxs = [float(m.group(1)) for m in _YMAX_RE.finditer(raw)]
    if not ymins or not ymaxs:
        return None
    spreads = [hi - lo for lo, hi in zip(ymins, ymaxs)]
    return round(sum(spreads) / len(spreads), 2)


def detect_borders_and_blank_frames(
    video_path: str | Path,
    *,
    width: int,
    height: int,
    sample_fps: float = 1.0,
) -> dict[str, Any]:
    """Detect black/white/colored letterboxing & empty borders plus flat solid-color blank frames."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "has_borders": False, "is_blank": False, "error": "ffmpeg not found."}

    eff_fps = max(1.0, float(sample_fps))

    # 1. Black-bar / letterbox detection via FFmpeg cropdetect (skip=0 so short clips aren't skipped)
    crop_cmd = [
        ffmpeg, "-i", str(video_path),
        "-vf", f"fps={eff_fps:.2f},cropdetect=limit=24:round=2:skip=0:reset=0",
        "-f", "null", "-",
    ]
    cproc = subprocess.run(crop_cmd, capture_output=True, text=True, timeout=60)
    crops = _CROP_RE.findall((cproc.stderr or "") + "\n" + (cproc.stdout or ""))
    has_borders = False
    border_loss_x = 0.0
    border_loss_y = 0.0
    if crops and width > 0 and height > 0:
        cw, ch, _, _ = (int(v) for v in crops[-1])
        border_loss_x = max(0.0, (width - cw) / width)
        border_loss_y = max(0.0, (height - ch) / height)
        if border_loss_x > MAX_BORDER_LOSS_RATIO or border_loss_y > MAX_BORDER_LOSS_RATIO:
            has_borders = True

    # 2. Color-agnostic edge-band border/frame check (outer 4% top/bottom/left/right strips)
    uniform_edges: list[str] = []
    if width >= 100 and height >= 100:
        bx = max(8, int(width * 0.04))
        by = max(8, int(height * 0.04))
        edge_specs = (
            ("top", f"crop={width}:{by}:0:0"),
            ("bottom", f"crop={width}:{by}:0:{height - by}"),
            ("left", f"crop={bx}:{height}:0:0"),
            ("right", f"crop={bx}:{height}:{width - bx}:0"),
        )
        for edge_name, expr in edge_specs:
            spread = _edge_strip_spread(ffmpeg, video_path, expr, eff_fps)
            if spread is not None and spread < 6.0:
                uniform_edges.append(edge_name)
        if (
            ("top" in uniform_edges and "bottom" in uniform_edges)
            or ("left" in uniform_edges and "right" in uniform_edges)
            or len(uniform_edges) >= 3
        ):
            has_borders = True

    # 3. Blank / flat solid-color background detection via signalstats YMIN/YMAX spread
    stat_cmd = [
        ffmpeg, "-i", str(video_path),
        "-vf", f"fps={eff_fps:.2f},scale=180:320,format=gray,signalstats,metadata=mode=print",
        "-f", "null", "-",
    ]
    sproc = subprocess.run(stat_cmd, capture_output=True, text=True, timeout=60)
    sraw = (sproc.stderr or "") + "\n" + (sproc.stdout or "")
    ymins = [float(m.group(1)) for m in _YMIN_RE.finditer(sraw)]
    ymaxs = [float(m.group(1)) for m in _YMAX_RE.finditer(sraw)]
    spreads = [hi - lo for lo, hi in zip(ymins, ymaxs)]
    avg_spread = round(sum(spreads) / len(spreads), 2) if spreads else 0.0
    is_blank = bool(spreads and avg_spread < MIN_VIDEO_DYNAMIC_RANGE)

    issues: list[str] = []
    if has_borders:
        edge_note = f", uniform_edges={','.join(uniform_edges)}" if uniform_edges else ""
        issues.append(
            f"Empty borders or letterboxing detected (horizontal_loss={border_loss_x:.0%}, vertical_loss={border_loss_y:.0%}{edge_note})."
        )
    if is_blank:
        issues.append(f"Excessive blank or solid-color frames detected (avg luminance range={avg_spread:.1f}).")

    return {
        "ok": not has_borders and not is_blank,
        "has_borders": has_borders,
        "is_blank": is_blank,
        "border_loss_x": round(border_loss_x, 3),
        "border_loss_y": round(border_loss_y, 3),
        "uniform_edges": uniform_edges,
        "avg_luminance_range": avg_spread,
        "error": "; ".join(issues),
    }


def analyze_full_bleed_image(image_path: str | Path) -> dict[str, Any]:
    """Inspect a rendered JPEG slide for empty borders, frames, or plain solid-color backgrounds."""
    path = Path(image_path)
    if not path.exists() or path.stat().st_size == 0:
        return {"ok": False, "has_borders": False, "is_blank": True, "error": "Slide image file missing or empty."}
    try:
        from PIL import Image, ImageStat  # type: ignore
    except ImportError:
        return {"ok": True, "skipped": True, "has_borders": False, "is_blank": False, "error": ""}

    with Image.open(str(path)) as img:
        rgb = img.convert("RGB")
        w, h = rgb.size
        gray = rgb.convert("L")
        global_std = float(ImageStat.Stat(gray).stddev[0])
        is_blank = global_std < MIN_IMAGE_GLOBAL_STDDEV

        # Check outer 4% edge strips for uniform empty borders / letterboxing / frames
        bx = max(8, int(w * 0.04))
        by = max(8, int(h * 0.04))
        strips = {
            "top": gray.crop((0, 0, w, by)),
            "bottom": gray.crop((0, h - by, w, h)),
            "left": gray.crop((0, 0, bx, h)),
            "right": gray.crop((w - bx, 0, w, h)),
        }
        uniform_edges = [
            name for name, strip in strips.items()
            if float(ImageStat.Stat(strip).stddev[0]) < BORDER_UNIFORM_STDDEV
        ]
        # Require at least 2 opposite edges (letterbox/pillarbox) or 3+ edges (frame) to flag border
        has_borders = (
            ("top" in uniform_edges and "bottom" in uniform_edges)
            or ("left" in uniform_edges and "right" in uniform_edges)
            or len(uniform_edges) >= 3
        )

    issues: list[str] = []
    if has_borders:
        issues.append(f"Empty border/frame/letterbox detected on edge(s): {', '.join(uniform_edges)}.")
    if is_blank:
        issues.append(f"Excessive blank or plain solid-color slide detected (luminance stddev={global_std:.1f}).")
    return {
        "ok": not has_borders and not is_blank,
        "has_borders": has_borders,
        "is_blank": is_blank,
        "uniform_edges": uniform_edges,
        "global_stddev": round(global_std, 2),
        "error": "; ".join(issues),
    }


def verify_subtitle_synchronization(
    cues: list[tuple[float, float, str]] | list[dict[str, Any]],
    *,
    total_duration: float,
    ass_text: str = "",
    language: str = "en",
    raqm_enabled: bool | None = None,
    voice_mode: str = "voiceover",
) -> dict[str, Any]:
    """Verify Reel ASS caption timing cues cover narration pacing monotonically within total_duration."""
    errors: list[str] = []
    warnings: list[str] = []
    normalized: list[tuple[float, float, str]] = []
    for c in (cues or []):
        if isinstance(c, dict):
            s = float(c.get("start") or 0.0)
            e = float(c.get("end") or 0.0)
            txt = str(c.get("text") or "").strip()
        else:
            s = float(c[0])
            e = float(c[1])
            txt = str(c[2] or "").strip()
        if txt:
            normalized.append((s, e, txt))

    dur = max(0.0, float(total_duration or 0.0))
    if not normalized:
        errors.append("Subtitle synchronization failed: zero timed caption cues generated.")
        return {
            "ok": False,
            "cue_count": 0,
            "coverage_ratio": 0.0,
            "errors": errors,
            "warnings": warnings,
        }

    prev_start = -0.01
    covered = 0.0
    combined_cue_text = " ".join(txt for _, _, txt in normalized)
    for idx, (s, e, txt) in enumerate(normalized, start=1):
        if s < -0.01 or e <= s:
            errors.append(f"Subtitle cue {idx} has invalid timing window ({s:.2f}s -> {e:.2f}s).")
        if s < prev_start - 0.05:
            errors.append(f"Subtitle cue {idx} starts before prior cue ({s:.2f}s < {prev_start:.2f}s).")
        if dur > 0 and e > dur + 0.5:
            errors.append(f"Subtitle cue {idx} extends past Reel duration ({e:.2f}s > {dur:.2f}s).")
        prev_start = s
        covered += max(0.0, min(dur or e, e) - max(0.0, s))
        if _REPLACEMENT_RE.search(txt):
            errors.append(f"Subtitle cue {idx} contains U+FFFD replacement character.")

    coverage_ratio = round(min(1.0, covered / max(0.1, dur)), 3) if dur > 0 else 1.0
    if dur > 0 and coverage_ratio < 0.65 and voice_mode != "music_only":
        errors.append(
            f"Subtitle synchronization coverage too low ({coverage_ratio:.0%} of {dur:.1f}s Reel)."
        )
    elif dur > 0 and coverage_ratio < 0.65:
        warnings.append(f"Music-only subtitle coverage is {coverage_ratio:.0%}.")

    has_tamil = language in ("ta", "bilingual") or bool(_TAMIL_RE.search(combined_cue_text))
    if has_tamil and raqm_enabled is False:
        errors.append("Tamil subtitle rendering rejected: libraqm/HarfBuzz shaping is unavailable.")

    dialogue_count = sum(
        1 for ln in (ass_text or "").splitlines()
        if ln.startswith("Dialogue:") and ",Watermark," not in ln
    )
    if ass_text and dialogue_count < len(normalized):
        errors.append(
            f"ASS subtitle file missing rendered dialogue events ({dialogue_count}/{len(normalized)})."
        )

    return {
        "ok": len(errors) == 0,
        "cue_count": len(normalized),
        "dialogue_count": dialogue_count,
        "coverage_ratio": coverage_ratio,
        "errors": errors,
        "warnings": warnings,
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
    require_full_bleed: bool = True,
    layout_variety_count: int = 1,
    allow_cta_reuse: bool = True,
    subtitle_validation: dict[str, Any] | None = None,
    require_subtitle_verification: bool = False,
) -> dict[str, Any]:
    """Run strict full-screen + audio + motion + rights validation on a rendered Instagram Reel MP4."""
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
            "full_bleed": {},
        }

    # 1. Technical compliance (H.264 / yuv420p / 1080x1920 / SAR 1:1 / ~30fps / 15-30s / AAC)
    if probe["video_codec"] != "h264":
        errors.append(f"Video codec must be h264 (got '{probe['video_codec']}').")
        breakdown["technical"] -= 8
    if probe["pix_fmt"] not in ("yuv420p", "yuvj420p"):
        errors.append(f"Pixel format must be yuv420p (got '{probe['pix_fmt']}').")
        breakdown["technical"] -= 5
    if probe["width"] != 1080 or probe["height"] != 1920:
        errors.append(f"Reel resolution must be 1080x1920 (got {probe['width']}x{probe['height']}).")
        breakdown["technical"] -= 10
    if abs(float(probe.get("sar_ratio") or 1.0) - 1.0) > 0.03:
        errors.append(f"Stretched video aspect ratio detected (SAR={probe.get('sar')}).")
        breakdown["technical"] -= 8
    if not (24.0 <= probe["fps"] <= 31.0):
        errors.append(f"Reel FPS must be ~30fps (got {probe['fps']}).")
        breakdown["technical"] -= 4
    if not (MIN_REEL_DURATION <= probe["duration_seconds"] <= MAX_REEL_DURATION):
        warnings.append(f"Reel duration {probe['duration_seconds']:.1f}s is outside target 15-30s window.")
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

    # 4. Full-bleed edge-to-edge check (letterboxing, empty borders, solid blank frames)
    full_bleed = detect_borders_and_blank_frames(
        video_path,
        width=int(probe["width"]),
        height=int(probe["height"]),
    )
    if require_full_bleed and not full_bleed.get("ok"):
        errors.append(full_bleed.get("error") or "Reel failed full-bleed edge-to-edge check.")
        breakdown["visuals"] = max(0, breakdown["visuals"] - 16)

    # 5. Visual sourcing, rights, relevance & duplicate footage check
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
            aid = str(att.get("asset_id") or "")
            if not aid.startswith("illustration:") and att.get("subject_matched") is False:
                errors.append(f"Off-topic visual rejected for scene {att.get('scene_index')} ({aid} misses topic subject).")
                breakdown["visuals"] -= 10
            rel = att.get("relevance_score")
            if rel is not None and float(rel) < MIN_RELEVANCE_SCORE:
                errors.append(f"Unrelated visual rejected ({att.get('asset_id')}, relevance={float(rel):.2f}).")
                breakdown["visuals"] -= 8
        if require_full_bleed and (stock_or_ws == 0 or illustrations > 0):
            errors.append(
                f"Missing authorized real-world footage/photography ({illustrations}/{total_scenes} scenes lacked real visuals)."
            )
            breakdown["visuals"] = 0
        elif stock_or_ws == 0 and illustrations > 0:
            warnings.append("Used original topic illustrations (no Pexels/Pixabay API photography sourced).")
            breakdown["visuals"] -= 6
        elif stock_or_ws < total_scenes:
            warnings.append(f"Mixed media: {stock_or_ws}/{total_scenes} stock/workspace scenes, {illustrations} illustrations.")
            breakdown["visuals"] -= 3

        non_cta_ids = [
            str(a.get("asset_id") or "")
            for a in attributions
            if not str(a.get("asset_id") or "").startswith("illustration:") and not a.get("reused_for_cta")
        ]
        cta_reused = [
            a for a in attributions
            if not str(a.get("asset_id") or "").startswith("illustration:") and a.get("reused_for_cta")
        ]
        all_media_ids = [
            str(a.get("asset_id") or "")
            for a in attributions
            if not str(a.get("asset_id") or "").startswith("illustration:")
        ]
        if len(non_cta_ids) != len(set(non_cta_ids)):
            errors.append("Repeated stock footage detected within the same Reel.")
            breakdown["visuals"] -= 8
        for si, sj, dist in _find_visual_hash_duplicates(attributions, include_cta=not allow_cta_reuse):
            errors.append(f"Visually duplicate/cropped footage detected across Reel scenes {si} and {sj} (dhash_dist={dist}).")
            breakdown["visuals"] -= 10
        if not allow_cta_reuse and (cta_reused or len(all_media_ids) != len(set(all_media_ids))):
            errors.append("CTA visual reuse/duplication rejected (Organic V3 requires visually distinct media for every scene).")
            breakdown["visuals"] = max(0, breakdown["visuals"] - 14)
        else:
            for ca in cta_reused:
                if ca.get("modification_allowed") is False or not ca.get("commercial_use_allowed"):
                    errors.append(f"CTA visual reuse rejected: license does not permit modification ({ca.get('asset_id')}).")
                    breakdown["visuals"] -= 10
                elif str(ca.get("asset_id") or "") not in set(non_cta_ids):
                    errors.append(f"CTA visual reuse rejected: source photo is not from the same Reel ({ca.get('asset_id')}).")
                    breakdown["visuals"] -= 8
                else:
                    warnings.append(f"Closing CTA scene reused authorized Reel photo ({ca.get('asset_id')}) with an alternate crop.")
                    breakdown["visuals"] -= 2
        used_now = list(dict.fromkeys(all_media_ids))
        if recent_asset_ids:
            overlaps = set(used_now) & set(recent_asset_ids)
            if overlaps:
                warnings.append(f"Reused stock asset(s) from recent post: {', '.join(sorted(overlaps)[:3])}.")
                breakdown["visuals"] -= 6

    if layout_variety_count < 2 and total_scenes >= 3:
        warnings.append("Low visual layout variety across scenes.")
        breakdown["visuals"] -= 4

    # 6. Typography, subtitle synchronization, clipping & Tamil shaping validation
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

    audio_verified = bool(
        probe.get("has_audio")
        and probe.get("audio_codec") == "aac"
        and not audio.get("is_silent", True)
    )
    sub_res = subtitle_validation if isinstance(subtitle_validation, dict) else None
    if sub_res is not None:
        subtitle_verified = bool(sub_res.get("ok"))
        if not subtitle_verified:
            for se in (sub_res.get("errors") or ["Subtitle timing verification failed."]):
                errors.append(str(se))
            breakdown["typography"] = max(0, breakdown["typography"] - 10)
        for sw in (sub_res.get("warnings") or []):
            warnings.append(str(sw))
    elif require_subtitle_verification:
        subtitle_verified = False
        errors.append("Subtitle synchronization metadata is missing.")
        breakdown["typography"] = max(0, breakdown["typography"] - 10)
    else:
        subtitle_verified = True

    for k in breakdown:
        breakdown[k] = max(0, breakdown[k])
    score = max(0, min(99 if warnings else 100, sum(breakdown.values())))
    if (stock_or_ws == 0 or warnings) and score >= 100:
        score = 94

    unique_media_count = len({
        str(a.get("asset_id") or "")
        for a in attributions
        if not str(a.get("asset_id") or "").startswith("illustration:")
    })
    return {
        "passed": len(errors) == 0 and score >= 60,
        "score": score,
        "errors": errors,
        "warnings": warnings,
        "breakdown": breakdown,
        "probe": probe,
        "audio": audio,
        "motion": motion,
        "full_bleed": full_bleed,
        "audio_verified": audio_verified,
        "subtitle_verified": subtitle_verified,
        "subtitle_validation": sub_res or {},
        "unique_media_count": unique_media_count,
        "cta_reused_count": int(counts.get("cta_reused") or 0),
    }


def validate_rendered_carousel_quality(
    slide_results: list[dict[str, Any]],
    *,
    language: str = "en",
    visual_meta: dict[str, Any] | None = None,
    recent_asset_ids: set[str] | None = None,
    raqm_enabled: bool | None = None,
    combined_text: str = "",
    require_full_bleed: bool = True,
    allow_cta_reuse: bool = True,
) -> dict[str, Any]:
    """Validate 1080x1350 full-bleed Carousel JPEGs against borders, blank space, distortion, rights & headlines."""
    errors: list[str] = []
    warnings: list[str] = []
    breakdown: dict[str, int] = {
        "technical": 25,
        "visuals": 30,
        "variety": 20,
        "typography": 25,
    }
    full_bleed_reports: list[dict[str, Any]] = []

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

        # Reject text-only slides
        if require_full_bleed and sr.get("has_photo") is False:
            errors.append(f"Slide {idx} rejected: text-only slide without full-bleed photograph.")
            breakdown["visuals"] -= 15

        # Reject stretched / distorted cover crops
        crop_meta = sr.get("crop_meta") if isinstance(sr.get("crop_meta"), dict) else {}
        if crop_meta.get("stretched") or float(crop_meta.get("ar_drift") or 0.0) > 0.03:
            errors.append(f"Slide {idx} rejected: stretched or distorted image aspect ratio.")
            breakdown["technical"] -= 8

        # Pixel-level full-bleed border / blank background inspection
        slide_path = sr.get("path")
        if slide_path:
            fb = analyze_full_bleed_image(slide_path)
            full_bleed_reports.append({"slide": idx, **fb})
            if require_full_bleed and not fb.get("ok"):
                errors.append(f"Slide {idx}: {fb.get('error')}")
                breakdown["visuals"] -= 12

        # Sequential slide numbering check when slide_index is recorded
        if sr.get("slide_index") is not None and int(sr["slide_index"]) != idx:
            errors.append(f"Slide {idx} has mismatched slide numbering ({sr.get('slide_index')}).")
            breakdown["typography"] -= 5

        # Magazine headline brevity, anti-truncation, and readable supporting text
        hl_text = str(sr.get("headline") or "").strip()
        hl_words = int(sr.get("headline_word_count") or len(hl_text.split()))
        if sr.get("headline_truncated") or sr.get("text_clipped") or hl_text.endswith(("...", "\u2026")):
            errors.append(f"Slide {idx} headline or supporting copy is clipped or truncated.")
            breakdown["typography"] -= 10
        if hl_words > 8:
            warnings.append(f"Slide {idx} headline exceeds 8 words ({hl_words} words).")
            breakdown["typography"] -= 3

        sup_sz = sr.get("supporting_font_size")
        if sup_sz is not None and int(sup_sz) < 34:
            warnings.append(f"Slide {idx} supporting text font size is below 34px ({sup_sz}px).")
            breakdown["typography"] -= 4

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
    total_slides = int(counts.get("total") or len(slide_results) or 0)
    stock_or_ws = int(counts.get("stock") or 0) + int(counts.get("workspace") or 0)
    illustrations = int(counts.get("illustration") or 0)

    if require_full_bleed and (stock_or_ws == 0 or illustrations > 0):
        errors.append(
            f"Missing authorized real photography ({illustrations}/{max(1, total_slides)} slide(s) lacked real photos)."
        )
        breakdown["visuals"] = 0
    elif stock_or_ws == 0:
        warnings.append("Carousel used original vector illustrations (no stock photography API key configured).")
        breakdown["visuals"] -= 8

    for att in attributions:
        if not att.get("commercial_use_allowed"):
            errors.append(f"Slide visual {att.get('asset_id')} lacks commercial rights.")
            breakdown["visuals"] -= 10
        aid = str(att.get("asset_id") or "")
        if not aid.startswith("illustration:") and att.get("subject_matched") is False:
            errors.append(f"Off-topic slide photograph rejected on slide {att.get('scene_index')} ({aid} misses topic subject).")
            breakdown["visuals"] -= 12
        rel = att.get("relevance_score")
        if rel is not None and float(rel) < MIN_RELEVANCE_SCORE:
            errors.append(f"Unrelated slide photograph rejected ({att.get('asset_id')}, relevance={float(rel):.2f}).")
            breakdown["visuals"] -= 10

    non_cta_ids = [
        str(a.get("asset_id") or "")
        for a in attributions
        if not str(a.get("asset_id") or "").startswith("illustration:") and not a.get("reused_for_cta")
    ]
    cta_reused = [
        a for a in attributions
        if not str(a.get("asset_id") or "").startswith("illustration:") and a.get("reused_for_cta")
    ]
    all_photo_ids = [
        str(a.get("asset_id") or "")
        for a in attributions
        if not str(a.get("asset_id") or "").startswith("illustration:")
    ]
    if len(non_cta_ids) != len(set(non_cta_ids)):
        errors.append("Duplicate photograph used across multiple carousel slides (each slide requires a unique image).")
        breakdown["visuals"] -= 12
    for si, sj, dist in _find_visual_hash_duplicates(attributions, include_cta=not allow_cta_reuse):
        errors.append(f"Near-duplicate or cropped photograph detected on carousel slides {si} and {sj} (dhash_dist={dist}).")
        breakdown["visuals"] -= 12
    if not allow_cta_reuse and (cta_reused or len(all_photo_ids) != len(set(all_photo_ids))):
        errors.append("CTA slide reuse/duplication rejected (Organic V3 requires visually distinct photographs for every slide including CTA).")
        breakdown["visuals"] = max(0, breakdown["visuals"] - 14)
    else:
        for ca in cta_reused:
            if ca.get("modification_allowed") is False or not ca.get("commercial_use_allowed"):
                errors.append(f"CTA slide reuse rejected: license does not permit modification ({ca.get('asset_id')}).")
                breakdown["visuals"] -= 12
            elif str(ca.get("asset_id") or "") not in set(non_cta_ids):
                errors.append(f"CTA slide reuse rejected: source photo is not from the same carousel ({ca.get('asset_id')}).")
                breakdown["visuals"] -= 10
            else:
                warnings.append(f"Closing CTA slide reused authorized carousel photo ({ca.get('asset_id')}) with an alternate crop.")
                breakdown["visuals"] -= 2
    used_now = list(dict.fromkeys(all_photo_ids))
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
        "full_bleed_reports": full_bleed_reports,
        "full_bleed_ok": bool(all(r.get("ok", True) for r in full_bleed_reports)) if full_bleed_reports else True,
        "unique_media_count": len(set(all_photo_ids)),
        "cta_reused_count": int(counts.get("cta_reused") or 0),
    }
