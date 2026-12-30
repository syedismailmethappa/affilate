"""Promotional image renderer (1080x1080, 1080x1350, 1080x1920) with RAQM/HarfBuzz Tamil shaping,
responsive word-wrapping, safe margins, brand kit colors, watermark, and media-rights enforcement.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageDraw, ImageFont, features

SIZES: dict[str, tuple[int, int]] = {
    "1080x1080": (1080, 1080),
    "1080x1350": (1080, 1350),
    "1080x1920": (1080, 1920),
}

PRESET_PALETTES = {
    "featured_product": ("#060D1A", "#2563EB", "FEATURED PRODUCT"),
    "electronics_spotlight": ("#071022", "#2563EB", "ELECTRONICS SPOTLIGHT"),
    "budget_pick": ("#081421", "#10B981", "PRODUCT PICK"),
    "fashion_promotion": ("#0F1020", "#8B5CF6", "STYLE SPOTLIGHT"),
    "new_arrival": ("#06131E", "#10B981", "CATALOG LISTING"),
    "product_comparison": ("#0A1120", "#38BDF8", "SPEC OVERVIEW"),
    "deal_of_the_day": ("#060D1A", "#F59E0B", "VERIFIED OFFER"),
}

_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_REPO_FONTS_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "fonts"


def check_raqm_support() -> bool:
    """Verify HarfBuzz/FriBidi/RAQM text shaping availability for Tamil rendering."""
    return bool(features.check("raqm"))


def _safe_hex(color: str | None, fallback: str) -> str:
    if color and _HEX_RE.match(color.strip()):
        return color.strip()
    return fallback


def _contains_tamil(text: str) -> bool:
    return any(0x0B80 <= ord(ch) <= 0x0BFF for ch in (text or ""))


def _load_font(
    font_path: str | None,
    size: int,
    *,
    bold: bool = True,
    prefer_tamil: bool = False,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    ta_candidates = [
        str(_REPO_FONTS_DIR / ("NotoSansTamil-Bold.ttf" if bold else "NotoSansTamil-Regular.ttf")),
        "/usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf" if bold else "/usr/share/fonts/truetype/noto/NotoSansTamil-Regular.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansTamil-Bold.otf" if bold else "/usr/share/fonts/opentype/noto/NotoSansTamil-Regular.otf",
        "/usr/share/fonts/truetype/noto/NotoSansTamil-Regular.ttf",
    ]
    latin_candidates = [
        str(_REPO_FONTS_DIR / ("NotoSans-Bold.ttf" if bold else "NotoSans-Regular.ttf")),
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    ordered = ([font_path] if font_path else []) + (
        ta_candidates + latin_candidates if prefer_tamil else latin_candidates + ta_candidates
    )
    for path in ordered:
        if path and Path(path).exists():
            try:
                layout_engine = ImageFont.Layout.RAQM if check_raqm_support() else ImageFont.Layout.BASIC
                return ImageFont.truetype(path, size=size, layout_engine=layout_engine)
            except Exception:
                try:
                    return ImageFont.truetype(path, size=size)
                except Exception:
                    continue
    return ImageFont.load_default()


def _measure_width(draw: ImageDraw.ImageDraw, text: str, font) -> float:
    try:
        return float(draw.textlength(text, font=font))
    except Exception:
        bbox = draw.textbbox((0, 0), text, font=font)
        return float(bbox[2] - bbox[0])


def wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font,
    max_width: int,
    max_lines: int = 3,
) -> list[str]:
    """Wrap English and Tamil text cleanly inside max_width without clipping."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []

    words = cleaned.split(" ")
    lines: list[str] = []
    current = ""

    for word in words:
        candidate = word if not current else f"{current} {word}"
        if _measure_width(draw, candidate, font) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
                if len(lines) >= max_lines:
                    break
            # Handle single word longer than max_width by character-splitting safely
            if _measure_width(draw, word, font) > max_width:
                chunk = ""
                for ch in word:
                    test = chunk + ch
                    if _measure_width(draw, test, font) <= max_width:
                        chunk = test
                    else:
                        if chunk:
                            lines.append(chunk)
                        chunk = ch
                        if len(lines) >= max_lines:
                            break
                current = chunk
            else:
                current = word

    if current and len(lines) < max_lines:
        lines.append(current)

    # Append ellipsis only if text actually exceeded max_lines
    joined_len = len(" ".join(lines))
    if len(cleaned) > joined_len + 1 and lines:
        last = lines[-1].rstrip(" .,-")
        while last and _measure_width(draw, f"{last}…", font) > max_width:
            last = last[:-1].rstrip()
        lines[-1] = f"{last}…" if last else "…"
    return lines


def render_promotional_graphic(
    *,
    output_path: str | Path,
    format_type: str,
    preset_key: str,
    product_title: str,
    merchant: str,
    price_text: str,
    disclosure: str,
    has_media_rights: bool,
    block_without_rights: bool = False,
    product_image_path: str | Path | None = None,
    font_path: str | None = None,
    brand_name: str = "AffiliatePilot AI",
    brand_primary_color: str | None = None,
    brand_secondary_color: str | None = None,
    brand_bg_color: str | None = None,
    specs: Iterable[str] | None = None,
    is_verified_deal: bool = False,
    language: str = "en",
) -> dict:
    """Render an original promotional graphic enforcing media rights, safe margins, and price validity."""
    if not has_media_rights and block_without_rights:
        raise PermissionError("Media rights unavailable and workspace policy blocks text-only fallback.")

    if format_type not in SIZES:
        raise ValueError(f"Unsupported graphic format: {format_type}")

    width, height = SIZES[format_type]
    default_bg, default_accent, default_label = PRESET_PALETTES.get(
        preset_key, PRESET_PALETTES["featured_product"]
    )
    # Never render a deal label unless a deal is actually verified.
    header_label = default_label
    if preset_key == "deal_of_the_day" and not is_verified_deal:
        header_label = "FEATURED PRODUCT"

    bg_hex = _safe_hex(brand_bg_color, default_bg)
    accent_hex = _safe_hex(brand_primary_color, default_accent)
    secondary_hex = _safe_hex(brand_secondary_color, "#10B981")

    prefer_tamil = language == "ta" or _contains_tamil(product_title) or _contains_tamil(disclosure)

    canvas = Image.new("RGB", (width, height), bg_hex)
    draw = ImageDraw.Draw(canvas)

    margin = 72
    content_width = width - (margin * 2)

    # Top accent stripe
    draw.rectangle([0, 0, width, 16], fill=accent_hex)

    # Header bar: neutral preset label + brand watermark
    label_font = _load_font(font_path, 26, bold=True, prefer_tamil=False)
    watermark_font = _load_font(font_path, 24, bold=True, prefer_tamil=False)
    draw.text((margin, 44), header_label, fill=accent_hex, font=label_font)
    wm_text = (brand_name or "AffiliatePilot AI").strip()[:32]
    wm_w = _measure_width(draw, wm_text, watermark_font)
    draw.text((width - margin - wm_w, 45), wm_text, fill="#94A3B8", font=watermark_font)

    # Visual frame (authorized product image or honest text-only layout)
    is_tall = height >= 1350
    is_vertical = height >= 1920
    photo_top = 104
    photo_height = int(height * (0.40 if is_vertical else 0.41 if is_tall else 0.37))

    used_text_only = True
    if has_media_rights and product_image_path and Path(product_image_path).exists():
        try:
            with Image.open(product_image_path) as raw_img:
                img = raw_img.convert("RGB")
                # Fit cleanly inside frame with subtle border margin
                max_img_w = content_width - 24
                max_img_h = photo_height - 24
                img.thumbnail((max_img_w, max_img_h), Image.Resampling.LANCZOS)
                draw.rounded_rectangle(
                    [margin, photo_top, width - margin, photo_top + photo_height],
                    radius=22,
                    fill="#0F172A",
                    outline="#1E293B",
                    width=2,
                )
                x = margin + (content_width - img.width) // 2
                y = photo_top + (photo_height - img.height) // 2
                canvas.paste(img, (x, y))
                used_text_only = False
        except Exception:
            used_text_only = True

    if used_text_only:
        draw.rounded_rectangle(
            [margin, photo_top, width - margin, photo_top + photo_height],
            radius=22,
            fill="#0C1527",
            outline=accent_hex,
            width=3,
        )
        notice_font = _load_font(font_path, 30, bold=True, prefer_tamil=prefer_tamil)
        sub_font = _load_font(font_path, 24, bold=False, prefer_tamil=prefer_tamil)
        badge_line = "TEXT-ONLY SUMMARY" if language != "ta" else "உரை வடிவ விவரம்"
        sub_line = (
            "Authorized product photo unavailable"
            if language != "ta"
            else "அனுமதிக்கப்பட்ட தயாரிப்பு படம் இல்லை"
        )
        bw = _measure_width(draw, badge_line, notice_font)
        sw = _measure_width(draw, sub_line, sub_font)
        mid_y = photo_top + photo_height // 2
        draw.text((margin + (content_width - bw) / 2, mid_y - 34), badge_line, fill="#E2E8F0", font=notice_font)
        draw.text((margin + (content_width - sw) / 2, mid_y + 16), sub_line, fill="#94A3B8", font=sub_font)

    # Reserve footer band for wrapped affiliate disclosure so it never clips or overlaps
    disclosure_font = _load_font(font_path, 22, bold=False, prefer_tamil=_contains_tamil(disclosure))
    disclosure_lines = wrap_text(draw, disclosure, disclosure_font, content_width, max_lines=3)
    disc_line_h = 30
    disc_block_h = len(disclosure_lines) * disc_line_h
    footer_bottom_pad = 44
    disc_top_y = height - footer_bottom_pad - disc_block_h

    # Content area between photo bottom and disclosure separator
    cursor_y = photo_top + photo_height + 34
    meta_font = _load_font(font_path, 26, bold=True, prefer_tamil=_contains_tamil(merchant))
    draw.text((margin, cursor_y), (merchant or "").strip(), fill=accent_hex, font=meta_font)
    cursor_y += 40

    # Wrapped product title with dynamic sizing
    title_size = 44 if len(product_title or "") < 48 else 38
    title_font = _load_font(font_path, title_size, bold=True, prefer_tamil=_contains_tamil(product_title))
    title_lines = wrap_text(draw, product_title, title_font, content_width, max_lines=3 if is_tall else 2)
    title_line_h = int(title_size * 1.28)
    for line in title_lines:
        if cursor_y + title_line_h > disc_top_y - 96:
            break
        draw.text((margin, cursor_y), line, fill="#F8FAFC", font=title_font)
        cursor_y += title_line_h
    cursor_y += 16

    # Price or restricted label (e.g. "Check price on Amazon")
    is_restricted_price = "amazon" in (price_text or "").lower() and "check" in (price_text or "").lower()
    price_size = 38 if is_restricted_price else (56 if is_tall else 50)
    price_color = "#F59E0B" if is_restricted_price else secondary_hex
    price_font = _load_font(font_path, price_size, bold=True, prefer_tamil=_contains_tamil(price_text))
    price_lines = wrap_text(draw, price_text, price_font, content_width, max_lines=2)
    for line in price_lines:
        if cursor_y + int(price_size * 1.25) > disc_top_y - 28:
            break
        draw.text((margin, cursor_y), line, fill=price_color, font=price_font)
        cursor_y += int(price_size * 1.22)

    # Optional verified specs block (for tall/vertical layouts with spare room)
    spec_items = [s.strip() for s in (specs or []) if s and s.strip()]
    if spec_items and is_tall and cursor_y < disc_top_y - 72:
        cursor_y += 18
        spec_font = _load_font(font_path, 26, bold=False, prefer_tamil=prefer_tamil)
        for item in spec_items[:4]:
            wrapped = wrap_text(draw, f"• {item}", spec_font, content_width, max_lines=2)
            for wl in wrapped:
                if cursor_y + 34 > disc_top_y - 28:
                    break
                draw.text((margin, cursor_y), wl, fill="#CBD5E1", font=spec_font)
                cursor_y += 34
            cursor_y += 6

    # Footer separator & wrapped affiliate disclosure
    draw.line([margin, disc_top_y - 16, width - margin, disc_top_y - 16], fill="#1E293B", width=2)
    y_disc = disc_top_y
    for line in disclosure_lines:
        draw.text((margin, y_disc), line, fill="#94A3B8", font=disclosure_font)
        y_disc += disc_line_h

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, format="PNG", optimize=True)
    return {
        "output_path": str(out),
        "width": width,
        "height": height,
        "used_text_only_fallback": used_text_only,
        "raqm_enabled": check_raqm_support(),
        "is_verified_deal": bool(is_verified_deal),
        "header_label": header_label,
    }
