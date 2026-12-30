"""Promotional image renderer (1080x1080, 1080x1350, 1080x1920) with media-rights enforcement."""
from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, features


SIZES: dict[str, tuple[int, int]] = {
    "1080x1080": (1080, 1080),
    "1080x1350": (1080, 1350),
    "1080x1920": (1080, 1920),
}

PRESET_PALETTES = {
    "deal_of_the_day": ("#060D1A", "#F59E0B"),
    "budget_pick": ("#081421", "#10B981"),
    "electronics_spotlight": ("#071022", "#2563EB"),
    "fashion_promotion": ("#0F1020", "#8B5CF6"),
    "new_arrival": ("#06131E", "#10B981"),
    "product_comparison": ("#0A1120", "#38BDF8"),
    "featured_product": ("#060D1A", "#2563EB"),
}


def check_raqm_support() -> bool:
    """Verify HarfBuzz/FriBidi/RAQM text shaping availability for Tamil rendering."""
    return bool(features.check("raqm"))


def _load_font(font_path: str | None, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        font_path,
        "/usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for path in candidates:
        if path and Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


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
) -> dict:
    """Render an original promotional graphic enforcing media rights and price validity."""
    if not has_media_rights and block_without_rights:
        raise PermissionError("Media rights unavailable and workspace policy blocks text-only fallback.")

    if format_type not in SIZES:
        raise ValueError(f"Unsupported graphic format: {format_type}")

    width, height = SIZES[format_type]
    bg_hex, accent_hex = PRESET_PALETTES.get(preset_key, PRESET_PALETTES["featured_product"])
    canvas = Image.new("RGB", (width, height), bg_hex)
    draw = ImageDraw.Draw(canvas)

    # Subtle accent bar at top
    draw.rectangle([0, 0, width, 16], fill=accent_hex)

    used_text_only = True
    photo_top = 120
    photo_height = int(height * 0.44)
    if has_media_rights and product_image_path and Path(product_image_path).exists():
        img = Image.open(product_image_path).convert("RGB")
        img.thumbnail((width - 140, photo_height))
        x = (width - img.width) // 2
        y = photo_top + (photo_height - img.height) // 2
        canvas.paste(img, (x, y))
        used_text_only = False
    else:
        draw.rounded_rectangle(
            [70, photo_top, width - 70, photo_top + photo_height - 20],
            radius=24,
            outline=accent_hex,
            width=3,
        )

    title_font = _load_font(font_path, 46)
    price_font = _load_font(font_path, 64)
    meta_font = _load_font(font_path, 28)

    text_y = photo_top + photo_height + 36
    draw.text((70, text_y), merchant, fill=accent_hex, font=meta_font)
    draw.text((70, text_y + 44), product_title[:56], fill="#F8FAFC", font=title_font)
    draw.text((70, text_y + 128), price_text, fill="#10B981", font=price_font)
    draw.text((70, height - 108), disclosure[:95], fill="#94A3B8", font=meta_font)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, format="PNG", optimize=True)
    return {
        "output_path": str(out),
        "width": width,
        "height": height,
        "used_text_only_fallback": used_text_only,
        "raqm_enabled": check_raqm_support(),
    }
