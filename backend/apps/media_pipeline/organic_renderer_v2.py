"""Organic Content V2 Renderer — Editorial Carousels & Motion-Rich Narrated Instagram Reels.

Upgrades static text cards into Instagram-ready creative assets at zero API cost:
- Editorial Carousels (1080x1350 JPEG):
  - 7 rotating light/dark magazine design styles
  - Distinct layouts: cover_hero_photo, full_photo_tip, split_editorial,
    comparison_card (Avoid vs Do), diagram_visual (8 original vector diagrams),
    checklist_card, summary_cta
  - Full-width photography from Pexels/Pixabay/workspace media with readability scrims
  - High-contrast dual Tamil + English shaping (HarfBuzz/RAQM)
- Professional Instagram Reels (1080x1920 H.264/AAC 30fps MP4, 15-30s):
  - Scene cuts every 2-4 seconds synced to real voiceover cues
  - Stock video clips OR high-res photos with smooth Ken Burns camera movement
  - Strong visual hook within the first 2 seconds
  - Smooth xfade scene transitions
  - Bold animated ASS captions inside Instagram Reels UI safe zones
  - Auto-ducked copyright-free background music under Tamil/English narration
  - Subtle corner ISMAA watermark
"""
from __future__ import annotations

import logging
import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from apps.automation.organic_planner import DESIGN_STYLES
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
    mix_narration_with_background_music,
    synthesize_organic_narration,
)
from .quality_validator import (
    validate_rendered_carousel_quality,
    validate_rendered_reel_quality,
)
from .stock_media import resolve_scene_visuals
from .subtitles import _fmt_ass_time, _format_ass_mixed_line, _wrap_caption_lines

logger = logging.getLogger(__name__)

RENDERER_VERSION_V2 = "organic-v2"

# Instagram Reels UI safe zones on 1080x1920 canvas
REEL_SAFE_TOP = 185
REEL_SAFE_BOTTOM = 380
REEL_SAFE_LEFT = 72
REEL_SAFE_RIGHT = 132

_STYLE_BY_ID: dict[str, dict[str, str]] = {s["id"]: s for s in DESIGN_STYLES}


def _resolve_style(style_id: str | None) -> dict[str, str]:
    if style_id and style_id in _STYLE_BY_ID:
        return _STYLE_BY_ID[style_id]
    return DESIGN_STYLES[0]


def _cover_crop_resize(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Center-crop and resize any image to fill (target_w, target_h) with zero stretching."""
    src = img.convert("RGB")
    sw, sh = src.size
    if sw <= 0 or sh <= 0:
        return Image.new("RGB", (target_w, target_h), (15, 23, 42))
    target_ratio = target_w / target_h
    src_ratio = sw / sh
    if src_ratio > target_ratio:
        new_w = int(sh * target_ratio)
        left = (sw - new_w) // 2
        src = src.crop((left, 0, left + new_w, sh))
    else:
        new_h = int(sw / target_ratio)
        top = (sh - new_h) // 2
        src = src.crop((0, top, sw, top + new_h))
    return src.resize((target_w, target_h), Image.Resampling.LANCZOS)


def _apply_gradient_scrim(
    base: Image.Image,
    *,
    top_alpha: int = 110,
    bottom_alpha: int = 225,
    color_rgb: tuple[int, int, int] = (7, 11, 22),
) -> Image.Image:
    """Overlay smooth editorial vertical scrim so white headlines stay crisp over any photo."""
    w, h = base.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    steps = 120
    band_h = h / steps
    for i in range(steps):
        t = i / max(1, steps - 1)
        # Stronger darkening at top (badge/watermark) and bottom (headline/caption)
        if t < 0.35:
            a = int(top_alpha * (1.0 - t / 0.35))
        elif t > 0.45:
            a = int(bottom_alpha * ((t - 0.45) / 0.55) ** 1.15)
        else:
            a = 20
        od.rectangle([(0, int(i * band_h)), (w, int((i + 1) * band_h) + 1)], fill=(*color_rgb, max(0, min(255, a))))
    return Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")


def _wrap_text_tracked(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: float,
    latin_font,
    tamil_font,
    max_lines: int = 4,
    label: str = "text",
) -> tuple[list[str], list[str]]:
    """Wrap mixed EN/TA text and emit clipping warnings when copy overflows max_lines."""
    words = (text or "").strip().split()
    if not words:
        return [], []
    lines: list[str] = []
    warnings: list[str] = []
    cur = words[0]
    overflowed = False
    for idx, word in enumerate(words[1:], start=1):
        trial = f"{cur} {word}"
        if _measure_mixed_width(draw, trial, latin_font, tamil_font) <= max_width:
            cur = trial
        else:
            lines.append(cur)
            if len(lines) >= max_lines:
                overflowed = True
                break
            cur = word
    if len(lines) < max_lines:
        lines.append(cur)
    if overflowed:
        warnings.append(f"Possible text clipping on {label} (exceeded {max_lines} lines).")
    return lines[:max_lines], warnings


def _draw_rich_backdrop(size: tuple[int, int], style: dict[str, str], seed_idx: int = 1) -> Image.Image:
    """Create a rich, layered editorial backdrop (radial glow + subtle grid texture — never flat blank)."""
    w, h = size
    bg_rgb = _hex_to_rgb(style["bg"])
    acc_rgb = _hex_to_rgb(style["accent"])
    img = Image.new("RGB", (w, h), bg_rgb)
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)

    # Diagonal soft spotlight blooms
    cx1 = int(w * (0.2 if seed_idx % 2 == 0 else 0.82))
    cy1 = int(h * 0.18)
    cx2 = int(w * (0.85 if seed_idx % 2 == 0 else 0.15))
    cy2 = int(h * 0.78)
    alpha_scale = 0.22 if style["mode"] == "dark" else 0.14
    for r, frac in ((460, 0.25), (320, 0.45), (180, 0.75)):
        a = int(255 * alpha_scale * frac)
        gd.ellipse([(cx1 - r, cy1 - r), (cx1 + r, cy1 + r)], fill=(*acc_rgb, a))
        gd.ellipse([(cx2 - r, cy2 - r), (cx2 + r, cy2 + r)], fill=(*acc_rgb, max(10, a // 2)))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=65))
    img = Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")

    # Subtle architectural dot/line grid texture
    draw = ImageDraw.Draw(img)
    grid_col = (
        tuple(min(255, c + 16) for c in bg_rgb)
        if style["mode"] == "dark"
        else tuple(max(0, c - 14) for c in bg_rgb)
    )
    step = 90
    for gx in range(step, w, step):
        draw.line([(gx, 0), (gx, h)], fill=grid_col, width=1)
    for gy in range(step, h, step):
        draw.line([(0, gy), (w, gy)], fill=grid_col, width=1)
    return img


def _draw_topic_diagram(
    img: Image.Image,
    box: tuple[int, int, int, int],
    diagram_type: str,
    style: dict[str, str],
) -> None:
    """Render an original, high-contrast topic-specific vector diagram inside `box`."""
    x0, y0, x1, y1 = box
    w = x1 - x0
    h = y1 - y0
    draw = ImageDraw.Draw(img)
    surface = style["surface"]
    accent = style["accent"]
    muted = style["muted"]
    text_col = style["text"]
    is_dark = style["mode"] == "dark"
    track_col = "#1E293B" if is_dark else "#E2E8F0"
    warn_col = "#F43F5E"
    ok_col = "#10B981"

    draw.rounded_rectangle([(x0, y0), (x1, y1)], radius=28, fill=surface, outline=accent, width=3)
    lbl_lat, lbl_ta = _load_font_pair(None, 24, bold=True)
    sm_lat, sm_ta = _load_font_pair(None, 20, bold=False)

    cx = (x0 + x1) // 2
    pad = 48

    if diagram_type == "battery_curve":
        _draw_mixed_text(draw, (x0 + pad, y0 + 28), "BATTERY HEALTH ZONE", fill=accent, latin_font=lbl_lat, tamil_font=lbl_ta)
        bar_y = y0 + h // 2 - 36
        bar_x0, bar_x1 = x0 + pad, x1 - pad
        bw = bar_x1 - bar_x0
        draw.rounded_rectangle([(bar_x0, bar_y), (bar_x1, bar_y + 72)], radius=18, fill=track_col)
        # Red low zone (0-20%), Green sweet spot (20-80%), Amber high (80-100%)
        draw.rounded_rectangle([(bar_x0, bar_y), (bar_x0 + int(bw * 0.2), bar_y + 72)], radius=14, fill=warn_col)
        draw.rectangle([(bar_x0 + int(bw * 0.2), bar_y), (bar_x0 + int(bw * 0.8), bar_y + 72)], fill=ok_col)
        draw.rounded_rectangle([(bar_x0 + int(bw * 0.8), bar_y), (bar_x1, bar_y + 72)], radius=14, fill="#F59E0B")
        _draw_centered_mixed_text(draw, bar_x0 + bw * 0.1, bar_y + 92, "0-20%", fill=warn_col, latin_font=sm_lat, tamil_font=sm_ta)
        _draw_centered_mixed_text(draw, bar_x0 + bw * 0.5, bar_y + 92, "SWEET SPOT (COOL)", fill=ok_col, latin_font=lbl_lat, tamil_font=lbl_ta)
        _draw_centered_mixed_text(draw, bar_x0 + bw * 0.9, bar_y + 92, "HOT 100%", fill="#F59E0B", latin_font=sm_lat, tamil_font=sm_ta)
        # Battery tip nub
        draw.rounded_rectangle([(bar_x1 + 4, bar_y + 20), (bar_x1 + 20, bar_y + 52)], radius=6, fill=accent)

    elif diagram_type == "usbc_lanes":
        _draw_mixed_text(draw, (x0 + pad, y0 + 28), "SAME PLUG · DIFFERENT WIRING", fill=accent, latin_font=lbl_lat, tamil_font=lbl_ta)
        rows = [("Basic Charge Cable", 0.35, "#F59E0B"), ("Fast Charge + Data", 0.72, accent), ("Full Speed Certified", 1.0, ok_col)]
        ry = y0 + 100
        for label, frac, col in rows:
            _draw_mixed_text(draw, (x0 + pad, ry), label, fill=text_col, latin_font=sm_lat, tamil_font=sm_ta)
            bx0, bx1 = x0 + pad, x1 - pad
            draw.rounded_rectangle([(bx0, ry + 34), (bx1, ry + 60)], radius=13, fill=track_col)
            draw.rounded_rectangle([(bx0, ry + 34), (bx0 + int((bx1 - bx0) * frac), ry + 60)], radius=13, fill=col)
            ry += 92

    elif diagram_type == "wifi_waves":
        _draw_mixed_text(draw, (x0 + pad, y0 + 28), "ROUTER PLACEMENT COVERAGE", fill=accent, latin_font=lbl_lat, tamil_font=lbl_ta)
        # Floorplan box
        fx0, fy0, fx1, fy1 = x0 + pad, y0 + 88, x1 - pad, y1 - 68
        draw.rounded_rectangle([(fx0, fy0), (fx1, fy1)], radius=16, outline=muted, width=3)
        rcx, rcy = (fx0 + fx1) // 2, (fy0 + fy1) // 2
        for rad in (60, 115, 170):
            if rcy - rad > fy0 - 10 and rcx - rad > fx0:
                draw.ellipse([(rcx - rad, rcy - rad), (rcx + rad, rcy + rad)], outline=accent, width=3)
        draw.ellipse([(rcx - 16, rcy - 16), (rcx + 16, rcy + 16)], fill=ok_col)
        _draw_centered_mixed_text(draw, rcx, fy1 + 18, "CENTER + ELEVATED = EVEN SIGNAL", fill=ok_col, latin_font=sm_lat, tamil_font=sm_ta)

    elif diagram_type == "ip_matrix":
        _draw_mixed_text(draw, (x0 + pad, y0 + 28), "DECODING IP RATING DIGITS", fill=accent, latin_font=lbl_lat, tamil_font=lbl_ta)
        cw = (w - pad * 3) // 2
        c1x = x0 + pad
        c2x = c1x + cw + pad
        cy0, cy1 = y0 + 100, y1 - 54
        draw.rounded_rectangle([(c1x, cy0), (c1x + cw, cy1)], radius=20, fill=track_col, outline=accent, width=2)
        draw.rounded_rectangle([(c2x, cy0), (c2x + cw, cy1)], radius=20, fill=track_col, outline=ok_col, width=2)
        big_lat, big_ta = _load_font_pair(None, 56, bold=True)
        _draw_centered_mixed_text(draw, c1x + cw / 2, cy0 + 26, "1st", fill=accent, latin_font=big_lat, tamil_font=big_ta)
        _draw_centered_mixed_text(draw, c1x + cw / 2, cy0 + 108, "DUST PROTECTION", fill=text_col, latin_font=lbl_lat, tamil_font=lbl_ta)
        _draw_centered_mixed_text(draw, c2x + cw / 2, cy0 + 26, "2nd", fill=ok_col, latin_font=big_lat, tamil_font=big_ta)
        _draw_centered_mixed_text(draw, c2x + cw / 2, cy0 + 108, "WATER PROTECTION", fill=text_col, latin_font=lbl_lat, tamil_font=lbl_ta)

    elif diagram_type in ("storage_bars", "review_bars", "comparison_bars"):
        title_txt = {
            "storage_bars": "WHERE SPACE HIDES",
            "review_bars": "SIGNAL VS NOISE",
            "comparison_bars": "LONG-TERM VALUE CHECK",
        }[diagram_type]
        bars = {
            "storage_bars": [("App Caches", 0.78, accent), ("Duplicates", 0.56, "#F59E0B"), ("Old Downloads", 0.42, ok_col)],
            "review_bars": [("Recurring Flaws", 0.85, warn_col), ("Long-Term Notes", 0.76, ok_col), ("One-Line Hype", 0.25, muted)],
            "comparison_bars": [("Daily Frequency", 0.88, ok_col), ("Easy Care/Spares", 0.74, accent), ("Flashy Extras", 0.28, "#F59E0B")],
        }[diagram_type]
        _draw_mixed_text(draw, (x0 + pad, y0 + 28), title_txt, fill=accent, latin_font=lbl_lat, tamil_font=lbl_ta)
        ry = y0 + 100
        for label, frac, col in bars:
            _draw_mixed_text(draw, (x0 + pad, ry), label, fill=text_col, latin_font=sm_lat, tamil_font=sm_ta)
            bx0, bx1 = x0 + pad, x1 - pad
            draw.rounded_rectangle([(bx0, ry + 34), (bx1, ry + 62)], radius=14, fill=track_col)
            draw.rounded_rectangle([(bx0, ry + 34), (bx0 + int((bx1 - bx0) * frac), ry + 62)], radius=14, fill=col)
            ry += 92

    elif diagram_type == "decision_flow":
        _draw_mixed_text(draw, (x0 + pad, y0 + 28), "SMART DECISION FLOW", fill=accent, latin_font=lbl_lat, tamil_font=lbl_ta)
        steps = ["1. DEFINE NEED", "2. PAUSE & COMPARE", "3. VERIFY SUPPORT"]
        sw = (w - pad * 2 - 48) // 3
        sy0, sy1 = y0 + 120, y1 - 80
        for idx, st in enumerate(steps):
            sx0 = x0 + pad + idx * (sw + 24)
            sx1 = sx0 + sw
            draw.rounded_rectangle([(sx0, sy0), (sx1, sy1)], radius=20, fill=track_col, outline=accent if idx != 2 else ok_col, width=3)
            _draw_centered_mixed_text(draw, (sx0 + sx1) / 2, (sy0 + sy1) / 2 - 14, st, fill=text_col, latin_font=sm_lat, tamil_font=sm_ta)
            if idx < 2:
                ax = sx1 + 4
                ay = (sy0 + sy1) // 2
                draw.line([(ax, ay), (ax + 16, ay)], fill=accent, width=4)
                draw.polygon([(ax + 16, ay - 7), (ax + 24, ay), (ax + 16, ay + 7)], fill=accent)

    else:
        # kitchen_flow / checklist_grid
        _draw_mixed_text(draw, (x0 + pad, y0 + 28), "QUICK ACTION CHECKLIST", fill=accent, latin_font=lbl_lat, tamil_font=lbl_ta)
        items = ["Keep Space Clear", "Avoid Overloading", "Check Care Label", "Save Digital Bill"]
        cell_w = (w - pad * 3) // 2
        cell_h = (h - 140) // 2
        for idx, item in enumerate(items):
            col_i = idx % 2
            row_i = idx // 2
            cx0 = x0 + pad + col_i * (cell_w + pad)
            cy0 = y0 + 96 + row_i * (cell_h + 18)
            draw.rounded_rectangle([(cx0, cy0), (cx0 + cell_w, cy0 + cell_h)], radius=18, fill=track_col, outline=accent, width=2)
            # Check dot
            draw.ellipse([(cx0 + 20, cy0 + cell_h // 2 - 14), (cx0 + 48, cy0 + cell_h // 2 + 14)], fill=ok_col)
            _draw_mixed_text(draw, (cx0 + 62, cy0 + cell_h // 2 - 14), item, fill=text_col, latin_font=sm_lat, tamil_font=sm_ta)


def _draw_watermark_and_footer(
    img: Image.Image,
    *,
    brand_name: str,
    instagram_handle: str,
    style: dict[str, str],
    slide_index: int,
    total_slides: int,
    over_photo: bool = False,
) -> None:
    w, h = img.size
    draw = ImageDraw.Draw(img)
    wm_lat, wm_ta = _load_font_pair(None, 24, bold=True)
    clean_handle = (instagram_handle or "ismaa_products24l7").lstrip("@")
    fg = "#FFFFFF" if over_photo else style["text"]
    acc = style["accent"]

    # Small clean ISMAA watermark top-left + slide counter top-right
    _draw_mixed_text(draw, (64, 52), brand_name.upper(), fill=fg, latin_font=wm_lat, tamil_font=wm_ta)
    counter = f"{slide_index:02d} / {total_slides:02d}"
    cw = _measure_mixed_width(draw, counter, wm_lat, wm_ta)
    _draw_mixed_text(draw, (w - 64 - cw, 52), counter, fill=fg, latin_font=wm_lat, tamil_font=wm_ta)

    # Bottom hairline footer
    foot_y = h - 78
    _draw_mixed_text(draw, (64, foot_y), f"@{clean_handle}", fill=fg, latin_font=wm_lat, tamil_font=wm_ta)
    swipe = "SWIPE ->" if slide_index < total_slides else "SAVE THIS"
    sw = _measure_mixed_width(draw, swipe, wm_lat, wm_ta)
    _draw_mixed_text(draw, (w - 64 - sw, foot_y), swipe, fill=acc, latin_font=wm_lat, tamil_font=wm_ta)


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
) -> dict[str, Any]:
    """Render one editorial 1080x1350 carousel slide using varied magazine layouts."""
    w, h = size
    style = _resolve_style(style_id or slide.get("design_style"))
    layout = str(slide.get("layout") or ("cover_hero_photo" if slide_index == 1 else "split_editorial"))
    heading = str(slide.get("heading") or "").strip()
    body = str(slide.get("body") or "").strip()
    subtitle = str(slide.get("subtitle_ta") or slide.get("subtitle_en") or "").strip()
    diagram_type = str(slide.get("diagram_type") or "checklist_grid")
    badge_label = category.replace("_", " ").upper()

    has_photo = bool(photo_path and Path(photo_path).exists())
    photo_img: Image.Image | None = None
    if has_photo:
        try:
            with Image.open(str(photo_path)) as raw:
                photo_img = raw.convert("RGB")
                photo_img = ImageEnhance.Contrast(photo_img).enhance(1.06)
                photo_img = ImageEnhance.Color(photo_img).enhance(1.08)
        except Exception:
            photo_img = None
            has_photo = False

    warnings: list[str] = []
    h_lat, h_ta = _load_font_pair(None, 64 if layout == "cover_hero_photo" else 52, bold=True)
    b_lat, b_ta = _load_font_pair(None, 36, bold=False)
    tag_lat, tag_ta = _load_font_pair(None, 24, bold=True)

    if layout == "cover_hero_photo":
        if photo_img:
            img = _cover_crop_resize(photo_img, w, h)
            img = _apply_gradient_scrim(img, top_alpha=130, bottom_alpha=240, color_rgb=(8, 12, 24))
            over_photo = True
            txt_col, sub_col = "#FFFFFF", "#E2E8F0"
        else:
            img = _draw_rich_backdrop((w, h), style, seed_idx=slide_index)
            _draw_topic_diagram(img, (64, 150, w - 64, 590), diagram_type, style)
            over_photo = False
            txt_col, sub_col = style["text"], style["muted"]

        draw = ImageDraw.Draw(img)
        pill_y = 665 if not photo_img else 680
        draw.rounded_rectangle([(64, pill_y), (64 + 340, pill_y + 46)], radius=23, fill=style["accent"])
        _draw_mixed_text(draw, (86, pill_y + 10), badge_label[:22], fill="#0B1120", latin_font=tag_lat, tamil_font=tag_ta)
        y = pill_y + 72
        lines, w1 = _wrap_text_tracked(draw, heading, w - 128, h_lat, h_ta, max_lines=4, label="cover_heading")
        warnings.extend(w1)
        for ln in lines:
            _draw_mixed_text(draw, (64, y), ln, fill=txt_col, latin_font=h_lat, tamil_font=h_ta)
            y += 78
        y += 18
        blines, w2 = _wrap_text_tracked(draw, body, w - 128, b_lat, b_ta, max_lines=3, label="cover_hook")
        warnings.extend(w2)
        for ln in blines:
            _draw_mixed_text(draw, (64, y), ln, fill=sub_col, latin_font=b_lat, tamil_font=b_ta)
            y += 50
        _draw_watermark_and_footer(
            img, brand_name=brand_name, instagram_handle=instagram_handle,
            style=style, slide_index=slide_index, total_slides=total_slides, over_photo=over_photo,
        )

    elif layout == "full_photo_tip" and photo_img:
        img = _cover_crop_resize(photo_img, w, h)
        img = _apply_gradient_scrim(img, top_alpha=115, bottom_alpha=245, color_rgb=(6, 10, 20))
        draw = ImageDraw.Draw(img)
        panel_y = h - 570
        draw.rounded_rectangle([(48, panel_y), (w - 48, h - 118)], radius=30, fill=(11, 17, 32))
        num_txt = f"TIP {max(1, slide_index - 1):02d}"
        draw.rounded_rectangle([(84, panel_y + 38), (220, panel_y + 82)], radius=22, fill=style["accent"])
        _draw_mixed_text(draw, (108, panel_y + 47), num_txt, fill="#0B1120", latin_font=tag_lat, tamil_font=tag_ta)
        y = panel_y + 112
        lines, w1 = _wrap_text_tracked(draw, heading, w - 168, h_lat, h_ta, max_lines=2, label="tip_heading")
        warnings.extend(w1)
        for ln in lines:
            _draw_mixed_text(draw, (84, y), ln, fill="#FFFFFF", latin_font=h_lat, tamil_font=h_ta)
            y += 66
        y += 14
        blines, w2 = _wrap_text_tracked(draw, body, w - 168, b_lat, b_ta, max_lines=4, label="tip_body")
        warnings.extend(w2)
        for ln in blines:
            _draw_mixed_text(draw, (84, y), ln, fill="#E2E8F0", latin_font=b_lat, tamil_font=b_ta)
            y += 48
        _draw_watermark_and_footer(
            img, brand_name=brand_name, instagram_handle=instagram_handle,
            style=style, slide_index=slide_index, total_slides=total_slides, over_photo=True,
        )

    elif layout == "comparison_card":
        img = _draw_rich_backdrop((w, h), style, seed_idx=slide_index)
        draw = ImageDraw.Draw(img)
        if photo_img:
            hero = _cover_crop_resize(photo_img, w - 128, 340)
            img.paste(hero, (64, 132))
            top_y = 510
        else:
            top_y = 160
        lines, w1 = _wrap_text_tracked(draw, heading, w - 128, h_lat, h_ta, max_lines=2, label="cmp_heading")
        warnings.extend(w1)
        y = top_y
        for ln in lines:
            _draw_mixed_text(draw, (64, y), ln, fill=style["text"], latin_font=h_lat, tamil_font=h_ta)
            y += 64
        avoid_txt = str(slide.get("comparison_avoid") or "Rushing without checking basics")
        do_txt = str(slide.get("comparison_do") or body)
        cy = y + 28
        cw = (w - 156) // 2
        draw.rounded_rectangle([(64, cy), (64 + cw, cy + 360)], radius=24, fill="#2A1215", outline="#FB7185", width=3)
        draw.rounded_rectangle([(92 + cw, cy), (w - 64, cy + 360)], radius=24, fill="#0B2922", outline="#34D399", width=3)
        _draw_mixed_text(draw, (96, cy + 32), "AVOID THIS", fill="#FB7185", latin_font=tag_lat, tamil_font=tag_ta)
        _draw_mixed_text(draw, (124 + cw, cy + 32), "DO THIS INSTEAD", fill="#34D399", latin_font=tag_lat, tamil_font=tag_ta)
        ay = cy + 92
        for ln in _wrap_text_tracked(draw, avoid_txt, cw - 64, b_lat, b_ta, max_lines=4, label="avoid")[0]:
            _draw_mixed_text(draw, (96, ay), ln, fill="#FFE4E6", latin_font=b_lat, tamil_font=b_ta)
            ay += 48
        dy = cy + 92
        for ln in _wrap_text_tracked(draw, do_txt, cw - 64, b_lat, b_ta, max_lines=4, label="do")[0]:
            _draw_mixed_text(draw, (124 + cw, dy), ln, fill="#ECFDF5", latin_font=b_lat, tamil_font=b_ta)
            dy += 48
        _draw_watermark_and_footer(
            img, brand_name=brand_name, instagram_handle=instagram_handle,
            style=style, slide_index=slide_index, total_slides=total_slides, over_photo=False,
        )

    elif layout == "diagram_visual":
        img = _draw_rich_backdrop((w, h), style, seed_idx=slide_index)
        draw = ImageDraw.Draw(img)
        _draw_mixed_text(draw, (64, 140), f"VISUAL GUIDE · {badge_label[:18]}", fill=style["accent"], latin_font=tag_lat, tamil_font=tag_ta)
        y = 190
        lines, w1 = _wrap_text_tracked(draw, heading, w - 128, h_lat, h_ta, max_lines=2, label="diag_heading")
        warnings.extend(w1)
        for ln in lines:
            _draw_mixed_text(draw, (64, y), ln, fill=style["text"], latin_font=h_lat, tamil_font=h_ta)
            y += 66
        _draw_topic_diagram(img, (64, y + 32, w - 64, y + 480), diagram_type, style)
        by = y + 528
        blines, w2 = _wrap_text_tracked(draw, body, w - 128, b_lat, b_ta, max_lines=4, label="diag_body")
        warnings.extend(w2)
        for ln in blines:
            _draw_mixed_text(draw, (64, by), ln, fill=style["muted"], latin_font=b_lat, tamil_font=b_ta)
            by += 48
        _draw_watermark_and_footer(
            img, brand_name=brand_name, instagram_handle=instagram_handle,
            style=style, slide_index=slide_index, total_slides=total_slides, over_photo=False,
        )

    elif layout == "summary_cta":
        img = _draw_rich_backdrop((w, h), style, seed_idx=slide_index)
        if photo_img:
            top_strip = _cover_crop_resize(photo_img, w, 460)
            top_strip = _apply_gradient_scrim(top_strip, top_alpha=110, bottom_alpha=200, color_rgb=_hex_to_rgb(style["bg"]))
            img.paste(top_strip, (0, 0))
        draw = ImageDraw.Draw(img)
        card_y = 420 if photo_img else 240
        draw.rounded_rectangle([(64, card_y), (w - 64, h - 150)], radius=32, fill=style["surface"], outline=style["accent"], width=3)
        _draw_centered_mixed_text(draw, w / 2, card_y + 72, "QUICK RECAP", fill=style["accent"], latin_font=tag_lat, tamil_font=tag_ta)
        y = card_y + 132
        lines, w1 = _wrap_text_tracked(draw, heading, w - 200, h_lat, h_ta, max_lines=2, label="cta_heading")
        warnings.extend(w1)
        for ln in lines:
            _draw_centered_mixed_text(draw, w / 2, y, ln, fill=style["text"], latin_font=h_lat, tamil_font=h_ta)
            y += 66
        draw.rounded_rectangle([(w // 2 - 64, y + 12), (w // 2 + 64, y + 18)], radius=3, fill=style["accent"])
        y += 56
        blines, w2 = _wrap_text_tracked(draw, body, w - 200, b_lat, b_ta, max_lines=4, label="cta_body")
        warnings.extend(w2)
        for ln in blines:
            _draw_centered_mixed_text(draw, w / 2, y, ln, fill=style["muted"], latin_font=b_lat, tamil_font=b_ta)
            y += 50
        handle_box_y = h - 290
        draw.rounded_rectangle([(w // 2 - 220, handle_box_y), (w // 2 + 220, handle_box_y + 68)], radius=34, fill=style["accent"])
        _draw_centered_mixed_text(
            draw, w / 2, handle_box_y + 18,
            f"@{(instagram_handle or 'ismaa_products24l7').lstrip('@')}",
            fill="#0B1120", latin_font=tag_lat, tamil_font=tag_ta,
        )
        _draw_watermark_and_footer(
            img, brand_name=brand_name, instagram_handle=instagram_handle,
            style=style, slide_index=slide_index, total_slides=total_slides, over_photo=bool(photo_img),
        )

    else:
        # split_editorial / checklist_card: crisp top photo + editorial lower panel
        img = Image.new("RGB", (w, h), _hex_to_rgb(style["bg"]))
        photo_h = int(h * 0.52)
        if photo_img:
            top_img = _cover_crop_resize(photo_img, w, photo_h)
            img.paste(top_img, (0, 0))
            over_top = True
        else:
            top_panel = _draw_rich_backdrop((w, photo_h), style, seed_idx=slide_index)
            _draw_topic_diagram(top_panel, (64, 130, w - 64, photo_h - 32), diagram_type, style)
            img.paste(top_panel, (0, 0))
            over_top = False
        draw = ImageDraw.Draw(img)
        # Clean diagonal/accent rule between photo and editorial copy
        draw.rectangle([(0, photo_h), (w, photo_h + 10)], fill=style["accent"])
        badge_y = photo_h + 48
        num_label = f"CHECKLIST #{max(1, slide_index - 1)}" if layout == "checklist_card" else f"KEY POINT {max(1, slide_index - 1):02d}"
        _draw_mixed_text(draw, (64, badge_y), num_label, fill=style["accent"], latin_font=tag_lat, tamil_font=tag_ta)
        y = badge_y + 52
        lines, w1 = _wrap_text_tracked(draw, heading, w - 128, h_lat, h_ta, max_lines=2, label="split_heading")
        warnings.extend(w1)
        for ln in lines:
            _draw_mixed_text(draw, (64, y), ln, fill=style["text"], latin_font=h_lat, tamil_font=h_ta)
            y += 66
        y += 16
        blines, w2 = _wrap_text_tracked(draw, body, w - 128, b_lat, b_ta, max_lines=4, label="split_body")
        warnings.extend(w2)
        for ln in blines:
            _draw_mixed_text(draw, (64, y), ln, fill=style["muted"], latin_font=b_lat, tamil_font=b_ta)
            y += 48
        if subtitle:
            sub_lat, sub_ta = _load_font_pair(None, 28, bold=False)
            _draw_mixed_text(draw, (64, h - 148), subtitle[:64], fill=style["accent"], latin_font=sub_lat, tamil_font=sub_ta)
        _draw_watermark_and_footer(
            img, brand_name=brand_name, instagram_handle=instagram_handle,
            style=style, slide_index=slide_index, total_slides=total_slides, over_photo=over_top,
        )

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(str(out), format="JPEG", quality=92, optimize=True)
    return {
        "path": str(out),
        "format": "jpeg",
        "width": w,
        "height": h,
        "layout": layout,
        "style_id": style["id"],
        "has_photo": has_photo,
        "clipping_warnings": warnings,
        "bytes": out.stat().st_size,
    }


def render_organic_carousel_v2(
    *,
    slides: list[dict[str, Any]],
    output_dir: str | Path,
    category: str = "smartphone_tips",
    topic_key: str = "general",
    language: str = "en",
    style_id: str | None = None,
    brand_name: str = "ISMAA",
    instagram_handle: str = "ismaa_products24l7",
    workspace_authorized_assets: list[dict[str, Any]] | None = None,
    recent_asset_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Source relevant photography and render a full 1080x1350 editorial Carousel V2 + quality report."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="org_car_media_") as mdir:
        visuals = resolve_scene_visuals(
            scenes=slides,
            category=category,
            topic_key=topic_key,
            prefer_video=False,
            dest_dir=Path(mdir),
            workspace_authorized_assets=workspace_authorized_assets,
            used_asset_ids=recent_asset_ids,
            download=True,
        )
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
    )
    return {
        "slides": results,
        "visuals": {
            "counts": visuals["counts"],
            "attributions": visuals["attributions"],
            "used_asset_ids": visuals["used_asset_ids"],
            "provider_status": visuals["provider_status"],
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
    """Generate 1080x1920 ASS captions strictly inside Instagram Reels UI safe zones."""
    primary_style = "Tamil" if language == "ta" else "Latin"
    max_chars = 26 if language == "ta" else 32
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
        f"Style: Tamil,Noto Sans Tamil,46,&H00FFFFFF,&H0038BDF8,&HA6060D1A,&HA6060D1A,"
        f"1,0,0,0,100,100,0,0,3,12,0,2,{REEL_SAFE_LEFT},{REEL_SAFE_RIGHT},{REEL_SAFE_BOTTOM},1\n"
        f"Style: Latin,Noto Sans,52,&H00FFFFFF,&H0038BDF8,&HA6060D1A,&HA6060D1A,"
        f"1,0,0,0,100,100,0,0,3,12,0,2,{REEL_SAFE_LEFT},{REEL_SAFE_RIGHT},{REEL_SAFE_BOTTOM},1\n"
        f"Style: Watermark,Noto Sans,24,&H40FFFFFF,&H00FFFFFF,&H80000000,&H00000000,"
        f"1,0,0,0,100,100,2,0,1,2,0,7,{REEL_SAFE_LEFT},{REEL_SAFE_RIGHT},{REEL_SAFE_TOP},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events: list[str] = []
    if cues:
        end_total = cues[-1][1]
        events.append(
            f"Dialogue: 1,0:00:00.00,{_fmt_ass_time(end_total)},Watermark,,0,0,0,,{brand_name.upper()}"
        )
    for start, end, text in cues:
        safe = (text or "").replace("{", "").replace("}", "").replace("\n", " ").strip()
        if not safe:
            continue
        lines = _wrap_caption_lines(safe, max_chars_per_line=max_chars)
        body = "\\N".join(_format_ass_mixed_line(ln, primary_style) for ln in lines)
        # Subtle fade-in/out pop animation
        events.append(
            f"Dialogue: 0,{_fmt_ass_time(start)},{_fmt_ass_time(end)},{primary_style},,0,0,0,,{{\\fad(120,100)}}{body}"
        )
    return header + "\n".join(events) + "\n"


def _render_reel_fallback_frame(
    *,
    slide: dict[str, Any],
    output_path: Path,
    category: str,
    style: dict[str, str],
    scene_index: int,
    total_scenes: int,
    brand_name: str,
) -> dict[str, Any]:
    """Render a crisp, high-contrast 1080x1920 vertical scene frame for Ken Burns motion when stock footage is absent."""
    w, h = 1080, 1920
    img = _draw_rich_backdrop((w, h), style, seed_idx=scene_index)
    draw = ImageDraw.Draw(img)
    diagram_type = str(slide.get("diagram_type") or "checklist_grid")
    heading = str(slide.get("heading") or "").strip()
    is_hook = scene_index == 1

    # Position visual centerpiece comfortably in Reels safe zone (y=260..1180)
    if is_hook:
        tag_lat, tag_ta = _load_font_pair(None, 28, bold=True)
        h_lat, h_ta = _load_font_pair(None, 72, bold=True)
        badge = category.replace("_", " ").upper()
        draw.rounded_rectangle([(REEL_SAFE_LEFT, 320), (REEL_SAFE_LEFT + 380, 376)], radius=28, fill=style["accent"])
        _draw_mixed_text(draw, (REEL_SAFE_LEFT + 28, 331), badge[:22], fill="#0B1120", latin_font=tag_lat, tamil_font=tag_ta)
        lines, warns = _wrap_text_tracked(draw, heading, w - REEL_SAFE_LEFT - REEL_SAFE_RIGHT, h_lat, h_ta, max_lines=4, label="reel_hook")
        y = 430
        for ln in lines:
            _draw_mixed_text(draw, (REEL_SAFE_LEFT, y), ln, fill=style["text"], latin_font=h_lat, tamil_font=h_ta)
            y += 92
        _draw_topic_diagram(img, (REEL_SAFE_LEFT, 860, w - REEL_SAFE_RIGHT, 1300), diagram_type, style)
    else:
        _draw_topic_diagram(img, (REEL_SAFE_LEFT, 300, w - REEL_SAFE_RIGHT, 780), diagram_type, style)
        tag_lat, tag_ta = _load_font_pair(None, 26, bold=True)
        h_lat, h_ta = _load_font_pair(None, 58, bold=True)
        _draw_mixed_text(draw, (REEL_SAFE_LEFT, 830), f"POINT {scene_index - 1:02d}", fill=style["accent"], latin_font=tag_lat, tamil_font=tag_ta)
        lines, warns = _wrap_text_tracked(draw, heading, w - REEL_SAFE_LEFT - REEL_SAFE_RIGHT, h_lat, h_ta, max_lines=3, label=f"reel_s{scene_index}")
        y = 885
        for ln in lines:
            _draw_mixed_text(draw, (REEL_SAFE_LEFT, y), ln, fill=style["text"], latin_font=h_lat, tamil_font=h_ta)
            y += 74

    # Progress dots inside top safe margin
    dot_y = 240
    for i in range(1, total_scenes + 1):
        dx = REEL_SAFE_LEFT + (i - 1) * 56
        col = style["accent"] if i <= scene_index else "#334155"
        draw.rounded_rectangle([(dx, dot_y), (dx + 42, dot_y + 8)], radius=4, fill=col)

    img.convert("RGB").save(str(output_path), format="JPEG", quality=92)
    return {"clipping_warnings": warns}


def _build_scene_clip(
    *,
    ffmpeg_bin: str,
    visual: dict[str, Any],
    fallback_image: Path | None,
    output_mp4: Path,
    duration: float,
    scene_index: int,
) -> None:
    """Encode a single normalized 1080x1920 30fps scene clip with real footage OR smooth Ken Burns motion."""
    dur = max(2.0, min(6.0, float(duration)))
    frames = max(60, int(round(dur * 30)))
    local_path = visual.get("local_path")

    if local_path and visual.get("kind") == "video" and Path(local_path).exists():
        # Real vertical video clip: trim/loop, scale-crop to 1080x1920, subtle grade + contrast scrim
        vf = (
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,fps=30,"
            "eq=contrast=1.05:saturation=1.08:brightness=-0.04,"
            "format=yuv420p"
        )
        cmd = [
            ffmpeg_bin, "-y",
            "-stream_loop", "-1",
            "-i", str(local_path),
            "-t", f"{dur:.3f}",
            "-an",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-r", "30", "-pix_fmt", "yuv420p",
            str(output_mp4),
        ]
    else:
        src_img = Path(local_path) if (local_path and Path(local_path).exists()) else fallback_image
        if src_img is None or not src_img.exists():
            raise RuntimeError(f"Scene {scene_index} missing image source.")
        # Alternate smooth camera motion directions so consecutive cuts feel dynamic & never static
        mode = scene_index % 4
        if mode == 1:
            zp = f"z='min(zoom+0.0014,1.18)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        elif mode == 2:
            zp = f"z='if(lte(zoom,1.0),1.16,max(1.0,zoom-0.0013))':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        elif mode == 3:
            zp = f"z='1.12':x='(iw-iw/zoom)*(on/{frames})':y='ih/2-(ih/zoom/2)'"
        else:
            zp = f"z='1.12':x='(iw-iw/zoom)*(1-on/{frames})':y='(ih-ih/zoom)*(on/{frames})'"
        vf = (
            "scale=1280:2276:force_original_aspect_ratio=increase,"
            "crop=1280:2276,"
            f"zoompan={zp}:d={frames}:s=1080x1920:fps=30,"
            "eq=contrast=1.04:saturation=1.06,"
            "format=yuv420p"
        )
        cmd = [
            ffmpeg_bin, "-y",
            "-loop", "1",
            "-i", str(src_img),
            "-t", f"{dur:.3f}",
            "-an",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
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
    """Join clips with smooth FFmpeg `xfade` crossfades (with clean concat fallback)."""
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
    transitions = ("fade", "slideleft", "smoothleft", "fadeblack")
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
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-pix_fmt", "yuv420p", "-r", "30",
        str(output_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode == 0 and output_mp4.exists():
        return round(sum(durations) - trans * (len(clip_paths) - 1), 2)

    # Fallback: concat demuxer if xfade isn't supported
    list_file = output_mp4.parent / "concat_scenes.txt"
    list_file.write_text("\n".join(f"file '{p}'" for p in clip_paths), encoding="utf-8")
    fb_cmd = [
        ffmpeg_bin, "-y",
        "-f", "concat", "-safe", "0",
        "-i", str(list_file),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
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
    language: str = "en",
    style_id: str | None = None,
    brand_name: str = "ISMAA",
    instagram_handle: str = "ismaa_products24l7",
    hook_text: str = "",
    cta_text: str = "",
    workspace_authorized_assets: list[dict[str, Any]] | None = None,
    recent_asset_ids: set[str] | None = None,
    last_used_track_id: str | None = None,
    voice_name: str | None = None,
    tts_provider: str | None = None,
    custom_music_path: str | Path | None = None,
) -> dict[str, Any]:
    """Render a professional 1080x1920 H.264/AAC 30fps Organic V2 Reel with motion, voiceover, music ducking & validation."""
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
    clipping_warnings: list[str] = []
    raqm_ok = check_raqm_support()

    with tempfile.TemporaryDirectory(prefix="organic_reel_v2_") as tmp_dir:
        tmp = Path(tmp_dir)

        # 1. Source relevant vertical video clips / photos per scene (with original illustration fallback)
        visuals = resolve_scene_visuals(
            scenes=clean_slides,
            category=category,
            topic_key=topic_key,
            prefer_video=True,
            dest_dir=tmp / "stock",
            workspace_authorized_assets=workspace_authorized_assets,
            used_asset_ids=recent_asset_ids,
            download=True,
        )

        # 2. Synthesize natural Tamil/English narration + auto-ducked royalty-free background music
        tts_info = synthesize_organic_narration(
            script=full_script,
            language=language,
            output_path=tmp / "narration.mp3",
            voice_name=voice_name,
            provider=tts_provider,
        )
        narr_duration = float(tts_info["duration_seconds"])
        # Keep target Reel comfortably inside 15-30s
        total_duration = max(15.0, min(30.0, narr_duration + 0.6))

        mix_info = mix_narration_with_background_music(
            narration_path=tts_info["output_path"],
            output_path=tmp / "mixed_audio.m4a",
            category=category,
            duration_seconds=total_duration,
            last_used_track_id=last_used_track_id,
            custom_music_path=custom_music_path,
        )

        # 3. Compute synced per-scene durations (2-4s brisk cuts proportional to narration lines)
        weights = [max(4, len(ln)) for ln in per_scene_lines]
        w_sum = float(sum(weights) or 1)
        trans_dur = 0.35
        raw_total = total_duration + trans_dur * max(0, len(clean_slides) - 1)
        durations: list[float] = [
            round(max(2.2, min(5.2, (w / w_sum) * raw_total)), 2)
            for w in weights
        ]

        # Build caption cues strictly aligned to scene windows
        cues: list[tuple[float, float, str]] = []
        cursor = 0.0
        for idx, (line, d) in enumerate(zip(per_scene_lines, durations)):
            end_t = min(total_duration, cursor + max(1.0, d - (trans_dur if idx < len(durations) - 1 else 0.0)))
            if end_t > cursor:
                cues.append((round(cursor, 2), round(end_t, 2), line))
            cursor = max(0.0, cursor + d - trans_dur)

        # 4. Render individual scene clips (real video OR Ken Burns photo OR animated vector diagram)
        clip_paths: list[Path] = []
        for idx, (slide, vis, dur) in enumerate(zip(clean_slides, visuals["scenes"], durations), start=1):
            fb_frame = tmp / f"fb_{idx:02d}.jpg"
            fb_meta = _render_reel_fallback_frame(
                slide=slide,
                output_path=fb_frame,
                category=category,
                style=style,
                scene_index=idx,
                total_scenes=len(clean_slides),
                brand_name=brand_name,
            )
            clipping_warnings.extend(fb_meta.get("clipping_warnings") or [])
            clip_mp4 = tmp / f"scene_{idx:02d}.mp4"
            _build_scene_clip(
                ffmpeg_bin=ffmpeg,
                visual=vis,
                fallback_image=fb_frame,
                output_mp4=clip_mp4,
                duration=dur,
                scene_index=idx,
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

        # 5. Burn safe-zone ASS captions + ISMAA watermark + mux ducked AAC audio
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
            "-i", str(mix_info["output_path"]),
            "-vf", sub_filter,
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-t", f"{total_duration:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            "-movflags", "+faststart",
            str(out),
        ]
        proc = subprocess.run(mux_cmd, capture_output=True, text=True, timeout=180)
        if proc.returncode != 0 or not out.exists():
            raise RuntimeError(f"FFmpeg final Reel V2 mux failed: {(proc.stderr or '')[-360:]}")

    # 6. Real evidence-based quality validation (codec, silence, motion, rights, shaping)
    quality = validate_rendered_reel_quality(
        out,
        language=language,
        visual_meta=visuals,
        recent_asset_ids=recent_asset_ids,
        clipping_warnings=clipping_warnings,
        raqm_enabled=raqm_ok,
        script_text=full_script,
        require_audible_audio=True,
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
            "counts": visuals["counts"],
            "attributions": visuals["attributions"],
            "used_asset_ids": visuals["used_asset_ids"],
            "provider_status": visuals["provider_status"],
            "errors": visuals["errors"],
        },
        "quality": quality,
    }
