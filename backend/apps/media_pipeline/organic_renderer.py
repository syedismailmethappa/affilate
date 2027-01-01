"""Zero-cost Organic Creative Renderer (Pillow + FFmpeg).

Generates original educational Instagram graphics with zero paid APIs or stock scraping:
- Single Image: 1080x1350 RGB JPEG
- Carousel: 1080x1350 RGB JPEG slides (2-10 slides)
- Reel: 1080x1920 H.264/AAC MP4 (animated frames, EN/TA subtitles, silent AAC track, +faststart)

Reuses dual Tamil + English font shaping from apps.media_pipeline.image_renderer.
"""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any

from PIL import Image, ImageDraw

from .image_renderer import (
    _draw_centered_mixed_text,
    _draw_mixed_text,
    _hex_to_rgb,
    _load_font_pair,
    _measure_mixed_width,
)

# (bg_top, bg_bottom, accent, surface, label)
CATEGORY_THEMES: dict[str, tuple[str, str, str, str, str]] = {
    "smartphone_tips": ("#061124", "#0C2142", "#38BDF8", "#10233E", "SMARTPHONE TIPS"),
    "gadget_buying_guides": ("#091026", "#161B3A", "#818CF8", "#151D38", "BUYING GUIDE"),
    "home_kitchen_tips": ("#071A16", "#0D2D24", "#34D399", "#0E2922", "HOME & KITCHEN"),
    "shopping_mistakes": ("#1B0D12", "#2C1219", "#FB7185", "#28141B", "AVOID MISTAKES"),
    "money_saving_tips": ("#12160A", "#1E2610", "#A3E635", "#1A2210", "MONEY SAVING"),
    "tech_facts": ("#050E1F", "#0B1E38", "#22D3EE", "#0D2034", "TECH FACT"),
    "product_selection_guides": ("#100D1E", "#1C1636", "#A78BFA", "#181330", "SELECTION GUIDE"),
    "tamil_english_education": ("#171007", "#2B1D0B", "#FBBF24", "#24190B", "TAMIL + ENGLISH"),
}


def _vertical_gradient(size: tuple[int, int], top_hex: str, bot_hex: str) -> Image.Image:
    w, h = size
    r1, g1, b1 = _hex_to_rgb(top_hex)
    r2, g2, b2 = _hex_to_rgb(bot_hex)
    img = Image.new("RGB", (w, h), (r1, g1, b1))
    draw = ImageDraw.Draw(img)
    steps = min(h, 240)
    band_h = h / steps
    for i in range(steps):
        t = i / max(1, steps - 1)
        color = (
            int(r1 + (r2 - r1) * t),
            int(g1 + (g2 - g1) * t),
            int(b1 + (b2 - b1) * t),
        )
        y0 = int(i * band_h)
        y1 = int((i + 1) * band_h) + 1
        draw.rectangle([(0, y0), (w, y1)], fill=color)
    return img


def _wrap_mixed_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: float,
    latin_font,
    tamil_font,
    max_lines: int = 4,
) -> list[str]:
    words = (text or "").strip().split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for word in words[1:]:
        trial = f"{cur} {word}"
        if _measure_mixed_width(draw, trial, latin_font, tamil_font) <= max_width:
            cur = trial
        else:
            lines.append(cur)
            cur = word
            if len(lines) >= max_lines - 1:
                break
    lines.append(cur)
    return lines[:max_lines]


def _draw_original_icon(draw: ImageDraw.ImageDraw, cx: int, cy: int, radius: int, accent: str, category: str) -> None:
    """Draw simple original geometric badge icons (zero external assets)."""
    draw.ellipse([(cx - radius, cy - radius), (cx + radius, cy + radius)], outline=accent, width=4)
    inner = int(radius * 0.52)
    if category == "smartphone_tips":
        draw.rounded_rectangle([(cx - inner // 2 - 4, cy - inner), (cx + inner // 2 + 4, cy + inner)], radius=8, outline=accent, width=4)
        draw.ellipse([(cx - 4, cy + inner - 14), (cx + 4, cy + inner - 6)], fill=accent)
    elif category == "money_saving_tips":
        draw.ellipse([(cx - inner, cy - inner), (cx + inner, cy + inner)], outline=accent, width=4)
        draw.line([(cx - 10, cy - 8), (cx + 12, cy - 8)], fill=accent, width=4)
        draw.line([(cx - 10, cy), (cx + 10, cy)], fill=accent, width=4)
        draw.line([(cx - 4, cy - 10), (cx + 8, cy + 12)], fill=accent, width=4)
    elif category == "shopping_mistakes":
        draw.polygon([(cx, cy - inner), (cx + inner, cy + inner - 4), (cx - inner, cy + inner - 4)], outline=accent, width=4)
        draw.line([(cx, cy - inner // 2 + 6), (cx, cy + 8)], fill=accent, width=5)
        draw.ellipse([(cx - 3, cy + 14), (cx + 3, cy + 20)], fill=accent)
    elif category == "home_kitchen_tips":
        draw.polygon([(cx, cy - inner), (cx + inner, cy - 4), (cx - inner, cy - 4)], outline=accent, width=4)
        draw.rectangle([(cx - inner + 8, cy - 4), (cx + inner - 8, cy + inner)], outline=accent, width=4)
    else:
        # Clean star/sparkle check icon
        draw.line([(cx - inner, cy), (cx - 4, cy + inner // 2)], fill=accent, width=5)
        draw.line([(cx - 4, cy + inner // 2), (cx + inner, cy - inner // 2)], fill=accent, width=5)


def render_organic_slide_jpeg(
    *,
    slide: dict[str, Any],
    output_path: str | Path,
    size: tuple[int, int] = (1080, 1350),
    category: str = "smartphone_tips",
    brand_name: str = "ISMAA",
    instagram_handle: str = "ismaa_products24l7",
    slide_index: int = 1,
    total_slides: int = 1,
    progress_pct: float | None = None,
) -> dict[str, Any]:
    """Render a single original 1080x1350 or 1080x1920 RGB JPEG educational slide."""
    w, h = size
    bg_top, bg_bot, accent, surface, badge_label = CATEGORY_THEMES.get(
        category, CATEGORY_THEMES["smartphone_tips"]
    )
    img = _vertical_gradient((w, h), bg_top, bg_bot)
    draw = ImageDraw.Draw(img)

    # Subtle geometric decorative circles (original vector art)
    r_rgb = _hex_to_rgb(accent)
    ring_col = (min(255, r_rgb[0] // 4 + 14), min(255, r_rgb[1] // 4 + 18), min(255, r_rgb[2] // 4 + 28))
    draw.ellipse([(w - 280, -140), (w + 180, 320)], outline=ring_col, width=3)
    draw.ellipse([(-160, h - 340), (260, h + 80)], outline=ring_col, width=3)

    # Typography
    title_latin, title_ta = _load_font_pair(None, 58 if h <= 1350 else 64, bold=True)
    body_latin, body_ta = _load_font_pair(None, 36 if h <= 1350 else 40, bold=False)
    sub_latin, sub_ta = _load_font_pair(None, 28, bold=False)
    meta_latin, meta_ta = _load_font_pair(None, 26, bold=True)

    pad_x = 84
    top_y = 78 if h <= 1350 else 160

    # Brand header badge
    draw.rounded_rectangle([(pad_x, top_y), (pad_x + 340, top_y + 52)], radius=26, fill=surface, outline=accent, width=2)
    _draw_mixed_text(draw, (pad_x + 24, top_y + 11), badge_label, fill=accent, latin_font=meta_latin, tamil_font=meta_ta)

    # Slide counter
    counter_txt = f"{slide_index}/{total_slides}"
    cw = _measure_mixed_width(draw, counter_txt, meta_latin, meta_ta)
    _draw_mixed_text(draw, (w - pad_x - cw, top_y + 12), counter_txt, fill="#CBD5E1", latin_font=meta_latin, tamil_font=meta_ta)

    # Center card surface
    card_top = top_y + (110 if h <= 1350 else 170)
    card_bot = h - (210 if h <= 1350 else 300)
    draw.rounded_rectangle([(pad_x, card_top), (w - pad_x, card_bot)], radius=36, fill=surface, outline=ring_col, width=3)

    # Original category icon
    icon_cy = card_top + 110
    _draw_original_icon(draw, w // 2, icon_cy, 56, accent, category)

    heading = str(slide.get("heading") or "").strip()
    body = str(slide.get("body") or "").strip()
    subtitle = str(slide.get("subtitle_ta") or slide.get("subtitle_en") or "").strip()
    max_text_w = w - (pad_x * 2) - 112

    cur_y = icon_cy + 104
    for line in _wrap_mixed_text(draw, heading, max_text_w, title_latin, title_ta, max_lines=3):
        _draw_centered_mixed_text(draw, w / 2, cur_y, line, fill="#F8FAFC", latin_font=title_latin, tamil_font=title_ta)
        cur_y += 74 if h <= 1350 else 82

    # Accent divider
    cur_y += 18
    draw.rounded_rectangle([(w // 2 - 70, cur_y), (w // 2 + 70, cur_y + 6)], radius=3, fill=accent)
    cur_y += 46

    for line in _wrap_mixed_text(draw, body, max_text_w, body_latin, body_ta, max_lines=5):
        _draw_centered_mixed_text(draw, w / 2, cur_y, line, fill="#E2E8F0", latin_font=body_latin, tamil_font=body_ta)
        cur_y += 54 if h <= 1350 else 60

    if subtitle:
        sub_y = card_bot - 140
        draw.line([(pad_x + 70, sub_y - 24), (w - pad_x - 70, sub_y - 24)], fill=ring_col, width=2)
        for line in _wrap_mixed_text(draw, subtitle, max_text_w, sub_latin, sub_ta, max_lines=2):
            _draw_centered_mixed_text(draw, w / 2, sub_y, line, fill="#94A3B8", latin_font=sub_latin, tamil_font=sub_ta)
            sub_y += 38

    # Progress bar (for animated Reel frames)
    if progress_pct is not None:
        bar_y = card_bot + 42
        bar_w = w - (pad_x * 2)
        draw.rounded_rectangle([(pad_x, bar_y), (pad_x + bar_w, bar_y + 10)], radius=5, fill="#1E293B")
        fill_w = max(12, int(bar_w * max(0.0, min(1.0, progress_pct))))
        draw.rounded_rectangle([(pad_x, bar_y), (pad_x + fill_w, bar_y + 10)], radius=5, fill=accent)

    # Footer: ISMAA branding + Save & Follow handle
    foot_y = h - (128 if h <= 1350 else 185)
    handle_clean = (instagram_handle or "ismaa_products24l7").lstrip("@")
    _draw_mixed_text(draw, (pad_x, foot_y), f"{brand_name}  •  @{handle_clean}", fill="#F8FAFC", latin_font=meta_latin, tamil_font=meta_ta)
    cta_short = "SAVE & FOLLOW"
    cw2 = _measure_mixed_width(draw, cta_short, meta_latin, meta_ta)
    _draw_mixed_text(draw, (w - pad_x - cw2, foot_y), cta_short, fill=accent, latin_font=meta_latin, tamil_font=meta_ta)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(str(out), format="JPEG", quality=92, optimize=True)
    return {
        "path": str(out),
        "format": "jpeg",
        "width": w,
        "height": h,
        "bytes": out.stat().st_size,
    }


def render_organic_carousel_jpegs(
    *,
    slides: list[dict[str, Any]],
    output_dir: str | Path,
    category: str = "smartphone_tips",
    brand_name: str = "ISMAA",
    instagram_handle: str = "ismaa_products24l7",
) -> list[dict[str, Any]]:
    """Render 1080x1350 RGB JPEG slides for an Instagram Carousel."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    total = max(1, len(slides))
    results: list[dict[str, Any]] = []
    for idx, slide in enumerate(slides, start=1):
        res = render_organic_slide_jpeg(
            slide=slide,
            output_path=out_dir / f"slide_{idx:02d}.jpg",
            size=(1080, 1350),
            category=category,
            brand_name=brand_name,
            instagram_handle=instagram_handle,
            slide_index=idx,
            total_slides=total,
        )
        results.append(res)
    return results


def render_organic_reel_mp4(
    *,
    slides: list[dict[str, Any]],
    output_path: str | Path,
    category: str = "smartphone_tips",
    brand_name: str = "ISMAA",
    instagram_handle: str = "ismaa_products24l7",
    seconds_per_slide: float = 3.2,
) -> dict[str, Any]:
    """Render a 1080x1920 H.264/AAC MP4 Reel with animated progress bars & safe silent AAC audio."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not installed in this runtime; Reel rendering requires FFmpeg.")

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    total = max(1, len(slides))
    duration = round(total * max(2.0, float(seconds_per_slide)), 2)

    with tempfile.TemporaryDirectory(prefix="organic_reel_") as tmp_dir:
        tmp = Path(tmp_dir)
        concat_lines: list[str] = []
        for idx, slide in enumerate(slides, start=1):
            frame_path = tmp / f"frame_{idx:02d}.jpg"
            render_organic_slide_jpeg(
                slide=slide,
                output_path=frame_path,
                size=(1080, 1920),
                category=category,
                brand_name=brand_name,
                instagram_handle=instagram_handle,
                slide_index=idx,
                total_slides=total,
                progress_pct=idx / total,
            )
            concat_lines.append(f"file '{frame_path}'")
            concat_lines.append(f"duration {seconds_per_slide:.2f}")
        # FFmpeg concat demuxer requires repeating last image entry
        concat_lines.append(f"file '{tmp / f'frame_{total:02d}.jpg'}'")

        list_file = tmp / "slides.txt"
        list_file.write_text("\n".join(concat_lines), encoding="utf-8")

        cmd = [
            ffmpeg,
            "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", str(list_file),
            "-f", "lavfi",
            "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-t", f"{duration:.2f}",
            "-vf", "scale=1080:1920,format=yuv420p",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "23",
            "-r", "30",
            "-c:a", "aac",
            "-b:a", "96k",
            "-shortest",
            "-movflags", "+faststart",
            str(out),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if proc.returncode != 0 or not out.exists():
            tail = (proc.stderr or proc.stdout or "")[-400:]
            raise RuntimeError(f"FFmpeg organic Reel render failed: {tail}")

    return {
        "path": str(out),
        "format": "mp4",
        "width": 1080,
        "height": 1920,
        "duration_seconds": duration,
        "bytes": out.stat().st_size,
    }
