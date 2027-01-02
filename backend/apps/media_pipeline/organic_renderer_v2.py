"""Organic Content V2 Renderer — 100% Full-Bleed Editorial Carousels & Cinematic Reels.

Enforces mandatory full-screen, edge-to-edge Instagram design rules at zero cost:
- Zero borders, zero letterboxing, zero decorative frames
- Zero dashboard cards, zero boxed layouts, zero plain solid-color backgrounds
- Zero presentation-style slides
- Aspect-ratio-preserving focal-point cover cropping (never stretches or distorts)
- Photography or video covers 100% of the canvas on every single slide/scene
- Subtle dark directional gradient scrims behind text for crisp readability
- Small transparent ISMAA watermark (alpha composited)
- Carousels (1080x1350 JPEG):
  - Unique relevant authorized photograph per slide
  - Magazine-style typography with short 5-8 word headlines & minimal supporting text
  - Smart placement based on detected focal point so text avoids covering the subject
- Reels (1080x1920 H.264/AAC 30fps MP4, 15-30s):
  - Real-world vertical footage (or focal-cropped photo with smooth Ken Burns motion)
  - Smooth xfade cinematic transitions
  - Large clean animated text directly over footage (no opaque subtitle boxes)
  - Strict Instagram safe zones (top=185, bottom=380, left=72, right=132)
  - Natural Tamil/English voiceover + auto-ducked authorized background music
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageStat

from apps.automation.organic_planner import (
    DESIGN_STYLES,
    fit_magazine_supporting_text,
    rewrite_magazine_headline,
)
from .image_renderer import (
    _draw_centered_mixed_text,
    _draw_mixed_text,
    _hex_to_rgb,
    _load_font_pair,
    _measure_mixed_width,
    check_raqm_support,
    get_resolved_fonts_dir,
)
from .organic_audio import (
    generate_music_only_track,
    mix_narration_with_background_music,
    synthesize_organic_narration,
)
from .quality_validator import (
    validate_rendered_carousel_quality,
    validate_rendered_reel_quality,
)
from .stock_media import resolve_scene_visuals, summarize_provider_diagnostics
from .subtitles import _fmt_ass_time, _format_ass_mixed_line, _wrap_caption_lines

logger = logging.getLogger(__name__)

RENDERER_VERSION_V2 = "organic-v2-fullbleed"

# Instagram Reels UI safe zones on 1080x1920 canvas
REEL_SAFE_TOP = 185
REEL_SAFE_BOTTOM = 380
REEL_SAFE_LEFT = 72
REEL_SAFE_RIGHT = 132

MAX_HEADLINE_WORDS = 8
MAX_SUPPORTING_WORDS = 16

_STYLE_BY_ID: dict[str, dict[str, str]] = {s["id"]: s for s in DESIGN_STYLES}

# Map legacy layout identifiers onto strictly full-bleed magazine layouts (zero cards/boxes)
_LAYOUT_NORMALIZATION: dict[str, str] = {
    "cover_hero_photo": "magazine_cover_bleed",
    "magazine_cover_bleed": "magazine_cover_bleed",
    "full_photo_tip": "magazine_bottom_editorial",
    "split_editorial": "magazine_bottom_editorial",
    "magazine_bottom_editorial": "magazine_bottom_editorial",
    "comparison_card": "magazine_upper_editorial",
    "magazine_upper_editorial": "magazine_upper_editorial",
    "diagram_visual": "magazine_side_accent",
    "checklist_card": "magazine_side_accent",
    "magazine_side_accent": "magazine_side_accent",
    "summary_cta": "magazine_cta_bleed",
    "magazine_cta_bleed": "magazine_cta_bleed",
}


def _resolve_style(style_id: str | None) -> dict[str, str]:
    if style_id and style_id in _STYLE_BY_ID:
        return _STYLE_BY_ID[style_id]
    return DESIGN_STYLES[0]


def clamp_headline_words(text: str, *, max_words: int = MAX_HEADLINE_WORDS) -> str:
    """Condense magazine headlines intelligently (5-8 words) without cutting words mid-phrase."""
    return rewrite_magazine_headline(text, max_words=max_words)


def clamp_supporting_words(text: str, *, max_words: int = MAX_SUPPORTING_WORDS) -> str:
    """Condense supporting copy cleanly at complete sentence/clause boundaries."""
    return fit_magazine_supporting_text(text, max_words=max_words)


def detect_focal_point(img: Image.Image) -> tuple[float, float]:
    """Estimate the main visual subject centroid (fx, fy in 0..1) using pure-Pillow edge energy."""
    thumb = img.convert("L")
    tw, th = thumb.size
    scale = 96.0 / max(1, max(tw, th))
    nw = max(16, int(round(tw * scale)))
    nh = max(16, int(round(th * scale)))
    small = thumb.resize((nw, nh), Image.Resampling.BILINEAR)

    # Approximate horizontal + vertical gradient magnitude using shifted image diffs
    shifted_x = small.transform((nw, nh), Image.Transform.AFFINE, (1, 0, -1, 0, 1, 0))
    shifted_y = small.transform((nw, nh), Image.Transform.AFFINE, (1, 0, 0, 0, 1, -1))
    gx = ImageChops.difference(small, shifted_x)
    gy = ImageChops.difference(small, shifted_y)
    energy = ImageChops.add(gx, gy)
    px = energy.load()

    # Ignore outer 4% edge margin so border contrast doesn't pull focal point
    margin_x = max(1, int(nw * 0.04))
    margin_y = max(1, int(nh * 0.04))
    total_w = 0.0
    sum_x = 0.0
    sum_y = 0.0
    for y in range(margin_y, nh - margin_y):
        for x in range(margin_x, nw - margin_x):
            val = float(px[x, y])
            if val < 14.0:
                continue
            weight = val * val
            total_w += weight
            sum_x += x * weight
            sum_y += y * weight

    if total_w <= 0.0:
        return (0.5, 0.45)
    fx = max(0.15, min(0.85, (sum_x / total_w) / nw))
    fy = max(0.15, min(0.85, (sum_y / total_w) / nh))
    return (round(fx, 3), round(fy, 3))


def _focal_cover_crop_resize(
    img: Image.Image,
    target_w: int,
    target_h: int,
    *,
    crop_variant: str = "default",
) -> tuple[Image.Image, dict[str, Any]]:
    """Aspect-ratio-preserving cover crop anchored to detected subject focal point (zero distortion)."""
    src = img.convert("RGB")
    sw, sh = src.size
    if sw <= 0 or sh <= 0:
        raise ValueError("Source image has invalid dimensions for full-bleed cover crop.")

    fx, fy = detect_focal_point(src)
    target_ratio = target_w / target_h
    src_ratio = sw / sh

    if src_ratio > target_ratio:
        crop_h = sh
        crop_w = max(1, int(round(sh * target_ratio)))
        cx = int(round(fx * sw))
        left = max(0, min(sw - crop_w, cx - crop_w // 2))
        top = 0
    else:
        crop_w = sw
        crop_h = max(1, int(round(sw / target_ratio)))
        cy = int(round(fy * sh))
        top = max(0, min(sh - crop_h, cy - crop_h // 2))
        left = 0

    if crop_variant == "cta_alternate":
        # Distinct tighter, subtly shifted editorial crop (aspect-ratio preserving) for closing CTA reuse.
        zoom_factor = 0.84
        alt_w = max(1, int(round(crop_w * zoom_factor)))
        alt_h = max(1, int(round(alt_w / target_ratio)))
        if alt_h > crop_h:
            alt_h = max(1, int(round(crop_h * zoom_factor)))
            alt_w = max(1, int(round(alt_h * target_ratio)))
        shift_x = int(round((crop_w - alt_w) * (0.78 if fx < 0.5 else 0.22)))
        shift_y = int(round((crop_h - alt_h) * (0.72 if fy < 0.5 else 0.28)))
        left = max(0, min(sw - alt_w, left + shift_x))
        top = max(0, min(sh - alt_h, top + shift_y))
        crop_w, crop_h = alt_w, alt_h

    cropped = src.crop((left, top, left + crop_w, top + crop_h))
    # Verify aspect ratio preserved before final uniform resize (never stretches)
    crop_ratio = crop_w / max(1, crop_h)
    ar_drift = abs(crop_ratio - target_ratio) / target_ratio
    if ar_drift > 0.03:
        raise ValueError(f"Aspect ratio distortion detected during crop (drift={ar_drift:.3f}).")

    # Map focal point into output canvas coordinates (0..1) so text placement avoids the subject
    out_fx = max(0.0, min(1.0, (fx * sw - left) / max(1, crop_w)))
    out_fy = max(0.0, min(1.0, (fy * sh - top) / max(1, crop_h)))

    resized = cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)
    return resized, {
        "source_width": sw,
        "source_height": sh,
        "focal_x": round(out_fx, 3),
        "focal_y": round(out_fy, 3),
        "ar_drift": round(ar_drift, 4),
        "stretched": False,
        "crop_variant": crop_variant,
    }


def _measure_zone_luminance(img: Image.Image, zone: str) -> float:
    """Measure average & highlight luminance (0..255) in the intended text placement zone."""
    w, h = img.size
    gray = img.convert("L")
    if zone == "top":
        box = (0, 0, w, int(h * 0.42))
    elif zone == "center":
        box = (int(w * 0.10), int(h * 0.28), int(w * 0.90), int(h * 0.72))
    elif zone in ("left", "left_top"):
        top_y = 0 if zone == "left_top" else int(h * 0.50)
        bot_y = int(h * 0.45) if zone == "left_top" else h
        box = (0, top_y, int(w * 0.72), bot_y)
    else:
        box = (0, int(h * 0.54), w, h)
    region = gray.crop(box)
    stat = ImageStat.Stat(region)
    mean_l = float(stat.mean[0]) if stat.mean else 110.0
    std_l = float(stat.stddev[0]) if stat.stddev else 30.0
    return round(min(255.0, mean_l + std_l * 0.35), 2)


def _apply_directional_scrim(
    base: Image.Image,
    *,
    zone: str = "bottom",
    top_alpha: int = 125,
    bottom_alpha: int = 215,
    color_rgb: tuple[int, int, int] = (6, 10, 18),
) -> Image.Image:
    """Apply adaptive subtle dark gradient scrim behind typography while keeping the photo's subject clear."""
    w, h = base.size
    zone_lum = _measure_zone_luminance(base, zone)
    # Boost scrim opacity automatically over bright highlights so white text stays crisp (>= 4.5:1 feel)
    lum_boost = int(max(0.0, min(42.0, (zone_lum - 110.0) * 0.38)))
    eff_top = min(244, top_alpha + lum_boost)
    eff_bottom = min(246, bottom_alpha + lum_boost)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    steps = 135
    band_h = h / steps

    for i in range(steps):
        t = i / max(1, steps - 1)
        if zone in ("top", "left_top"):
            if t < 0.52:
                a = int(eff_top * ((1.0 - t / 0.52) ** 1.05))
            elif t > 0.80:
                a = int(95 * ((t - 0.80) / 0.20))
            else:
                a = 0
        elif zone == "center":
            dist = abs(t - 0.54)
            mid_a = int(min(244, 182 + lum_boost) * max(0.0, 1.0 - dist / 0.36) ** 1.25)
            edge_a = int(95 * max(0.0, (0.16 - min(t, 1.0 - t)) / 0.16))
            a = max(mid_a, edge_a)
        elif zone == "left":
            if t < 0.22:
                a = int(95 * (1.0 - t / 0.22))
            elif t > 0.52:
                a = int(eff_bottom * ((t - 0.52) / 0.48) ** 1.15)
            else:
                a = 0
        else:
            if t < 0.18:
                a = int(90 * (1.0 - t / 0.18))
            elif t > 0.46:
                a = int(eff_bottom * ((t - 0.46) / 0.54) ** 1.15)
            else:
                a = 0
        if a > 0:
            od.rectangle(
                [(0, int(i * band_h)), (w, int((i + 1) * band_h) + 1)],
                fill=(*color_rgb, max(0, min(255, a))),
            )

    if zone in ("left", "left_top"):
        h_steps = 80
        bw = w / h_steps
        for j in range(h_steps):
            tx = j / max(1, h_steps - 1)
            if tx < 0.68:
                ax = int(min(200, 155 + lum_boost // 2) * ((1.0 - tx / 0.68) ** 1.35))
                od.rectangle(
                    [(int(j * bw), 0), (int((j + 1) * bw) + 1, h)],
                    fill=(*color_rgb, max(0, min(255, ax))),
                )

    return Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")


def _wrap_text_tracked(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: float,
    latin_font,
    tamil_font,
    max_lines: int = 3,
    label: str = "text",
) -> tuple[list[str], list[str]]:
    """Wrap mixed EN/TA text preserving every word (flags overflow warning without silently dropping words)."""
    words = (text or "").strip().split()
    if not words:
        return [], []
    lines: list[str] = []
    warnings: list[str] = []
    cur = words[0]
    for word in words[1:]:
        trial = f"{cur} {word}"
        if _measure_mixed_width(draw, trial, latin_font, tamil_font) <= max_width:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    lines.append(cur)
    if len(lines) > max_lines:
        warnings.append(f"Possible text clipping on {label} (exceeded {max_lines} lines: rendered {len(lines)}).")
    return lines, warnings


def _fit_text_block(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    max_width: float,
    start_size: int,
    min_size: int,
    bold: bool,
    max_lines: int,
    label: str,
) -> tuple[list[str], Any, Any, int, list[str]]:
    """Adapt font size downward so 100% of words render cleanly within max_lines (never chops words)."""
    clean = (text or "").strip()
    if not clean:
        lat_f, ta_f = _load_font_pair(None, start_size, bold=bold)
        return [], lat_f, ta_f, start_size, []

    chosen: tuple[list[str], Any, Any, int, list[str]] | None = None
    sz = start_size
    while sz >= min_size:
        lat_f, ta_f = _load_font_pair(None, sz, bold=bold)
        lines, warns = _wrap_text_tracked(draw, clean, max_width, lat_f, ta_f, max_lines=max_lines, label=label)
        chosen = (lines, lat_f, ta_f, sz, warns)
        if not warns:
            return chosen
        sz -= 4

    assert chosen is not None
    return chosen


def _draw_shadowed_mixed_text(
    base_img: Image.Image,
    xy: tuple[float, float],
    text: str,
    *,
    fill: str,
    latin_font,
    tamil_font,
    alpha: int = 255,
    centered: bool = False,
    shadow_alpha: int = 120,
) -> None:
    """Draw crisp RGBA-composited typography with soft drop shadow directly over photography."""
    layer = Image.new("RGBA", base_img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    x, y = xy
    fg = (*_hex_to_rgb(fill), max(0, min(255, alpha)))
    sh = (0, 0, 0, max(0, min(255, shadow_alpha)))

    if centered:
        _draw_centered_mixed_text(ld, x + 2, y + 3, text, fill=sh, latin_font=latin_font, tamil_font=tamil_font)
        _draw_centered_mixed_text(ld, x, y, text, fill=fg, latin_font=latin_font, tamil_font=tamil_font)
    else:
        _draw_mixed_text(ld, (x + 2, y + 3), text, fill=sh, latin_font=latin_font, tamil_font=tamil_font)
        _draw_mixed_text(ld, (x, y), text, fill=fg, latin_font=latin_font, tamil_font=tamil_font)
    composited = Image.alpha_composite(base_img.convert("RGBA"), layer).convert("RGB")
    base_img.paste(composited)


def _draw_transparent_watermark_and_chrome(
    img: Image.Image,
    *,
    brand_name: str,
    instagram_handle: str,
    accent_hex: str,
    slide_index: int,
    total_slides: int,
) -> None:
    """Render small transparent ISMAA watermark + minimal hairline slide indicator (no boxes/frames)."""
    w, h = img.size
    wm_lat, wm_ta = _load_font_pair(None, 23, bold=True)
    meta_lat, meta_ta = _load_font_pair(None, 21, bold=False)
    clean_handle = (instagram_handle or "ismaa_products24l7").lstrip("@")

    # Small transparent ISMAA watermark top-left (~42% opacity)
    _draw_shadowed_mixed_text(
        img,
        (56, 46),
        (brand_name or "ISMAA").upper(),
        fill="#FFFFFF",
        latin_font=wm_lat,
        tamil_font=wm_ta,
        alpha=110,
        shadow_alpha=75,
    )

    # Minimal slide number top-right (~55% opacity)
    tmp_d = ImageDraw.Draw(img)
    counter = f"{slide_index:02d} / {total_slides:02d}"
    cw = _measure_mixed_width(tmp_d, counter, meta_lat, meta_ta)
    _draw_shadowed_mixed_text(
        img,
        (w - 56 - cw, 48),
        counter,
        fill="#FFFFFF",
        latin_font=meta_lat,
        tamil_font=meta_ta,
        alpha=145,
        shadow_alpha=85,
    )

    # Minimal subtle bottom handle & swipe cue
    foot_y = h - 68
    _draw_shadowed_mixed_text(
        img,
        (56, foot_y),
        f"@{clean_handle}",
        fill="#FFFFFF",
        latin_font=meta_lat,
        tamil_font=meta_ta,
        alpha=135,
        shadow_alpha=85,
    )
    cue = "SWIPE" if slide_index < total_slides else "SAVE"
    sw = _measure_mixed_width(tmp_d, cue, wm_lat, wm_ta)
    _draw_shadowed_mixed_text(
        img,
        (w - 56 - sw, foot_y - 1),
        cue,
        fill=accent_hex,
        latin_font=wm_lat,
        tamil_font=wm_ta,
        alpha=185,
        shadow_alpha=90,
    )


def _create_reel_gradient_scrim_png(output_path: Path, size: tuple[int, int] = (1080, 1920)) -> Path:
    """Create a transparent RGBA vertical scrim PNG so Reels text stays legible over any footage."""
    w, h = size
    scrim = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(scrim)
    steps = 160
    band_h = h / steps
    for i in range(steps):
        t = i / max(1, steps - 1)
        if t < 0.20:
            # Subtle top fade behind transparent ISMAA watermark
            a = int(105 * ((1.0 - t / 0.20) ** 1.3))
        elif t > 0.56:
            # Subtle cinematic bottom gradient behind animated captions (safe zone)
            a = int(195 * ((t - 0.56) / 0.44) ** 1.25)
        else:
            a = 0
        if a > 0:
            draw.rectangle([(0, int(i * band_h)), (w, int((i + 1) * band_h) + 1)], fill=(4, 8, 16, a))
    scrim.save(str(output_path), format="PNG")
    return output_path


def render_editorial_slide_v2(
    *,
    slide: dict[str, Any],
    output_path: str | Path,
    category: str,
    style_id: str | None = None,
    photo_path: str | Path | None = None,
    brand_name: str = "ISMAA",
    instagram_handle: str = "ismaa_products24l7",
    slide_index: int = 1,
    total_slides: int = 1,
    size: tuple[int, int] = (1080, 1350),
    require_real_photo: bool = True,
    crop_variant: str = "default",
    reused_for_cta: bool = False,
) -> dict[str, Any]:
    """Render one 100% full-bleed magazine carousel slide (no cards, no borders, no solid fills)."""
    w, h = size
    style = _resolve_style(style_id or slide.get("design_style"))
    raw_layout = str(slide.get("layout") or ("magazine_cover_bleed" if slide_index == 1 else "magazine_bottom_editorial"))
    layout = _LAYOUT_NORMALIZATION.get(raw_layout, "magazine_bottom_editorial")

    raw_heading = str(slide.get("heading") or "").strip()
    raw_body = str(slide.get("body") or "").strip()
    heading = clamp_headline_words(raw_heading, max_words=MAX_HEADLINE_WORDS)
    body = clamp_supporting_words(raw_body, max_words=MAX_SUPPORTING_WORDS)
    kicker = category.replace("_", " ").upper()[:24]

    photo_img: Image.Image | None = None
    has_photo = bool(photo_path and Path(photo_path).exists())
    if has_photo:
        try:
            with Image.open(str(photo_path)) as raw:
                photo_img = raw.convert("RGB")
                photo_img = ImageEnhance.Contrast(photo_img).enhance(1.06)
                photo_img = ImageEnhance.Color(photo_img).enhance(1.08)
        except Exception as exc:
            logger.warning("Failed to open slide %d photo: %s", slide_index, exc)
            photo_img = None
            has_photo = False

    if photo_img is None:
        if require_real_photo:
            raise RuntimeError(
                f"Slide {slide_index} rejected: full-bleed photography is required (no text-only or solid-color slides)."
            )
        # Only reachable when explicitly invoked with require_real_photo=False
        raise RuntimeError(f"Slide {slide_index} missing photograph.")

    img, crop_meta = _focal_cover_crop_resize(photo_img, w, h, crop_variant=crop_variant)
    focal_y = float(crop_meta["focal_y"])
    warnings: list[str] = []
    if len(raw_heading.split()) > MAX_HEADLINE_WORDS:
        warnings.append(f"Headline condensed from {len(raw_heading.split())} to {MAX_HEADLINE_WORDS} words.")

    # Dynamically shift typography away from the detected main subject when needed
    text_zone = "bottom"
    if layout == "magazine_upper_editorial":
        text_zone = "top" if focal_y >= 0.42 else "bottom"
    elif layout == "magazine_bottom_editorial":
        text_zone = "top" if focal_y > 0.64 else "bottom"
    elif layout == "magazine_cover_bleed":
        text_zone = "top" if focal_y > 0.66 else "bottom"
    elif layout == "magazine_cta_bleed":
        text_zone = "center"
    elif layout == "magazine_side_accent":
        text_zone = "left_top" if focal_y > 0.62 else "left"

    scrim_top = 195 if (reused_for_cta or layout == "magazine_cta_bleed") else 185
    scrim_bottom = 230 if (reused_for_cta or layout == "magazine_cta_bleed") else 218
    img = _apply_directional_scrim(img, zone=text_zone, top_alpha=scrim_top, bottom_alpha=scrim_bottom)
    draw = ImageDraw.Draw(img)

    margin_x = 64
    max_text_w = w - margin_x * 2
    accent = style["accent"]
    kicker_lat, kicker_ta = _load_font_pair(None, 24, bold=True)

    tip_num = max(1, slide_index - 1) if slide_index > 1 else 1
    headline_size = 76
    body_size = 40
    headline_overflow_warns: list[str] = []
    body_overflow_warns: list[str] = []

    if layout == "magazine_cover_bleed":
        h_lines, h_lat, h_ta, headline_size, headline_overflow_warns = _fit_text_block(
            draw, heading, max_width=max_text_w, start_size=78, min_size=56, bold=True, max_lines=3, label="cover_headline",
        )
        b_lines, body_lat, body_ta, body_size, body_overflow_warns = _fit_text_block(
            draw, body, max_width=max_text_w, start_size=40, min_size=34, bold=False, max_lines=3, label="cover_sub",
        )
        warnings.extend(headline_overflow_warns + body_overflow_warns)

        h_lead = int(round(headline_size * 1.15))
        b_lead = int(round(body_size * 1.28))
        block_h = 40 + len(h_lines) * h_lead + (16 + len(b_lines) * b_lead if b_lines else 0)
        start_y = 128 if text_zone == "top" else max(128, h - 116 - block_h)
        _draw_shadowed_mixed_text(img, (margin_x, start_y), kicker, fill=accent, latin_font=kicker_lat, tamil_font=kicker_ta, shadow_alpha=135)
        y = start_y + 40
        for ln in h_lines:
            _draw_shadowed_mixed_text(img, (margin_x, y), ln, fill="#FFFFFF", latin_font=h_lat, tamil_font=h_ta, shadow_alpha=150)
            y += h_lead
        if b_lines:
            y += 14
            for ln in b_lines:
                _draw_shadowed_mixed_text(img, (margin_x, y), ln, fill="#F8FAFC", latin_font=body_lat, tamil_font=body_ta, alpha=242, shadow_alpha=140)
                y += b_lead

    elif layout == "magazine_cta_bleed":
        h_lines, h_lat, h_ta, headline_size, headline_overflow_warns = _fit_text_block(
            draw, heading, max_width=max_text_w - 40, start_size=72, min_size=52, bold=True, max_lines=3, label="cta_headline",
        )
        b_lines, body_lat, body_ta, body_size, body_overflow_warns = _fit_text_block(
            draw, body, max_width=max_text_w - 48, start_size=40, min_size=34, bold=False, max_lines=3, label="cta_body",
        )
        warnings.extend(headline_overflow_warns + body_overflow_warns)
        h_lead = int(round(headline_size * 1.15))
        b_lead = int(round(body_size * 1.28))
        total_h = 44 + len(h_lines) * h_lead + 28 + len(b_lines) * b_lead
        y = max(160, (h - total_h) // 2 + 20)
        _draw_shadowed_mixed_text(img, (w / 2, y), "SAVE & FOLLOW", fill=accent, latin_font=kicker_lat, tamil_font=kicker_ta, centered=True, shadow_alpha=135)
        y += 44
        for ln in h_lines:
            _draw_shadowed_mixed_text(img, (w / 2, y), ln, fill="#FFFFFF", latin_font=h_lat, tamil_font=h_ta, centered=True, shadow_alpha=150)
            y += h_lead
        hair = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(hair).line([(w // 2 - 48, y + 8), (w // 2 + 48, y + 8)], fill=(*_hex_to_rgb(accent), 225), width=4)
        img.paste(Image.alpha_composite(img.convert("RGBA"), hair).convert("RGB"))
        y += 28
        for ln in b_lines:
            _draw_shadowed_mixed_text(img, (w / 2, y), ln, fill="#F8FAFC", latin_font=body_lat, tamil_font=body_ta, alpha=244, centered=True, shadow_alpha=140)
            y += b_lead

    elif layout == "magazine_side_accent":
        h_lines, h_lat, h_ta, headline_size, headline_overflow_warns = _fit_text_block(
            draw, heading, max_width=max_text_w - 40, start_size=64, min_size=48, bold=True, max_lines=3, label="accent_headline",
        )
        b_lines, body_lat, body_ta, body_size, body_overflow_warns = _fit_text_block(
            draw, body, max_width=max_text_w - 40, start_size=40, min_size=34, bold=False, max_lines=3, label="accent_body",
        )
        warnings.extend(headline_overflow_warns + body_overflow_warns)
        h_lead = int(round(headline_size * 1.18))
        b_lead = int(round(body_size * 1.28))
        block_h = 38 + len(h_lines) * h_lead + (14 + len(b_lines) * b_lead if b_lines else 0)
        start_y = 128 if text_zone == "left_top" else max(128, h - 118 - block_h)
        bar = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(bar).rectangle([(margin_x, start_y + 4), (margin_x + 6, start_y + block_h - 6)], fill=(*_hex_to_rgb(accent), 235))
        img.paste(Image.alpha_composite(img.convert("RGBA"), bar).convert("RGB"))

        tx = margin_x + 28
        eyebrow = f"{tip_num:02d}  {kicker[:18]}"
        _draw_shadowed_mixed_text(img, (tx, start_y), eyebrow, fill=accent, latin_font=kicker_lat, tamil_font=kicker_ta, shadow_alpha=135)
        y = start_y + 38
        for ln in h_lines:
            _draw_shadowed_mixed_text(img, (tx, y), ln, fill="#FFFFFF", latin_font=h_lat, tamil_font=h_ta, shadow_alpha=150)
            y += h_lead
        if b_lines:
            y += 12
            for ln in b_lines:
                _draw_shadowed_mixed_text(img, (tx, y), ln, fill="#F8FAFC", latin_font=body_lat, tamil_font=body_ta, alpha=242, shadow_alpha=135)
                y += b_lead

    elif layout == "magazine_upper_editorial":
        h_lines, h_lat, h_ta, headline_size, headline_overflow_warns = _fit_text_block(
            draw, heading, max_width=max_text_w, start_size=66, min_size=50, bold=True, max_lines=3, label="upper_headline",
        )
        b_lines, body_lat, body_ta, body_size, body_overflow_warns = _fit_text_block(
            draw, body, max_width=max_text_w, start_size=40, min_size=34, bold=False, max_lines=3, label="upper_body",
        )
        warnings.extend(headline_overflow_warns + body_overflow_warns)
        h_lead = int(round(headline_size * 1.18))
        b_lead = int(round(body_size * 1.28))
        block_h = 38 + len(h_lines) * h_lead + (14 + len(b_lines) * b_lead if b_lines else 0)
        start_y = 126 if text_zone == "top" else max(126, h - 118 - block_h)
        _draw_shadowed_mixed_text(img, (margin_x, start_y), f"INSIGHT {tip_num:02d}", fill=accent, latin_font=kicker_lat, tamil_font=kicker_ta, shadow_alpha=135)
        y = start_y + 40
        for ln in h_lines:
            _draw_shadowed_mixed_text(img, (margin_x, y), ln, fill="#FFFFFF", latin_font=h_lat, tamil_font=h_ta, shadow_alpha=150)
            y += h_lead
        if b_lines:
            y += 12
            for ln in b_lines:
                _draw_shadowed_mixed_text(img, (margin_x, y), ln, fill="#F8FAFC", latin_font=body_lat, tamil_font=body_ta, alpha=242, shadow_alpha=135)
                y += b_lead

    else:
        # magazine_bottom_editorial
        h_lines, h_lat, h_ta, headline_size, headline_overflow_warns = _fit_text_block(
            draw, heading, max_width=max_text_w, start_size=68, min_size=50, bold=True, max_lines=3, label="edit_headline",
        )
        b_lines, body_lat, body_ta, body_size, body_overflow_warns = _fit_text_block(
            draw, body, max_width=max_text_w, start_size=40, min_size=34, bold=False, max_lines=3, label="edit_body",
        )
        warnings.extend(headline_overflow_warns + body_overflow_warns)
        h_lead = int(round(headline_size * 1.18))
        b_lead = int(round(body_size * 1.28))
        block_h = 40 + len(h_lines) * h_lead + (14 + len(b_lines) * b_lead if b_lines else 0)
        start_y = 126 if text_zone == "top" else max(126, h - 118 - block_h)
        _draw_shadowed_mixed_text(img, (margin_x, start_y), f"TIP {tip_num:02d}", fill=accent, latin_font=kicker_lat, tamil_font=kicker_ta, shadow_alpha=135)
        y = start_y + 40
        for ln in h_lines:
            _draw_shadowed_mixed_text(img, (margin_x, y), ln, fill="#FFFFFF", latin_font=h_lat, tamil_font=h_ta, shadow_alpha=150)
            y += h_lead
        if b_lines:
            y += 12
            for ln in b_lines:
                _draw_shadowed_mixed_text(img, (margin_x, y), ln, fill="#F8FAFC", latin_font=body_lat, tamil_font=body_ta, alpha=242, shadow_alpha=135)
                y += b_lead

    _draw_transparent_watermark_and_chrome(
        img,
        brand_name=brand_name,
        instagram_handle=instagram_handle,
        accent_hex=accent,
        slide_index=slide_index,
        total_slides=total_slides,
    )

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(str(out), format="JPEG", quality=93, optimize=True)
    text_clipped = bool(headline_overflow_warns or body_overflow_warns)
    return {
        "path": str(out),
        "format": "jpeg",
        "width": w,
        "height": h,
        "slide_index": slide_index,
        "total_slides": total_slides,
        "layout": layout,
        "style_id": style["id"],
        "has_photo": True,
        "headline": heading,
        "supporting_text": body,
        "headline_word_count": len(heading.split()),
        "headline_font_size": headline_size,
        "supporting_font_size": body_size,
        "headline_truncated": bool(headline_overflow_warns),
        "text_clipped": text_clipped,
        "text_zone": text_zone,
        "crop_meta": crop_meta,
        "reused_for_cta": reused_for_cta,
        "clipping_warnings": warnings,
        "bytes": out.stat().st_size,
    }


def render_organic_carousel_v2(
    *,
    slides: list[dict[str, Any]],
    output_dir: str | Path,
    category: str = "smartphone_tips",
    topic_key: str = "general",
    topic_title: str = "",
    language: str = "en",
    style_id: str | None = None,
    brand_name: str = "ISMAA",
    instagram_handle: str = "ismaa_products24l7",
    workspace_authorized_assets: list[dict[str, Any]] | None = None,
    recent_asset_ids: set[str] | None = None,
    saved_scene_selections: dict[int, dict[str, Any]] | list[dict[str, Any]] | None = None,
    workspace_id: str | None = None,
    post_id: str | None = None,
    require_real_visuals: bool = True,
) -> dict[str, Any]:
    """Source unique real photographs and render a 100% full-bleed 1080x1350 editorial Carousel V2."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="org_car_media_") as mdir:
        visuals = resolve_scene_visuals(
            scenes=slides,
            category=category,
            topic_key=topic_key,
            topic_title=topic_title or (str(slides[0].get("heading") or "") if slides else ""),
            prefer_video=False,
            dest_dir=Path(mdir),
            workspace_authorized_assets=workspace_authorized_assets,
            used_asset_ids=recent_asset_ids,
            saved_scene_selections=saved_scene_selections,
            workspace_id=workspace_id,
            post_id=post_id,
            download=True,
        )
        missing_slides = [
            vis.get("scene_index", idx)
            for idx, vis in enumerate(visuals["scenes"], start=1)
            if vis.get("kind") != "image" or not vis.get("local_path")
        ]
        if require_real_visuals and missing_slides:
            prov_summary = summarize_provider_diagnostics(visuals.get("provider_diagnostics"))
            err = RuntimeError(
                f"Carousel rejected by full-bleed gate: missing authorized real photography for slide(s) {missing_slides}. "
                f"Providers=[{prov_summary}]. Checked authorized Cloudinary media, Wikimedia Commons, Openverse, and optional Pexels/Pixabay."
            )
            err.partial_visuals = {  # type: ignore[attr-defined]
                "counts": visuals["counts"],
                "attributions": visuals["attributions"],
                "scene_selections": visuals.get("scene_selections") or [],
                "used_asset_ids": visuals["used_asset_ids"],
                "provider_status": visuals["provider_status"],
                "provider_diagnostics": visuals.get("provider_diagnostics") or {},
                "rate_limited": bool(visuals.get("rate_limited")),
                "rate_limited_providers": visuals.get("rate_limited_providers") or [],
                "next_eligible_at": visuals.get("next_eligible_at"),
                "errors": visuals["errors"],
            }
            raise err

        total = max(1, len(slides))
        results: list[dict[str, Any]] = []
        for idx, (slide, vis) in enumerate(zip(slides, visuals["scenes"]), start=1):
            photo_path = vis.get("local_path") if vis.get("kind") == "image" else None
            res = render_editorial_slide_v2(
                slide=slide,
                output_path=out_dir / f"slide_{idx:02d}.jpg",
                category=category,
                style_id=style_id or slide.get("design_style"),
                photo_path=photo_path,
                brand_name=brand_name,
                instagram_handle=instagram_handle,
                slide_index=idx,
                total_slides=total,
                require_real_photo=require_real_visuals,
                crop_variant=str(vis.get("crop_variant") or "default"),
                reused_for_cta=bool(vis.get("reused_for_cta")),
            )
            results.append(res)

    combined_text = " ".join(f"{s.get('heading', '')} {s.get('body', '')}" for s in slides if isinstance(s, dict))
    raqm_ok = check_raqm_support()
    quality = validate_rendered_carousel_quality(
        results,
        language=language,
        visual_meta=visuals,
        recent_asset_ids=recent_asset_ids,
        raqm_enabled=raqm_ok,
        combined_text=combined_text,
        require_full_bleed=require_real_visuals,
    )
    return {
        "slides": results,
        "visuals": {
            "subject": visuals.get("subject", ""),
            "counts": visuals["counts"],
            "attributions": visuals["attributions"],
            "scene_selections": visuals.get("scene_selections") or [],
            "used_asset_ids": visuals["used_asset_ids"],
            "provider_status": visuals["provider_status"],
            "provider_diagnostics": visuals.get("provider_diagnostics") or {},
            "errors": visuals["errors"],
        },
        "quality": quality,
        "renderer_version": RENDERER_VERSION_V2,
        "raqm_enabled": raqm_ok,
    }


def _build_safe_zone_ass(
    cues: list[tuple[float, float, str]],
    *,
    language: str,
    brand_name: str,
) -> str:
    """Generate 1080x1920 animated ASS text directly over footage (no opaque boxes, transparent watermark)."""
    primary_style = "Tamil" if language == "ta" else "Latin"
    max_chars = 24 if language == "ta" else 28
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        # BorderStyle=1 = clean outline + soft shadow directly over darkened gradient scrim (no box/card!)
        f"Style: Tamil,Noto Sans Tamil,54,&H00FFFFFF,&H0038BDF8,&H96000000,&H64000000,"
        f"1,0,0,0,100,100,0,0,1,3,2,2,{REEL_SAFE_LEFT},{REEL_SAFE_RIGHT},{REEL_SAFE_BOTTOM},1\n"
        f"Style: Latin,Noto Sans,62,&H00FFFFFF,&H0038BDF8,&H96000000,&H64000000,"
        f"1,0,0,0,100,100,0,0,1,3,2,2,{REEL_SAFE_LEFT},{REEL_SAFE_RIGHT},{REEL_SAFE_BOTTOM},1\n"
        # Transparent ISMAA watermark (~42% opacity) top-left inside safe margin
        f"Style: Watermark,Noto Sans,24,&H96FFFFFF,&H00FFFFFF,&H60000000,&H00000000,"
        f"1,0,0,0,100,100,2,0,1,1,1,7,{REEL_SAFE_LEFT},{REEL_SAFE_RIGHT},{REEL_SAFE_TOP},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events: list[str] = []
    if cues:
        end_total = cues[-1][1]
        events.append(
            f"Dialogue: 1,0:00:00.00,{_fmt_ass_time(end_total)},Watermark,,0,0,0,,{(brand_name or 'ISMAA').upper()}"
        )
    for start, end, text in cues:
        safe = (text or "").replace("{", "").replace("}", "").replace("\n", " ").strip()
        if not safe:
            continue
        lines = _wrap_caption_lines(safe, max_chars_per_line=max_chars)
        body = "\\N".join(_format_ass_mixed_line(ln, primary_style) for ln in lines)
        # Smooth animated fade + subtle pop directly over footage
        anim = r"{\fad(150,120)\t(0,180,\fscx104\fscy104)\t(180,320,\fscx100\fscy100)}"
        events.append(
            f"Dialogue: 0,{_fmt_ass_time(start)},{_fmt_ass_time(end)},{primary_style},,0,0,0,,{anim}{body}"
        )
    return header + "\n".join(events) + "\n"


def _build_scene_clip(
    *,
    ffmpeg_bin: str,
    visual: dict[str, Any],
    output_mp4: Path,
    duration: float,
    scene_index: int,
    tmp_dir: Path,
) -> None:
    """Encode a full-screen 1080x1920 30fps scene clip with aspect-ratio-preserving focal crop & zero borders."""
    dur = max(2.0, min(6.0, float(duration)))
    frames = max(60, int(round(dur * 30)))
    local_path = visual.get("local_path")
    if not local_path or not Path(local_path).exists():
        raise RuntimeError(
            f"Reel scene {scene_index} rejected by full-bleed gate: missing real authorized footage or photography."
        )

    if visual.get("kind") == "video":
        vf = (
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,setsar=1,fps=30,"
            "eq=contrast=1.06:saturation=1.08:brightness=-0.02,"
            "format=yuv420p"
        )
        cmd = [
            ffmpeg_bin, "-y",
            "-stream_loop", "-1",
            "-i", str(local_path),
            "-t", f"{dur:.3f}",
            "-an",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-r", "30", "-pix_fmt", "yuv420p",
            str(output_mp4),
        ]
    else:
        # Focal-point cover crop photo at oversized resolution for silky Ken Burns motion (zero borders/stretching)
        crop_variant = str(visual.get("crop_variant") or "default")
        reused_cta = bool(visual.get("reused_for_cta"))
        prepped = tmp_dir / f"prepped_scene_{scene_index:02d}.jpg"
        with Image.open(str(local_path)) as raw:
            cropped, _ = _focal_cover_crop_resize(raw, 1296, 2304, crop_variant=crop_variant)
            cropped = ImageEnhance.Contrast(cropped).enhance(1.08 if reused_cta else 1.05)
            cropped = ImageEnhance.Color(cropped).enhance(1.02 if reused_cta else 1.08)
            cropped.save(str(prepped), format="JPEG", quality=93)

        mode = 2 if reused_cta else (scene_index % 4)
        if mode == 1:
            zp = "z='min(zoom+0.0014,1.18)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        elif mode == 2:
            zp = "z='if(lte(zoom,1.0),1.17,max(1.0,zoom-0.0013))':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        elif mode == 3:
            zp = f"z='1.13':x='(iw-iw/zoom)*(on/{frames})':y='ih/2-(ih/zoom/2)'"
        else:
            zp = f"z='1.13':x='(iw-iw/zoom)*(1-on/{frames})':y='(ih-ih/zoom)*(on/{frames})'"
        tone = "eq=contrast=1.06:saturation=1.02:brightness=-0.06" if reused_cta else "eq=contrast=1.04:saturation=1.06"
        vf = (
            f"zoompan={zp}:d={frames}:s=1080x1920:fps=30,"
            f"setsar=1,{tone},"
            "format=yuv420p"
        )
        cmd = [
            ffmpeg_bin, "-y",
            "-loop", "1",
            "-i", str(prepped),
            "-t", f"{dur:.3f}",
            "-an",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-r", "30", "-pix_fmt", "yuv420p",
            str(output_mp4),
        ]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 or not output_mp4.exists():
        raise RuntimeError(f"Scene {scene_index} encode failed: {(proc.stderr or '')[-300:]}")


def _join_scene_clips(
    *,
    ffmpeg_bin: str,
    clip_paths: list[Path],
    durations: list[float],
    output_mp4: Path,
    transition_duration: float = 0.35,
) -> float:
    """Join clips with smooth cinematic FFmpeg `xfade` transitions (concat fallback)."""
    if len(clip_paths) == 1:
        shutil.copy2(clip_paths[0], output_mp4)
        return durations[0]

    trans = max(0.15, min(0.5, float(transition_duration)))
    inputs: list[str] = []
    for p in clip_paths:
        inputs.extend(["-i", str(p)])

    filter_parts: list[str] = []
    prev_label = "[0:v]"
    offset = max(0.5, durations[0] - trans)
    transitions = ("fade", "slideleft", "smoothleft", "zoomin")
    for idx in range(1, len(clip_paths)):
        out_label = f"[v{idx}]" if idx < len(clip_paths) - 1 else "[vout]"
        tname = transitions[(idx - 1) % len(transitions)]
        filter_parts.append(
            f"{prev_label}[{idx}:v]xfade=transition={tname}:duration={trans:.2f}:offset={offset:.3f}{out_label}"
        )
        prev_label = out_label
        offset = max(offset + 0.5, offset + durations[idx] - trans)

    cmd = [
        ffmpeg_bin, "-y",
        *inputs,
        "-filter_complex", ";".join(filter_parts),
        "-map", "[vout]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-pix_fmt", "yuv420p", "-r", "30",
        str(output_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode == 0 and output_mp4.exists():
        return round(sum(durations) - trans * (len(clip_paths) - 1), 2)

    list_file = output_mp4.parent / "concat_scenes.txt"
    list_file.write_text("\n".join(f"file '{p}'" for p in clip_paths), encoding="utf-8")
    fb_cmd = [
        ffmpeg_bin, "-y",
        "-f", "concat", "-safe", "0",
        "-i", str(list_file),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-pix_fmt", "yuv420p", "-r", "30",
        str(output_mp4),
    ]
    fb_proc = subprocess.run(fb_cmd, capture_output=True, text=True, timeout=180)
    if fb_proc.returncode != 0 or not output_mp4.exists():
        raise RuntimeError(f"Scene join failed: {(fb_proc.stderr or '')[-300:]}")
    return round(sum(durations), 2)


def _compose_narration_script(slides: list[dict[str, Any]], fallback_hook: str, fallback_cta: str) -> tuple[str, list[str]]:
    parts: list[str] = []
    for s in slides:
        vo = str(s.get("voiceover_text") or "").strip()
        if not vo:
            h = str(s.get("heading") or "").strip()
            b = str(s.get("body") or "").strip()
            vo = f"{h}. {b}".strip(" .")
        if vo:
            parts.append(vo)
    if not parts:
        parts = [fallback_hook, fallback_cta]
    return " ".join(p for p in parts if p).strip(), parts


def render_organic_reel_v2(
    *,
    slides: list[dict[str, Any]],
    output_path: str | Path,
    category: str = "smartphone_tips",
    topic_key: str = "general",
    topic_title: str = "",
    language: str = "en",
    style_id: str | None = None,
    brand_name: str = "ISMAA",
    instagram_handle: str = "ismaa_products24l7",
    hook_text: str = "",
    cta_text: str = "",
    workspace_authorized_assets: list[dict[str, Any]] | None = None,
    recent_asset_ids: set[str] | None = None,
    saved_scene_selections: dict[int, dict[str, Any]] | list[dict[str, Any]] | None = None,
    workspace_id: str | None = None,
    post_id: str | None = None,
    last_used_track_id: str | None = None,
    voice_name: str | None = None,
    voice_mode: str = "voiceover",
    voice_gender: str = "female",
    voice_speed: float = 1.0,
    reel_duration_target_seconds: float | None = None,
    tts_provider: str | None = None,
    custom_music_path: str | Path | None = None,
    require_real_visuals: bool = True,
) -> dict[str, Any]:
    """Render a full-screen 1080x1920 H.264/AAC 30fps Reel with gradient scrims, animated text & voiceover or music."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not installed; Organic Reel V2 rendering requires FFmpeg.")

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    style = _resolve_style(style_id or (slides[0].get("design_style") if slides else None))
    clean_slides = [s for s in slides if isinstance(s, dict)][:7]
    if not clean_slides:
        raise ValueError("Organic Reel V2 requires at least 1 scene.")

    full_script, per_scene_lines = _compose_narration_script(clean_slides, hook_text, cta_text)
    raqm_ok = check_raqm_support()
    resolved_voice_mode = "music_only" if str(voice_mode or "").strip().lower() == "music_only" else "voiceover"

    with tempfile.TemporaryDirectory(prefix="organic_reel_v2_") as tmp_dir:
        tmp = Path(tmp_dir)

        # 1. Source relevant vertical video clips / photos for every scene
        visuals = resolve_scene_visuals(
            scenes=clean_slides,
            category=category,
            topic_key=topic_key,
            topic_title=topic_title or hook_text or (str(clean_slides[0].get("heading") or "") if clean_slides else ""),
            prefer_video=True,
            dest_dir=tmp / "stock",
            workspace_authorized_assets=workspace_authorized_assets,
            used_asset_ids=recent_asset_ids,
            saved_scene_selections=saved_scene_selections,
            workspace_id=workspace_id,
            post_id=post_id,
            download=True,
        )
        missing_scenes = [
            vis.get("scene_index", idx)
            for idx, vis in enumerate(visuals["scenes"], start=1)
            if vis.get("kind") not in ("video", "image") or not vis.get("local_path")
        ]
        if require_real_visuals and missing_scenes:
            prov_summary = summarize_provider_diagnostics(visuals.get("provider_diagnostics"))
            err = RuntimeError(
                f"Reel rejected by full-bleed gate: missing authorized real footage/photography for scene(s) {missing_scenes}. "
                f"Providers=[{prov_summary}]. Checked authorized Cloudinary media, Wikimedia Commons, Openverse, and optional Pexels/Pixabay."
            )
            err.partial_visuals = {  # type: ignore[attr-defined]
                "counts": visuals["counts"],
                "attributions": visuals["attributions"],
                "scene_selections": visuals.get("scene_selections") or [],
                "used_asset_ids": visuals["used_asset_ids"],
                "provider_status": visuals["provider_status"],
                "provider_diagnostics": visuals.get("provider_diagnostics") or {},
                "rate_limited": bool(visuals.get("rate_limited")),
                "rate_limited_providers": visuals.get("rate_limited_providers") or [],
                "next_eligible_at": visuals.get("next_eligible_at"),
                "errors": visuals["errors"],
            }
            raise err

        # 2. Natural Tamil/English voiceover + auto-ducked BGM, OR instrumental music-only track
        if resolved_voice_mode == "music_only":
            target_dur = max(15.0, min(30.0, float(reel_duration_target_seconds or 22.0)))
            mix_info = generate_music_only_track(
                output_path=tmp / "mixed_audio.m4a",
                category=category,
                duration_seconds=target_dur,
                last_used_track_id=last_used_track_id,
                custom_music_path=custom_music_path,
            )
            total_duration = target_dur
            tts_info = {
                "provider": "music_only",
                "voice_name": "instrumental",
                "duration_seconds": total_duration,
                "mean_volume_db": mix_info.get("mean_volume_db"),
                "max_volume_db": mix_info.get("max_volume_db"),
            }
        else:
            tts_info = synthesize_organic_narration(
                script=full_script,
                language=language,
                output_path=tmp / "narration.mp3",
                voice_name=voice_name,
                voice_gender=voice_gender,
                voice_speed=voice_speed,
                provider=tts_provider,
            )
            narr_duration = float(tts_info["duration_seconds"])
            target_floor = float(reel_duration_target_seconds or 15.0)
            total_duration = max(15.0, min(30.0, max(narr_duration + 0.6, min(28.0, target_floor))))

            mix_info = mix_narration_with_background_music(
                narration_path=tts_info["output_path"],
                output_path=tmp / "mixed_audio.m4a",
                category=category,
                duration_seconds=total_duration,
                last_used_track_id=last_used_track_id,
                custom_music_path=custom_music_path,
            )

        # 3. Synced per-scene durations (brisk 2-5s cuts)
        weights = [max(4, len(ln)) for ln in per_scene_lines]
        w_sum = float(sum(weights) or 1)
        trans_dur = 0.35
        raw_total = total_duration + trans_dur * max(0, len(clean_slides) - 1)
        durations: list[float] = [
            round(max(2.2, min(5.2, (w / w_sum) * raw_total)), 2)
            for w in weights
        ]

        cues: list[tuple[float, float, str]] = []
        cursor = 0.0
        for idx, (line, d) in enumerate(zip(per_scene_lines, durations)):
            end_t = min(total_duration, cursor + max(1.0, d - (trans_dur if idx < len(durations) - 1 else 0.0)))
            if end_t > cursor:
                cues.append((round(cursor, 2), round(end_t, 2), line))
            cursor = max(0.0, cursor + d - trans_dur)

        # 4. Build full-screen scene clips (zero borders, zero letterboxing, zero stretching)
        clip_paths: list[Path] = []
        for idx, (vis, dur) in enumerate(zip(visuals["scenes"], durations), start=1):
            clip_mp4 = tmp / f"scene_{idx:02d}.mp4"
            _build_scene_clip(
                ffmpeg_bin=ffmpeg,
                visual=vis,
                output_mp4=clip_mp4,
                duration=dur,
                scene_index=idx,
                tmp_dir=tmp,
            )
            clip_paths.append(clip_mp4)

        joined_mp4 = tmp / "joined_video.mp4"
        _join_scene_clips(
            ffmpeg_bin=ffmpeg,
            clip_paths=clip_paths,
            durations=durations,
            output_mp4=joined_mp4,
            transition_duration=trans_dur,
        )

        # 5. Composite subtle dark gradient scrim + animated boxless safe-zone ASS captions + transparent watermark
        scrim_png = _create_reel_gradient_scrim_png(tmp / "scrim.png", (1080, 1920))
        ass_path = tmp / "captions.ass"
        ass_path.write_text(
            _build_safe_zone_ass(cues, language=language, brand_name=brand_name),
            encoding="utf-8",
        )
        fonts_dir = get_resolved_fonts_dir()
        ass_esc = str(ass_path).replace("\\", "/").replace(":", "\\:")
        if fonts_dir and fonts_dir.exists():
            fdir_esc = str(fonts_dir).replace("\\", "/").replace(":", "\\:")
            sub_filter = f"ass='{ass_esc}':fontsdir='{fdir_esc}'"
        else:
            sub_filter = f"ass='{ass_esc}'"

        mux_cmd = [
            ffmpeg, "-y",
            "-i", str(joined_mp4),
            "-i", str(scrim_png),
            "-i", str(mix_info["output_path"]),
            "-filter_complex", f"[0:v][1:v]overlay=0:0[scrimmed];[scrimmed]{sub_filter}[vout]",
            "-map", "[vout]",
            "-map", "2:a:0",
            "-t", f"{total_duration:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            "-movflags", "+faststart",
            str(out),
        ]
        proc = subprocess.run(mux_cmd, capture_output=True, text=True, timeout=180)
        if proc.returncode != 0 or not out.exists():
            raise RuntimeError(f"FFmpeg final Reel V2 mux failed: {(proc.stderr or '')[-360:]}")

    # 6. Strict full-bleed quality gate
    quality = validate_rendered_reel_quality(
        out,
        language=language,
        visual_meta=visuals,
        recent_asset_ids=recent_asset_ids,
        clipping_warnings=[],
        raqm_enabled=raqm_ok,
        script_text=full_script,
        require_audible_audio=True,
        require_full_bleed=require_real_visuals,
        layout_variety_count=min(len(clean_slides), 3),
    )
    return {
        "path": str(out),
        "format": "mp4",
        "width": 1080,
        "height": 1920,
        "duration_seconds": quality.get("probe", {}).get("duration_seconds", total_duration),
        "bytes": out.stat().st_size,
        "renderer_version": RENDERER_VERSION_V2,
        "style_id": style["id"],
        "raqm_enabled": raqm_ok,
        "tts": {
            "provider": tts_info["provider"],
            "voice_name": tts_info["voice_name"],
            "narration_duration_seconds": tts_info["duration_seconds"],
            "mean_volume_db": tts_info["mean_volume_db"],
            "max_volume_db": tts_info["max_volume_db"],
        },
        "audio_mix": {
            "ducking_applied": mix_info["ducking_applied"],
            "music_track_id": mix_info.get("music_track_id"),
            "music_title": mix_info.get("music_title"),
            "music_license": mix_info.get("music_license"),
            "mean_volume_db": mix_info["mean_volume_db"],
            "max_volume_db": mix_info["max_volume_db"],
        },
        "visuals": {
            "subject": visuals.get("subject", ""),
            "counts": visuals["counts"],
            "attributions": visuals["attributions"],
            "scene_selections": visuals.get("scene_selections") or [],
            "used_asset_ids": visuals["used_asset_ids"],
            "provider_status": visuals["provider_status"],
            "provider_diagnostics": visuals.get("provider_diagnostics") or {},
            "errors": visuals["errors"],
        },
        "quality": quality,
    }
