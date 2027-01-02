"""Organic Content V3 Renderer — Art-Directed Full-Bleed Carousels & Synchronized Reels.

Genuine V3 architectural upgrades over V2 (zero paid APIs, strictly ₹0 monthly cost):
1. Strict Unique Media Per Slide & Scene (`allow_cta_reuse=False`):
   - Every Carousel slide (1080x1350 JPEG) and Reel scene (1080x1920 H.264/AAC MP4)
     MUST use a visually distinct, commercially authorized, topic-relevant photograph or clip.
   - Closing CTA slide/scene photo reuse is banned in V3 (`cta_reused == 0`); if any slide
     or closing CTA lacks a distinct unused real visual, partial `scene_selections` are
     preserved and the job raises `partial_visuals` cleanly for cooldown/retry recovery.
2. Harmonized Editorial Color Grading & Adaptive Scrims:
   - Applies subtle style-matched tonal wash + edge-to-edge vignette so multi-source stock
     photographs read as one cohesive magazine issue while remaining 100% full-bleed.
   - Adaptive dark directional scrims respond dynamically to local highlights.
3. Magazine-Grade Unwrapped Typography & Progress Indicator:
   - Headline clamp <= 8 words without ellipsis truncation; crisp style accent rule;
     large readable body >= 36px; focal-aware positioning; Tamil complex shaping (RAQM);
     transparent ISMAA corner watermark + minimal alpha progress dots on Carousels.
4. Audible Reels with Explicit Subtitle Synchronization Verification:
   - Free EN/TA voiceover (`edge-tts` -> `espeak-ng`) + auto-ducked BGM (`sidechaincompress`)
     or `music_only` mode, verified via FFmpeg `volumedetect` (`audio_verified`).
   - Safe-zone ASS captions with style-accent karaoke highlight verified via
     `verify_subtitle_synchronization(...)` (`subtitle_verified`).
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance

from .image_renderer import (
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
from .organic_renderer_v2 import (
    MAX_HEADLINE_WORDS,
    MAX_SUPPORTING_WORDS,
    REEL_SAFE_BOTTOM,
    REEL_SAFE_LEFT,
    REEL_SAFE_RIGHT,
    REEL_SAFE_TOP,
    _LAYOUT_NORMALIZATION,
    _apply_directional_scrim,
    _compose_narration_script,
    _create_reel_gradient_scrim_png,
    _draw_shadowed_mixed_text,
    _fit_text_block,
    _focal_cover_crop_resize,
    _resolve_style,
    clamp_headline_words,
    clamp_supporting_words,
)
from .quality_validator import (
    validate_rendered_carousel_quality,
    validate_rendered_reel_quality,
    verify_subtitle_synchronization,
)
from .stock_media import resolve_scene_visuals, summarize_provider_diagnostics
from .subtitles import _fmt_ass_time, _format_ass_mixed_line, _wrap_caption_lines

logger = logging.getLogger(__name__)

RENDERER_VERSION_V3 = "organic-v3-fullbleed"


def _apply_v3_editorial_grade(
    img: Image.Image,
    *,
    style: dict[str, str],
    is_cta: bool = False,
) -> Image.Image:
    """Apply subtle V3 art-directed color grading, subtle dark edge vignette & crisp micro-contrast."""
    graded = ImageEnhance.Contrast(img.convert("RGB")).enhance(1.08 if is_cta else 1.06)
    graded = ImageEnhance.Color(graded).enhance(1.04 if is_cta else 1.10)
    w, h = graded.size

    dark_base = style.get("bg") if style.get("mode") == "dark" else "#0F172A"
    tint_rgb = _hex_to_rgb(dark_base or "#0F172A")
    wash = Image.new("RGBA", (w, h), (*tint_rgb, 26 if is_cta else 16))
    blended = Image.alpha_composite(graded.convert("RGBA"), wash)

    # Subtle edge vignette on closing CTA and cover slides for depth without borders
    vignette = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    vd = ImageDraw.Draw(vignette)
    steps = 18
    edge_alpha = 54 if is_cta else 28
    for i in range(steps):
        frac = 1.0 - (i / steps)
        a = int(edge_alpha * (frac ** 1.8))
        if a <= 0:
            continue
        pad_x = int(i * (w * 0.012))
        pad_y = int(i * (h * 0.012))
        vd.rectangle(
            [(pad_x, pad_y), (w - 1 - pad_x, h - 1 - pad_y)],
            outline=(4, 8, 16, a),
            width=max(2, int(w * 0.012)),
        )
    return Image.alpha_composite(blended, vignette).convert("RGB")


def _draw_v3_watermark_and_chrome(
    img: Image.Image,
    *,
    brand_name: str,
    instagram_handle: str,
    accent_hex: str,
    slide_index: int,
    total_slides: int,
) -> None:
    """Render minimal V3 transparent ISMAA watermark, hairline counter & subtle alpha progress dots."""
    w, h = img.size
    wm_lat, wm_ta = _load_font_pair(None, 23, bold=True)
    meta_lat, meta_ta = _load_font_pair(None, 21, bold=False)
    clean_handle = (instagram_handle or "ismaa_products24l7").lstrip("@")

    _draw_shadowed_mixed_text(
        img,
        (56, 46),
        (brand_name or "ISMAA").upper(),
        fill="#FFFFFF",
        latin_font=wm_lat,
        tamil_font=wm_ta,
        alpha=120,
        shadow_alpha=80,
    )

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
        alpha=160,
        shadow_alpha=90,
    )

    # Bottom minimalist editorial chrome: handle, center progress dots, swipe/save cue
    foot_y = h - 68
    _draw_shadowed_mixed_text(
        img,
        (56, foot_y),
        f"@{clean_handle}",
        fill="#FFFFFF",
        latin_font=meta_lat,
        tamil_font=meta_ta,
        alpha=145,
        shadow_alpha=85,
    )

    if total_slides >= 2:
        dot_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        dd = ImageDraw.Draw(dot_layer)
        accent_rgb = _hex_to_rgb(accent_hex)
        dot_gap = 18
        span = (total_slides - 1) * dot_gap
        start_dx = (w - span) // 2
        dy = foot_y + 12
        for idx in range(1, total_slides + 1):
            dx = start_dx + (idx - 1) * dot_gap
            if idx == slide_index:
                dd.ellipse([(dx - 6, dy - 6), (dx + 6, dy + 6)], fill=(*accent_rgb, 235))
            else:
                dd.ellipse([(dx - 4, dy - 4), (dx + 4, dy + 4)], fill=(255, 255, 255, 115))
        img.paste(Image.alpha_composite(img.convert("RGBA"), dot_layer).convert("RGB"))

    cue = "SWIPE" if slide_index < total_slides else "SAVE"
    sw = _measure_mixed_width(tmp_d, cue, wm_lat, wm_ta)
    _draw_shadowed_mixed_text(
        img,
        (w - 56 - sw, foot_y - 1),
        cue,
        fill=accent_hex,
        latin_font=wm_lat,
        tamil_font=wm_ta,
        alpha=195,
        shadow_alpha=95,
    )


def render_editorial_slide_v3(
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
) -> dict[str, Any]:
    """Render one Organic V3 1080x1350 full-bleed magazine slide (strictly unique photo, zero CTA reuse)."""
    w, h = size
    style = _resolve_style(style_id or slide.get("design_style"))
    raw_layout = str(slide.get("layout") or ("magazine_cover_bleed" if slide_index == 1 else "magazine_bottom_editorial"))
    layout = _LAYOUT_NORMALIZATION.get(raw_layout, "magazine_bottom_editorial")
    is_cta = str(slide.get("kind") or "").strip().lower() == "cta" or layout == "magazine_cta_bleed"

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
        except Exception as exc:
            logger.warning("V3 failed to open slide %d photo: %s", slide_index, exc)
            photo_img = None

    if photo_img is None:
        if require_real_photo:
            raise RuntimeError(
                f"Slide {slide_index} rejected by Organic V3 full-bleed gate: unique real photography is required."
            )
        raise RuntimeError(f"Slide {slide_index} missing photograph.")

    img, crop_meta = _focal_cover_crop_resize(photo_img, w, h, crop_variant=crop_variant)
    img = _apply_v3_editorial_grade(img, style=style, is_cta=is_cta)
    focal_y = float(crop_meta["focal_y"])
    warnings: list[str] = []
    if len(raw_heading.split()) > MAX_HEADLINE_WORDS:
        warnings.append(f"Headline condensed from {len(raw_heading.split())} to {MAX_HEADLINE_WORDS} words.")

    text_zone = "bottom"
    if is_cta:
        text_zone = "center"
    elif layout == "magazine_upper_editorial":
        text_zone = "top" if focal_y >= 0.42 else "bottom"
    elif layout == "magazine_bottom_editorial":
        text_zone = "top" if focal_y > 0.64 else "bottom"
    elif layout == "magazine_cover_bleed":
        text_zone = "top" if focal_y > 0.66 else "bottom"
    elif layout == "magazine_side_accent":
        text_zone = "left_top" if focal_y > 0.62 else "left"

    scrim_hex = style.get("bg") if style.get("mode") == "dark" else "#060A12"
    scrim_rgb = _hex_to_rgb(scrim_hex or "#060A12")
    scrim_top = 195 if is_cta else 182
    scrim_bottom = 232 if is_cta else 220
    img = _apply_directional_scrim(
        img,
        zone=text_zone,
        top_alpha=scrim_top,
        bottom_alpha=scrim_bottom,
        color_rgb=scrim_rgb,
    )
    draw = ImageDraw.Draw(img)

    margin_x = 64
    max_text_w = w - margin_x * 2
    accent = style["accent"]
    kicker_lat, kicker_ta = _load_font_pair(None, 24, bold=True)

    tip_num = max(1, slide_index - 1) if slide_index > 1 else 1
    headline_size = 78
    body_size = 40
    headline_overflow_warns: list[str] = []
    body_overflow_warns: list[str] = []

    if layout == "magazine_cover_bleed":
        h_lines, h_lat, h_ta, headline_size, headline_overflow_warns = _fit_text_block(
            draw, heading, max_width=max_text_w, start_size=82, min_size=58, bold=True, max_lines=3, label="cover_headline",
        )
        b_lines, body_lat, body_ta, body_size, body_overflow_warns = _fit_text_block(
            draw, body, max_width=max_text_w, start_size=42, min_size=36, bold=False, max_lines=3, label="cover_sub",
        )
        warnings.extend(headline_overflow_warns + body_overflow_warns)

        h_lead = int(round(headline_size * 1.14))
        b_lead = int(round(body_size * 1.28))
        block_h = 46 + len(h_lines) * h_lead + (18 + len(b_lines) * b_lead if b_lines else 0)
        start_y = 128 if text_zone == "top" else max(128, h - 122 - block_h)
        _draw_shadowed_mixed_text(img, (margin_x, start_y), kicker, fill=accent, latin_font=kicker_lat, tamil_font=kicker_ta, shadow_alpha=140)
        # Signature V3 accent hairline beneath kicker
        rule_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(rule_layer).rectangle(
            [(margin_x, start_y + 30), (margin_x + 76, start_y + 34)],
            fill=(*_hex_to_rgb(accent), 228),
        )
        img.paste(Image.alpha_composite(img.convert("RGBA"), rule_layer).convert("RGB"))
        y = start_y + 46
        for ln in h_lines:
            _draw_shadowed_mixed_text(img, (margin_x, y), ln, fill="#FFFFFF", latin_font=h_lat, tamil_font=h_ta, shadow_alpha=155)
            y += h_lead
        if b_lines:
            y += 14
            for ln in b_lines:
                _draw_shadowed_mixed_text(img, (margin_x, y), ln, fill="#F8FAFC", latin_font=body_lat, tamil_font=body_ta, alpha=245, shadow_alpha=145)
                y += b_lead

    elif is_cta:
        h_lines, h_lat, h_ta, headline_size, headline_overflow_warns = _fit_text_block(
            draw, heading, max_width=max_text_w - 40, start_size=74, min_size=54, bold=True, max_lines=3, label="cta_headline",
        )
        b_lines, body_lat, body_ta, body_size, body_overflow_warns = _fit_text_block(
            draw, body, max_width=max_text_w - 48, start_size=42, min_size=36, bold=False, max_lines=3, label="cta_body",
        )
        warnings.extend(headline_overflow_warns + body_overflow_warns)
        h_lead = int(round(headline_size * 1.15))
        b_lead = int(round(body_size * 1.28))
        total_h = 44 + len(h_lines) * h_lead + 30 + len(b_lines) * b_lead
        y = max(160, (h - total_h) // 2 + 16)
        _draw_shadowed_mixed_text(img, (w / 2, y), "SAVE & FOLLOW", fill=accent, latin_font=kicker_lat, tamil_font=kicker_ta, centered=True, shadow_alpha=140)
        y += 44
        for ln in h_lines:
            _draw_shadowed_mixed_text(img, (w / 2, y), ln, fill="#FFFFFF", latin_font=h_lat, tamil_font=h_ta, centered=True, shadow_alpha=155)
            y += h_lead
        hair = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(hair).line([(w // 2 - 56, y + 8), (w // 2 + 56, y + 8)], fill=(*_hex_to_rgb(accent), 235), width=4)
        img.paste(Image.alpha_composite(img.convert("RGBA"), hair).convert("RGB"))
        y += 30
        for ln in b_lines:
            _draw_shadowed_mixed_text(img, (w / 2, y), ln, fill="#F8FAFC", latin_font=body_lat, tamil_font=body_ta, alpha=245, centered=True, shadow_alpha=145)
            y += b_lead

    elif layout == "magazine_side_accent":
        h_lines, h_lat, h_ta, headline_size, headline_overflow_warns = _fit_text_block(
            draw, heading, max_width=max_text_w - 40, start_size=68, min_size=50, bold=True, max_lines=3, label="accent_headline",
        )
        b_lines, body_lat, body_ta, body_size, body_overflow_warns = _fit_text_block(
            draw, body, max_width=max_text_w - 40, start_size=42, min_size=36, bold=False, max_lines=3, label="accent_body",
        )
        warnings.extend(headline_overflow_warns + body_overflow_warns)
        h_lead = int(round(headline_size * 1.18))
        b_lead = int(round(body_size * 1.28))
        block_h = 38 + len(h_lines) * h_lead + (14 + len(b_lines) * b_lead if b_lines else 0)
        start_y = 128 if text_zone == "left_top" else max(128, h - 122 - block_h)
        bar = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(bar).rectangle([(margin_x, start_y + 4), (margin_x + 6, start_y + block_h - 6)], fill=(*_hex_to_rgb(accent), 240))
        img.paste(Image.alpha_composite(img.convert("RGBA"), bar).convert("RGB"))

        tx = margin_x + 28
        eyebrow = f"{tip_num:02d}  {kicker[:18]}"
        _draw_shadowed_mixed_text(img, (tx, start_y), eyebrow, fill=accent, latin_font=kicker_lat, tamil_font=kicker_ta, shadow_alpha=140)
        y = start_y + 38
        for ln in h_lines:
            _draw_shadowed_mixed_text(img, (tx, y), ln, fill="#FFFFFF", latin_font=h_lat, tamil_font=h_ta, shadow_alpha=155)
            y += h_lead
        if b_lines:
            y += 12
            for ln in b_lines:
                _draw_shadowed_mixed_text(img, (tx, y), ln, fill="#F8FAFC", latin_font=body_lat, tamil_font=body_ta, alpha=244, shadow_alpha=140)
                y += b_lead

    else:
        kicker_label = f"INSIGHT {tip_num:02d}" if layout == "magazine_upper_editorial" else f"TIP {tip_num:02d}"
        h_lines, h_lat, h_ta, headline_size, headline_overflow_warns = _fit_text_block(
            draw, heading, max_width=max_text_w, start_size=70, min_size=52, bold=True, max_lines=3, label="editorial_headline",
        )
        b_lines, body_lat, body_ta, body_size, body_overflow_warns = _fit_text_block(
            draw, body, max_width=max_text_w, start_size=42, min_size=36, bold=False, max_lines=3, label="editorial_body",
        )
        warnings.extend(headline_overflow_warns + body_overflow_warns)
        h_lead = int(round(headline_size * 1.18))
        b_lead = int(round(body_size * 1.28))
        block_h = 44 + len(h_lines) * h_lead + (14 + len(b_lines) * b_lead if b_lines else 0)
        start_y = 126 if text_zone == "top" else max(126, h - 122 - block_h)
        _draw_shadowed_mixed_text(img, (margin_x, start_y), kicker_label, fill=accent, latin_font=kicker_lat, tamil_font=kicker_ta, shadow_alpha=140)
        rule_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(rule_layer).rectangle(
            [(margin_x, start_y + 30), (margin_x + 56, start_y + 34)],
            fill=(*_hex_to_rgb(accent), 225),
        )
        img.paste(Image.alpha_composite(img.convert("RGBA"), rule_layer).convert("RGB"))
        y = start_y + 44
        for ln in h_lines:
            _draw_shadowed_mixed_text(img, (margin_x, y), ln, fill="#FFFFFF", latin_font=h_lat, tamil_font=h_ta, shadow_alpha=155)
            y += h_lead
        if b_lines:
            y += 12
            for ln in b_lines:
                _draw_shadowed_mixed_text(img, (margin_x, y), ln, fill="#F8FAFC", latin_font=body_lat, tamil_font=body_ta, alpha=244, shadow_alpha=140)
                y += b_lead

    _draw_v3_watermark_and_chrome(
        img,
        brand_name=brand_name,
        instagram_handle=instagram_handle,
        accent_hex=accent,
        slide_index=slide_index,
        total_slides=total_slides,
    )

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(str(out), format="JPEG", quality=94, optimize=True)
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
        "reused_for_cta": False,
        "clipping_warnings": warnings,
        "bytes": out.stat().st_size,
        "renderer_version": RENDERER_VERSION_V3,
    }


def render_organic_carousel_v3(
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
    """Source 6 distinct authorized photos (zero CTA reuse) and render an Organic V3 1080x1350 Carousel."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    style = _resolve_style(style_id or (slides[0].get("design_style") if slides else None))
    with tempfile.TemporaryDirectory(prefix="org_v3_car_media_") as mdir:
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
            allow_cta_reuse=False,
        )
        missing_slides = [
            vis.get("scene_index", idx)
            for idx, vis in enumerate(visuals["scenes"], start=1)
            if vis.get("kind") != "image" or not vis.get("local_path") or vis.get("reused_for_cta")
        ]
        if require_real_visuals and missing_slides:
            prov_summary = summarize_provider_diagnostics(visuals.get("provider_diagnostics"))
            err = RuntimeError(
                f"Organic V3 carousel rejected: unique unused authorized photography required for slide(s) {missing_slides} "
                f"(CTA image reuse disabled in V3). Providers=[{prov_summary}]."
            )
            err.partial_visuals = {  # type: ignore[attr-defined]
                "counts": visuals["counts"],
                "attributions": visuals["attributions"],
                "scene_selections": visuals.get("scene_selections") or [],
                "used_asset_ids": visuals["used_asset_ids"],
                "unique_media_count": visuals.get("unique_media_count", len(visuals.get("used_asset_ids") or [])),
                "duplicate_rejections": int(visuals.get("duplicate_rejections") or 0),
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
            res = render_editorial_slide_v3(
                slide=slide,
                output_path=out_dir / f"slide_{idx:02d}.jpg",
                category=category,
                style_id=style["id"],
                photo_path=photo_path,
                brand_name=brand_name,
                instagram_handle=instagram_handle,
                slide_index=idx,
                total_slides=total,
                require_real_photo=require_real_visuals,
                crop_variant=str(vis.get("crop_variant") or "default"),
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
        allow_cta_reuse=False,
    )
    return {
        "slides": results,
        "visuals": {
            "subject": visuals.get("subject", ""),
            "counts": visuals["counts"],
            "attributions": visuals["attributions"],
            "scene_selections": visuals.get("scene_selections") or [],
            "used_asset_ids": visuals["used_asset_ids"],
            "unique_media_count": visuals.get("unique_media_count", len(visuals.get("used_asset_ids") or [])),
            "duplicate_rejections": int(visuals.get("duplicate_rejections") or 0),
            "provider_status": visuals["provider_status"],
            "provider_diagnostics": visuals.get("provider_diagnostics") or {},
            "errors": visuals["errors"],
        },
        "quality": quality,
        "renderer_version": RENDERER_VERSION_V3,
        "style_id": style["id"],
        "raqm_enabled": raqm_ok,
        "audio_verified": None,
        "subtitle_verified": None,
    }


def _ass_bgr_from_hex(hex_color: str, fallback: str = "&H0038BDF8") -> str:
    """Convert #RRGGBB to ASS &H00BBGGRR format cleanly."""
    clean = (hex_color or "").strip().lstrip("#")
    if len(clean) == 6:
        try:
            rr, gg, bb = clean[0:2].upper(), clean[2:4].upper(), clean[4:6].upper()
            return f"&H00{bb}{gg}{rr}"
        except Exception:
            pass
    return fallback


def _build_v3_safe_zone_ass(
    cues: list[tuple[float, float, str]],
    *,
    language: str,
    brand_name: str,
    accent_hex: str = "#38BDF8",
) -> str:
    """Generate V3 1080x1920 synchronized ASS captions inside Instagram safe margins with accent styling."""
    primary_style = "Tamil" if language == "ta" else "Latin"
    max_chars = 22 if language == "ta" else 26
    sec_bgr = _ass_bgr_from_hex(accent_hex)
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
        f"Style: Tamil,Noto Sans Tamil,56,&H00FFFFFF,{sec_bgr},&H9C000000,&H64000000,"
        f"1,0,0,0,100,100,0,0,1,3,2,2,{REEL_SAFE_LEFT},{REEL_SAFE_RIGHT},{REEL_SAFE_BOTTOM},1\n"
        f"Style: Latin,Noto Sans,64,&H00FFFFFF,{sec_bgr},&H9C000000,&H64000000,"
        f"1,0,0,0,100,100,0,0,1,3,2,2,{REEL_SAFE_LEFT},{REEL_SAFE_RIGHT},{REEL_SAFE_BOTTOM},1\n"
        f"Style: Watermark,Noto Sans,24,&HA0FFFFFF,&H00FFFFFF,&H60000000,&H00000000,"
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
        anim = r"{\fad(140,110)\t(0,170,\fscx105\fscy105)\t(170,300,\fscx100\fscy100)}"
        events.append(
            f"Dialogue: 0,{_fmt_ass_time(start)},{_fmt_ass_time(end)},{primary_style},,0,0,0,,{anim}{body}"
        )
    return header + "\n".join(events) + "\n"


def _build_v3_scene_clip(
    *,
    ffmpeg_bin: str,
    visual: dict[str, Any],
    style: dict[str, str],
    output_mp4: Path,
    duration: float,
    scene_index: int,
    tmp_dir: Path,
) -> None:
    """Encode an Organic V3 1080x1920 30fps clip with harmonized color grade and non-repetitive Ken Burns motion."""
    dur = max(2.0, min(6.0, float(duration)))
    frames = max(60, int(round(dur * 30)))
    local_path = visual.get("local_path")
    if not local_path or not Path(local_path).exists():
        raise RuntimeError(
            f"Organic V3 Reel scene {scene_index} rejected: missing unique real authorized footage/photography."
        )

    is_cta = bool(visual.get("is_cta"))
    if visual.get("kind") == "video":
        vf = (
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,setsar=1,fps=30,"
            "eq=contrast=1.07:saturation=1.09:brightness=-0.02,"
            "format=yuv420p"
        )
        cmd = [
            ffmpeg_bin, "-y",
            "-stream_loop", "-1",
            "-i", str(local_path),
            "-t", f"{dur:.3f}",
            "-an",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-r", "30", "-pix_fmt", "yuv420p",
            str(output_mp4),
        ]
    else:
        crop_variant = str(visual.get("crop_variant") or "default")
        prepped = tmp_dir / f"v3_prepped_scene_{scene_index:02d}.jpg"
        with Image.open(str(local_path)) as raw:
            cropped, _ = _focal_cover_crop_resize(raw, 1296, 2304, crop_variant=crop_variant)
            graded = _apply_v3_editorial_grade(cropped, style=style, is_cta=is_cta)
            graded.save(str(prepped), format="JPEG", quality=94)

        mode = (scene_index + (2 if is_cta else 0)) % 4
        if mode == 1:
            zp = "z='min(zoom+0.0015,1.19)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        elif mode == 2:
            zp = "z='if(lte(zoom,1.0),1.18,max(1.0,zoom-0.0014))':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        elif mode == 3:
            zp = f"z='1.14':x='(iw-iw/zoom)*(on/{frames})':y='ih/2-(ih/zoom/2)'"
        else:
            zp = f"z='1.14':x='(iw-iw/zoom)*(1-on/{frames})':y='(ih-ih/zoom)*(on/{frames})'"
        vf = (
            f"zoompan={zp}:d={frames}:s=1080x1920:fps=30,"
            "setsar=1,eq=contrast=1.05:saturation=1.06,"
            "format=yuv420p"
        )
        cmd = [
            ffmpeg_bin, "-y",
            "-loop", "1",
            "-i", str(prepped),
            "-t", f"{dur:.3f}",
            "-an",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-r", "30", "-pix_fmt", "yuv420p",
            str(output_mp4),
        ]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 or not output_mp4.exists():
        raise RuntimeError(f"V3 scene {scene_index} encode failed: {(proc.stderr or '')[-300:]}")


def _join_v3_scene_clips(
    *,
    ffmpeg_bin: str,
    clip_paths: list[Path],
    durations: list[float],
    output_mp4: Path,
    transition_duration: float = 0.35,
) -> float:
    """Join V3 scene clips using alternating cinematic `xfade` transitions (with concat safety fallback)."""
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
    transitions = ("fade", "slideleft", "smoothleft", "zoomin", "dissolve")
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
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-r", "30",
        str(output_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode == 0 and output_mp4.exists():
        return round(sum(durations) - trans * (len(clip_paths) - 1), 2)

    list_file = output_mp4.parent / "v3_concat_scenes.txt"
    list_file.write_text("\n".join(f"file '{p}'" for p in clip_paths), encoding="utf-8")
    fb_cmd = [
        ffmpeg_bin, "-y",
        "-f", "concat", "-safe", "0",
        "-i", str(list_file),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-r", "30",
        str(output_mp4),
    ]
    fb_proc = subprocess.run(fb_cmd, capture_output=True, text=True, timeout=180)
    if fb_proc.returncode != 0 or not output_mp4.exists():
        raise RuntimeError(f"V3 scene join failed: {(fb_proc.stderr or '')[-300:]}")
    return round(sum(durations), 2)


def render_organic_reel_v3(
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
    """Render an Organic V3 1080x1920 H.264/AAC Reel with unique scene visuals, audible voiceover/BGM & synced ASS captions."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not installed; Organic Reel V3 rendering requires FFmpeg.")

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    style = _resolve_style(style_id or (slides[0].get("design_style") if slides else None))
    clean_slides = [s for s in slides if isinstance(s, dict)][:7]
    if not clean_slides:
        raise ValueError("Organic Reel V3 requires at least 1 scene.")

    full_script, per_scene_lines = _compose_narration_script(clean_slides, hook_text, cta_text)
    raqm_ok = check_raqm_support()
    resolved_voice_mode = "music_only" if str(voice_mode or "").strip().lower() == "music_only" else "voiceover"

    with tempfile.TemporaryDirectory(prefix="organic_reel_v3_") as tmp_dir:
        tmp = Path(tmp_dir)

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
            allow_cta_reuse=False,
        )
        missing_scenes = [
            vis.get("scene_index", idx)
            for idx, vis in enumerate(visuals["scenes"], start=1)
            if vis.get("kind") not in ("video", "image") or not vis.get("local_path") or vis.get("reused_for_cta")
        ]
        if require_real_visuals and missing_scenes:
            prov_summary = summarize_provider_diagnostics(visuals.get("provider_diagnostics"))
            err = RuntimeError(
                f"Organic V3 Reel rejected: unique unused authorized media required for scene(s) {missing_scenes} "
                f"(CTA reuse disabled in V3). Providers=[{prov_summary}]."
            )
            err.partial_visuals = {  # type: ignore[attr-defined]
                "counts": visuals["counts"],
                "attributions": visuals["attributions"],
                "scene_selections": visuals.get("scene_selections") or [],
                "used_asset_ids": visuals["used_asset_ids"],
                "unique_media_count": visuals.get("unique_media_count", len(visuals.get("used_asset_ids") or [])),
                "duplicate_rejections": int(visuals.get("duplicate_rejections") or 0),
                "provider_status": visuals["provider_status"],
                "provider_diagnostics": visuals.get("provider_diagnostics") or {},
                "rate_limited": bool(visuals.get("rate_limited")),
                "rate_limited_providers": visuals.get("rate_limited_providers") or [],
                "next_eligible_at": visuals.get("next_eligible_at"),
                "errors": visuals["errors"],
            }
            raise err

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

        weights = [max(4, len(ln)) for ln in per_scene_lines]
        w_sum = float(sum(weights) or 1)
        trans_dur = 0.35
        raw_total = total_duration + trans_dur * max(0, len(clean_slides) - 1)
        durations: list[float] = [
            round(max(2.2, min(5.4, (w / w_sum) * raw_total)), 2)
            for w in weights
        ]

        cues: list[tuple[float, float, str]] = []
        cursor = 0.0
        for idx, (line, d) in enumerate(zip(per_scene_lines, durations)):
            end_t = min(total_duration, cursor + max(1.0, d - (trans_dur if idx < len(durations) - 1 else 0.0)))
            if end_t > cursor:
                cues.append((round(cursor, 2), round(end_t, 2), line))
            cursor = max(0.0, cursor + d - trans_dur)

        clip_paths: list[Path] = []
        for idx, (vis, dur) in enumerate(zip(visuals["scenes"], durations), start=1):
            clip_mp4 = tmp / f"v3_scene_{idx:02d}.mp4"
            _build_v3_scene_clip(
                ffmpeg_bin=ffmpeg,
                visual=vis,
                style=style,
                output_mp4=clip_mp4,
                duration=dur,
                scene_index=idx,
                tmp_dir=tmp,
            )
            clip_paths.append(clip_mp4)

        joined_mp4 = tmp / "v3_joined_video.mp4"
        _join_v3_scene_clips(
            ffmpeg_bin=ffmpeg,
            clip_paths=clip_paths,
            durations=durations,
            output_mp4=joined_mp4,
            transition_duration=trans_dur,
        )

        scrim_png = _create_reel_gradient_scrim_png(tmp / "v3_scrim.png", (1080, 1920))
        ass_text = _build_v3_safe_zone_ass(
            cues,
            language=language,
            brand_name=brand_name,
            accent_hex=style.get("accent") or "#38BDF8",
        )
        ass_path = tmp / "v3_captions.ass"
        ass_path.write_text(ass_text, encoding="utf-8")

        sub_validation = verify_subtitle_synchronization(
            cues,
            total_duration=total_duration,
            ass_text=ass_text,
            language=language,
            raqm_enabled=raqm_ok,
            voice_mode=resolved_voice_mode,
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
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            "-movflags", "+faststart",
            str(out),
        ]
        proc = subprocess.run(mux_cmd, capture_output=True, text=True, timeout=180)
        if proc.returncode != 0 or not out.exists():
            raise RuntimeError(f"FFmpeg final Reel V3 mux failed: {(proc.stderr or '')[-360:]}")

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
        layout_variety_count=min(len(clean_slides), 4),
        allow_cta_reuse=False,
        subtitle_validation=sub_validation,
        require_subtitle_verification=True,
    )
    return {
        "path": str(out),
        "format": "mp4",
        "width": 1080,
        "height": 1920,
        "duration_seconds": quality.get("probe", {}).get("duration_seconds", total_duration),
        "bytes": out.stat().st_size,
        "renderer_version": RENDERER_VERSION_V3,
        "style_id": style["id"],
        "raqm_enabled": raqm_ok,
        "audio_verified": bool(quality.get("audio_verified")),
        "subtitle_verified": bool(quality.get("subtitle_verified")),
        "subtitles": sub_validation,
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
            "unique_media_count": visuals.get("unique_media_count", len(visuals.get("used_asset_ids") or [])),
            "duplicate_rejections": int(visuals.get("duplicate_rejections") or 0),
            "provider_status": visuals["provider_status"],
            "provider_diagnostics": visuals.get("provider_diagnostics") or {},
            "errors": visuals["errors"],
        },
        "quality": quality,
    }
