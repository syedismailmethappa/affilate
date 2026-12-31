"""Premium e-commerce promotional image & Reel storyboard renderer.

Supports 1080x1080, 1080x1350, and 1080x1920 PNG exports with:
- Dual Tamil + English run-segmented font fallback (zero tofu/square glyphs in mixed disclosures)
- HarfBuzz/FriBidi/RAQM complex script shaping for Tamil ligatures and vowel signs
- Prominent authorized product image framing with clean studio backdrop & soft shadow
- Attractive verified product specification cards when no authorized photo is available
- Dedicated readable affiliate disclosure footer across all aspect ratios
- Multi-scene 1080x1920 storyboard frame generation for dynamic animated Reels
"""
from __future__ import annotations

import functools
import re
import shutil
import subprocess
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

SIZES: dict[str, tuple[int, int]] = {
    "1080x1080": (1080, 1080),
    "1080x1350": (1080, 1350),
    "1080x1920": (1080, 1920),
}

# (bg_top, bg_bottom, accent, surface_tint, label)
PRESET_PALETTES: dict[str, tuple[str, str, str, str, str]] = {
    # Legacy presets (preserved for existing jobs & tests)
    "featured_product": ("#071121", "#0C1A33", "#3B82F6", "#101E36", "FEATURED PRODUCT"),
    "electronics_spotlight": ("#050C1C", "#0B1B38", "#38BDF8", "#0F1E3A", "ELECTRONICS SPOTLIGHT"),
    "budget_pick": ("#06141A", "#0A2326", "#10B981", "#0E2528", "VALUE PICK"),
    "fashion_promotion": ("#100B1E", "#1B1233", "#A78BFA", "#1B1433", "STYLE SPOTLIGHT"),
    "new_arrival": ("#06131D", "#0B2230", "#14B8A6", "#0D2430", "NEW LISTING"),
    "product_comparison": ("#08101E", "#111E33", "#60A5FA", "#111D32", "SPEC OVERVIEW"),
    "deal_of_the_day": ("#120D08", "#1F160A", "#F59E0B", "#22190D", "VERIFIED OFFER"),
    # 15 redesigned studio templates
    "cinematic_tech": ("#040A18", "#0B1C3A", "#2563EB", "#0D1A33", "CINEMATIC TECH"),
    "neon_gaming": ("#090616", "#180B33", "#8B5CF6", "#160F2E", "NEON GAMING"),
    "luxury_black_gold": ("#08080A", "#161410", "#D4AF37", "#14120F", "LUXURY EDITION"),
    "minimal_showcase": ("#0B1220", "#142033", "#10B981", "#101A2B", "MINIMAL SHOWCASE"),
    "modern_unboxing": ("#09141E", "#102835", "#22D3EE", "#0F2230", "MODERN UNBOXING"),
    "clean_white_studio": ("#F8FAFC", "#E2E8F0", "#0F172A", "#FFFFFF", "STUDIO EDITION"),
    "gradient_reveal": ("#091026", "#1B1138", "#6366F1", "#141633", "GRADIENT REVEAL"),
    "feature_breakdown": ("#061417", "#0D262B", "#10B981", "#0C2126", "FEATURE BREAKDOWN"),
    "dark_cyber_tech": ("#030914", "#071A2E", "#06B6D4", "#091828", "CYBER TECH"),
    "elegant_lifestyle": ("#141114", "#241D22", "#C084FC", "#1D171C", "LIFESTYLE EDIT"),
    "minimal_typography": ("#0A0F1A", "#111827", "#3B82F6", "#111827", "EDITORIAL PICK"),
    "verified_comparison": ("#071120", "#0E1D34", "#2563EB", "#0F1D33", "VERIFIED COMPARISON"),
    "summer_sale": ("#140F06", "#261B0A", "#F59E0B", "#211709", "SEASONAL OFFER"),
    "festival_promo": ("#1A0B14", "#2E1220", "#F97316", "#28111B", "FESTIVAL OFFER"),
    "premium_launch": ("#060B18", "#0F1A30", "#10B981", "#0B1629", "PREMIUM LAUNCH"),
}

_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_MODULE_DIR = Path(__file__).resolve().parent
_REPO_FONTS_DIR = _MODULE_DIR.parent.parent / "assets" / "fonts"
_ROOT_FONTS_DIR = _MODULE_DIR.parent.parent.parent / "assets" / "fonts"


def check_raqm_support() -> bool:
    """Verify HarfBuzz/FriBidi/RAQM text shaping availability for Tamil rendering."""
    return bool(features.check("raqm"))


def _safe_hex(color: str | None, fallback: str) -> str:
    if color and _HEX_RE.match(color.strip()):
        return color.strip()
    return fallback


def _hex_to_rgb(hex_color: str, fallback: tuple[int, int, int] = (16, 185, 129)) -> tuple[int, int, int]:
    if not hex_color or not _HEX_RE.match(hex_color.strip()):
        return fallback
    val = hex_color.strip().lstrip("#")
    return int(val[0:2], 16), int(val[2:4], 16), int(val[4:6], 16)


def _contains_tamil(text: str) -> bool:
    return any(0x0B80 <= ord(ch) <= 0x0BFF for ch in (text or ""))


def _is_tamil_char(ch: str) -> bool:
    cp = ord(ch)
    # Include Tamil Unicode block and joiners used inside Tamil conjuncts
    return (0x0B80 <= cp <= 0x0BFF) or cp in (0x200C, 0x200D)


def split_script_runs(text: str) -> list[tuple[str, str]]:
    """Split text into contiguous ('ta' | 'latin', segment) runs for clean mixed-script rendering.

    Keeps spaces paired with adjacent runs naturally while isolating Tamil Unicode clusters
    from ASCII/Latin letters, digits, currency symbols (₹), and punctuation so every glyph
    is drawn with a font that actually contains it (preventing square tofu boxes).
    """
    if not text:
        return []
    runs: list[tuple[str, str]] = []
    cur_script: str | None = None
    buf: list[str] = []

    for ch in text:
        if ch.isspace():
            # Inherit active script for whitespace to keep Tamil ligature spacing natural
            if cur_script is None:
                cur_script = "latin"
            buf.append(ch)
            continue
        script = "ta" if _is_tamil_char(ch) else "latin"
        if cur_script is None:
            cur_script = script
            buf.append(ch)
        elif script == cur_script:
            buf.append(ch)
        else:
            runs.append((cur_script, "".join(buf)))
            cur_script = script
            buf = [ch]

    if buf and cur_script is not None:
        runs.append((cur_script, "".join(buf)))
    return runs


def _sanitize_symbol_glyphs(text: str) -> str:
    """Normalize rare typographic symbols that some Noto builds omit into universal equivalents."""
    if not text:
        return ""
    replacements = {
        "\u2022": "·",  # bullet -> middle dot (fallback drawn as vector where needed)
        "\u2713": "",
        "\u2714": "",
        "\u2605": "",
        "\u2606": "",
        "\u00a0": " ",
        "\u200b": "",
    }
    out = text
    for old, new in replacements.items():
        if old in out:
            out = out.replace(old, new)
    return out


@functools.lru_cache(maxsize=4)
def _fc_list_fonts(lang: str, style_hint: str) -> tuple[str, ...]:
    """Discover installed system fonts via fontconfig (fc-list) as reliable fallback."""
    fc_list = shutil.which("fc-list")
    if not fc_list:
        return ()
    try:
        res = subprocess.run(
            [fc_list, f":lang={lang}", "file", "style", "family"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode != 0:
            return ()
        matches: list[tuple[int, str]] = []
        hint_low = style_hint.lower()
        for line in (res.stdout or "").splitlines():
            parts = line.split(":", 2)
            path_str = parts[0].strip()
            if not path_str or not path_str.lower().endswith((".ttf", ".otf", ".ttc")):
                continue
            if not Path(path_str).exists():
                continue
            meta = line.lower()
            # Prefer Noto fonts and matching Bold/Regular weight
            score = 0
            if "noto sans tamil" in meta and lang == "ta":
                score += 20
            elif "noto sans" in meta:
                score += 12
            if "tamil" in meta and lang == "ta":
                score += 10
            if hint_low in meta:
                score += 8
            if "ui" in meta:
                score -= 2
            matches.append((score, path_str))
        matches.sort(key=lambda item: item[0], reverse=True)
        seen: set[str] = set()
        ordered: list[str] = []
        for _, p in matches:
            if p not in seen:
                seen.add(p)
                ordered.append(p)
        return tuple(ordered)
    except Exception:
        return ()


def _candidate_font_paths(script: str, bold: bool) -> list[str]:
    weight = "Bold" if bold else "Regular"
    if script == "ta":
        static = [
            str(_REPO_FONTS_DIR / f"NotoSansTamil-{weight}.ttf"),
            str(_REPO_FONTS_DIR / "NotoSansTamil-Regular.ttf"),
            str(_ROOT_FONTS_DIR / f"NotoSansTamil-{weight}.ttf"),
            str(_ROOT_FONTS_DIR / "NotoSansTamil-Regular.ttf"),
            f"/usr/share/fonts/truetype/noto/NotoSansTamil-{weight}.ttf",
            f"/usr/share/fonts/opentype/noto/NotoSansTamil-{weight}.otf",
            f"/usr/share/fonts/truetype/noto/NotoSansTamilUI-{weight}.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansTamil-Regular.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansTamil-Regular.otf",
            "/usr/share/fonts/truetype/noto/NotoSansTamilUI-Regular.ttf",
            "/usr/share/fonts/truetype/lohit-tamil/Lohit-Tamil.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf" if bold else "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
            "/System/Library/Fonts/Supplemental/Tamil Sangam MN.ttc",
            "C:\\Windows\\Fonts\\nirmalab.ttf" if bold else "C:\\Windows\\Fonts\\nirmala.ttf",
            "C:\\Windows\\Fonts\\lathab.ttf" if bold else "C:\\Windows\\Fonts\\latha.ttf",
        ]
        discovered = list(_fc_list_fonts("ta", weight))
    else:
        static = [
            str(_REPO_FONTS_DIR / f"NotoSans-{weight}.ttf"),
            str(_REPO_FONTS_DIR / "NotoSans-Regular.ttf"),
            str(_ROOT_FONTS_DIR / f"NotoSans-{weight}.ttf"),
            str(_ROOT_FONTS_DIR / "NotoSans-Regular.ttf"),
            f"/usr/share/fonts/truetype/noto/NotoSans-{weight}.ttf",
            f"/usr/share/fonts/opentype/noto/NotoSans-{weight}.otf",
            f"/usr/share/fonts/truetype/dejavu/DejaVuSans-{weight}.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            f"/usr/share/fonts/truetype/liberation/LiberationSans-{weight}.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "C:\\Windows\\Fonts\\segoeuib.ttf" if bold else "C:\\Windows\\Fonts\\segoeui.ttf",
            "C:\\Windows\\Fonts\\arialbd.ttf" if bold else "C:\\Windows\\Fonts\\arial.ttf",
        ]
        discovered = list(_fc_list_fonts("en", weight))

    seen: set[str] = set()
    result: list[str] = []
    for p in static + discovered:
        if p and p not in seen and Path(p).exists():
            seen.add(p)
            result.append(p)
    return result


def get_font_diagnostics() -> dict[str, object]:
    """Return discovered Tamil and Latin fonts for preflight and telemetry."""
    ta_reg = _candidate_font_paths("ta", bold=False)
    ta_bold = _candidate_font_paths("ta", bold=True)
    lat_reg = _candidate_font_paths("latin", bold=False)
    lat_bold = _candidate_font_paths("latin", bold=True)
    return {
        "raqm_available": check_raqm_support(),
        "tamil_font": ta_reg[0] if ta_reg else None,
        "tamil_bold_font": ta_bold[0] if ta_bold else None,
        "latin_font": lat_reg[0] if lat_reg else None,
        "latin_bold_font": lat_bold[0] if lat_bold else None,
        "fonts_ready": bool(ta_reg and lat_reg),
    }


def get_resolved_fonts_dir() -> Path | None:
    """Resolve font directory relative to module or repository for FFmpeg/subtitles."""
    for candidate in (_REPO_FONTS_DIR, _ROOT_FONTS_DIR):
        if candidate.exists() and candidate.is_dir():
            return candidate
    diag = get_font_diagnostics()
    ta = diag.get("tamil_font")
    if ta and Path(str(ta)).exists():
        return Path(str(ta)).parent
    lat = diag.get("latin_font")
    if lat and Path(str(lat)).exists():
        return Path(str(lat)).parent
    return _REPO_FONTS_DIR if _REPO_FONTS_DIR.exists() else None


def get_default_font_path(script: str = "ta", bold: bool = False) -> str | None:
    """Return the primary discovered font path for the specified script."""
    candidates = _candidate_font_paths(script, bold=bold)
    return candidates[0] if candidates else None


def _load_font_for_script(
    font_path: str | None,
    size: int,
    *,
    bold: bool = True,
    script: str = "latin",
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates: list[str] = []
    if font_path and Path(font_path).exists():
        # Only use explicit caller font override for its matching script unless no other exists
        candidates.append(font_path)
    for p in _candidate_font_paths(script, bold):
        if p not in candidates:
            candidates.append(p)
    # Cross-script fallback only as last resort before bitmap default
    other = "latin" if script == "ta" else "ta"
    for p in _candidate_font_paths(other, bold):
        if p not in candidates:
            candidates.append(p)

    for path in candidates:
        try:
            layout_engine = ImageFont.Layout.RAQM if check_raqm_support() else ImageFont.Layout.BASIC
            return ImageFont.truetype(path, size=size, layout_engine=layout_engine)
        except Exception:
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _load_font(
    font_path: str | None,
    size: int,
    *,
    bold: bool = True,
    prefer_tamil: bool = False,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return _load_font_for_script(
        font_path,
        size,
        bold=bold,
        script="ta" if prefer_tamil else "latin",
    )


def _load_font_pair(
    font_path: str | None,
    size: int,
    *,
    bold: bool = False,
) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, ImageFont.FreeTypeFont | ImageFont.ImageFont]:
    """Return (latin_font, tamil_font) scaled cleanly to harmonize mixed-script lines."""
    latin_font = _load_font_for_script(font_path if font_path and "tamil" not in font_path.lower() else None, size, bold=bold, script="latin")
    # Slightly reduce Tamil point size (~92%) so Tamil glyph height balances Latin cap-height cleanly
    ta_size = max(14, int(round(size * 0.92)))
    tamil_font = _load_font_for_script(font_path if font_path and "tamil" in font_path.lower() else None, ta_size, bold=bold, script="ta")
    return latin_font, tamil_font


def _measure_single(draw: ImageDraw.ImageDraw, text: str, font) -> float:
    if not text:
        return 0.0
    try:
        return float(draw.textlength(text, font=font))
    except Exception:
        bbox = draw.textbbox((0, 0), text, font=font)
        return float(bbox[2] - bbox[0])


def _measure_width(draw: ImageDraw.ImageDraw, text: str, font) -> float:
    return _measure_single(draw, text, font)


def _measure_mixed_width(
    draw: ImageDraw.ImageDraw,
    text: str,
    latin_font,
    tamil_font,
) -> float:
    cleaned = _sanitize_symbol_glyphs(text)
    total = 0.0
    for script, segment in split_script_runs(cleaned):
        f = tamil_font if script == "ta" else latin_font
        total += _measure_single(draw, segment, f)
    return total


def _font_ascent(font) -> int:
    try:
        ascent, _ = font.getmetrics()
        return int(ascent)
    except Exception:
        return 18


def _draw_mixed_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    *,
    fill: str,
    latin_font,
    tamil_font,
) -> float:
    """Draw mixed Tamil + English text aligned on a common typographic baseline."""
    cleaned = _sanitize_symbol_glyphs(text)
    x, y = float(xy[0]), float(xy[1])
    runs = split_script_runs(cleaned)
    if not runs:
        return x

    base_ascent = max(_font_ascent(latin_font), _font_ascent(tamil_font))
    for script, segment in runs:
        f = tamil_font if script == "ta" else latin_font
        seg_ascent = _font_ascent(f)
        y_offset = base_ascent - seg_ascent
        draw.text((x, y + y_offset), segment, fill=fill, font=f)
        x += _measure_single(draw, segment, f)
    return x


def _draw_centered_mixed_text(
    draw: ImageDraw.ImageDraw,
    center_x: float,
    y: float,
    text: str,
    *,
    fill: str,
    latin_font,
    tamil_font,
) -> None:
    w = _measure_mixed_width(draw, text, latin_font, tamil_font)
    _draw_mixed_text(draw, (center_x - w / 2.0, y), text, fill=fill, latin_font=latin_font, tamil_font=tamil_font)


def wrap_mixed_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    latin_font,
    tamil_font,
    max_width: int,
    max_lines: int = 3,
) -> list[str]:
    """Wrap mixed English & Tamil text inside max_width without clipping or mid-ligature corruption."""
    cleaned = re.sub(r"\s+", " ", _sanitize_symbol_glyphs(text or "").strip())
    if not cleaned:
        return []

    words = cleaned.split(" ")
    lines: list[str] = []
    current = ""
    overflowed = False

    for idx, word in enumerate(words):
        candidate = word if not current else f"{current} {word}"
        if _measure_mixed_width(draw, candidate, latin_font, tamil_font) <= max_width:
            current = candidate
            continue

        if current:
            lines.append(current)
            if len(lines) >= max_lines:
                overflowed = True
                current = ""
                break

        if _measure_mixed_width(draw, word, latin_font, tamil_font) > max_width:
            # Break long unbroken token carefully
            chunk = ""
            for ch in word:
                test = chunk + ch
                if _measure_mixed_width(draw, test, latin_font, tamil_font) <= max_width:
                    chunk = test
                else:
                    if chunk:
                        lines.append(chunk)
                        if len(lines) >= max_lines:
                            overflowed = True
                            chunk = ""
                            break
                    chunk = ch
            current = chunk
            if overflowed:
                break
        else:
            current = word
        if idx < len(words) - 1 and len(lines) >= max_lines:
            overflowed = True
            break

    if current and len(lines) < max_lines:
        lines.append(current)
    elif current and len(lines) >= max_lines:
        overflowed = True

    if overflowed and lines:
        last = lines[-1].rstrip(" .,-|")
        while last and _measure_mixed_width(draw, f"{last}...", latin_font, tamil_font) > max_width:
            last = last[:-1].rstrip()
        lines[-1] = f"{last}..." if last else "..."
    return lines


def wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font,
    max_width: int,
    max_lines: int = 3,
) -> list[str]:
    """Backward-compatible single-font wrapper delegating to wrap_mixed_text."""
    return wrap_mixed_text(draw, text, font, font, max_width, max_lines=max_lines)


def _create_premium_backdrop(
    width: int,
    height: int,
    top_hex: str,
    bottom_hex: str,
    accent_hex: str,
    secondary_hex: str,
) -> Image.Image:
    """Create a rich smooth gradient background with soft ambient glow and subtle grid accents."""
    top_rgb = _hex_to_rgb(top_hex, (7, 17, 33))
    bot_rgb = _hex_to_rgb(bottom_hex, (12, 26, 51))
    acc_rgb = _hex_to_rgb(accent_hex, (59, 130, 246))
    sec_rgb = _hex_to_rgb(secondary_hex, (16, 185, 129))

    # Build smooth vertical gradient efficiently via 1px-wide strip resized with BILINEAR
    strip = Image.new("RGB", (1, height))
    px = strip.load()
    denom = max(1, height - 1)
    for y in range(height):
        t = y / denom
        r = int(top_rgb[0] + (bot_rgb[0] - top_rgb[0]) * t)
        g = int(top_rgb[1] + (bot_rgb[1] - top_rgb[1]) * t)
        b = int(top_rgb[2] + (bot_rgb[2] - top_rgb[2]) * t)
        px[0, y] = (r, g, b)
    base = strip.resize((width, height), Image.Resampling.BILINEAR).convert("RGBA")

    # Soft ambient accent glows
    glow_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    gd.ellipse(
        [-int(width * 0.2), -int(height * 0.14), int(width * 0.72), int(height * 0.42)],
        fill=(acc_rgb[0], acc_rgb[1], acc_rgb[2], 46),
    )
    gd.ellipse(
        [int(width * 0.42), int(height * 0.52), int(width * 1.18), int(height * 1.02)],
        fill=(sec_rgb[0], sec_rgb[1], sec_rgb[2], 30),
    )
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=110))
    base = Image.alpha_composite(base, glow_layer)

    # Very subtle geometric dot/line grid texture for modern e-commerce depth
    grid = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    grd = ImageDraw.Draw(grid)
    step = 90
    for gx in range(step, width, step):
        grd.line([(gx, 0), (gx, height)], fill=(255, 255, 255, 8), width=1)
    for gy in range(step, height, step):
        grd.line([(0, gy), (width, gy)], fill=(255, 255, 255, 8), width=1)
    base = Image.alpha_composite(base, grid)
    return base.convert("RGB")


def _draw_rounded_card(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    *,
    radius: int = 28,
    fill_rgba: tuple[int, int, int, int] = (15, 26, 48, 224),
    border_rgba: tuple[int, int, int, int] = (148, 163, 184, 52),
    border_width: int = 2,
    shadow: bool = True,
) -> None:
    """Composite a crisp semi-elevated rounded card with optional soft drop shadow."""
    x0, y0, x1, y1 = box
    if x1 <= x0 or y1 <= y0:
        return

    pad = 36 if shadow else 4
    layer_w = (x1 - x0) + pad * 2
    layer_h = (y1 - y0) + pad * 2
    overlay = Image.new("RGBA", (layer_w, layer_h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)

    if shadow:
        od.rounded_rectangle(
            [pad, pad + 14, pad + (x1 - x0), pad + (y1 - y0) + 14],
            radius=radius,
            fill=(0, 0, 0, 120),
        )
        overlay = overlay.filter(ImageFilter.GaussianBlur(radius=16))
        od = ImageDraw.Draw(overlay)

    od.rounded_rectangle(
        [pad, pad, pad + (x1 - x0), pad + (y1 - y0)],
        radius=radius,
        fill=fill_rgba,
        outline=border_rgba,
        width=border_width,
    )
    canvas.paste(overlay, (x0 - pad, y0 - pad), overlay)


def _draw_check_icon(draw: ImageDraw.ImageDraw, cx: int, cy: int, radius: int, bg_color: str) -> None:
    """Draw a crisp vector checkmark circle so spec cards never suffer missing-glyph boxes."""
    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=bg_color)
    pts = [
        (cx - int(radius * 0.44), cy + int(radius * 0.02)),
        (cx - int(radius * 0.12), cy + int(radius * 0.34)),
        (cx + int(radius * 0.48), cy - int(radius * 0.32)),
    ]
    draw.line(pts, fill="#060D1A", width=max(3, radius // 4), joint="curve")


def _draw_spark_icon(draw: ImageDraw.ImageDraw, cx: int, cy: int, radius: int, color: str) -> None:
    """Draw a minimalist geometric diamond mark for verified spec showcase cards."""
    pts = [
        (cx, cy - radius),
        (cx + radius, cy),
        (cx, cy + radius),
        (cx - radius, cy),
    ]
    draw.polygon(pts, fill=color)


def _paste_product_photo(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    image_path: Path,
    frame_box: tuple[int, int, int, int],
    *,
    accent_hex: str,
) -> bool:
    """Display an authorized product image prominently on a clean elevated showcase mat."""
    x0, y0, x1, y1 = frame_box
    fw = x1 - x0
    fh = y1 - y0
    try:
        with Image.open(image_path) as raw_img:
            rgba = raw_img.convert("RGBA")
            # Detect whether image has meaningful transparency (product cutout) or bright studio bg
            alpha_extrema = rgba.getchannel("A").getextrema()
            has_transparency = alpha_extrema[0] < 245

            # Check corner brightness to pick harmonious studio backdrop
            corners = [
                rgba.getpixel((0, 0)),
                rgba.getpixel((rgba.width - 1, 0)),
                rgba.getpixel((0, rgba.height - 1)),
                rgba.getpixel((rgba.width - 1, rgba.height - 1)),
            ]
            avg_luma = sum((c[0] * 0.299 + c[1] * 0.587 + c[2] * 0.114) for c in corners) / 4.0
            use_light_mat = has_transparency or avg_luma > 205

            mat_fill = (248, 250, 252, 248) if use_light_mat else (13, 23, 42, 242)
            acc_rgb = _hex_to_rgb(accent_hex)
            _draw_rounded_card(
                canvas,
                frame_box,
                radius=30,
                fill_rgba=mat_fill,
                border_rgba=(acc_rgb[0], acc_rgb[1], acc_rgb[2], 120),
                border_width=2,
                shadow=True,
            )

            pad = 28
            target_w = max(64, fw - pad * 2)
            target_h = max(64, fh - pad * 2)
            ratio = min(target_w / max(1, rgba.width), target_h / max(1, rgba.height))
            new_w = max(1, int(round(rgba.width * ratio)))
            new_h = max(1, int(round(rgba.height * ratio)))
            resized = rgba.resize((new_w, new_h), Image.Resampling.LANCZOS)

            px = x0 + (fw - new_w) // 2
            py = y0 + (fh - new_h) // 2

            # Soft product shadow underneath cutouts
            if has_transparency:
                shadow_mask = resized.getchannel("A").filter(ImageFilter.GaussianBlur(radius=14))
                sh_layer = Image.new("RGBA", (new_w, new_h), (15, 23, 42, 95))
                canvas.paste(sh_layer, (px, py + 12), shadow_mask)
                canvas.paste(resized, (px, py), resized)
            else:
                # Subtle rounded corners for full-bleed photos
                corner_mask = Image.new("L", (new_w, new_h), 0)
                ImageDraw.Draw(corner_mask).rounded_rectangle([0, 0, new_w, new_h], radius=18, fill=255)
                canvas.paste(resized.convert("RGB"), (px, py), corner_mask)
            return True
    except Exception:
        return False


def _draw_spec_showcase_card(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    frame_box: tuple[int, int, int, int],
    *,
    product_title: str,
    merchant: str,
    specs: list[str],
    accent_hex: str,
    secondary_hex: str,
    font_path: str | None,
    language: str,
    category: str | None = None,
) -> None:
    """Render an attractive verified product specification card when no authorized image exists."""
    x0, y0, x1, y1 = frame_box
    fw = x1 - x0
    fh = y1 - y0
    acc_rgb = _hex_to_rgb(accent_hex)
    sec_rgb = _hex_to_rgb(secondary_hex)

    _draw_rounded_card(
        canvas,
        frame_box,
        radius=30,
        fill_rgba=(13, 24, 46, 236),
        border_rgba=(acc_rgb[0], acc_rgb[1], acc_rgb[2], 125),
        border_width=2,
        shadow=True,
    )

    # Top accent bar inside showcase card
    draw.rounded_rectangle([x0 + 36, y0 + 34, x0 + 160, y0 + 42], radius=4, fill=accent_hex)

    # Eyebrow row (category or merchant) + honest muted source note
    eyebrow_lat, eyebrow_ta = _load_font_pair(font_path, 22, bold=True)
    eyebrow_text = (category or merchant or "VERIFIED SPECS").strip().upper()[:28]
    _draw_mixed_text(draw, (x0 + 36, y0 + 58), eyebrow_text, fill=accent_hex, latin_font=eyebrow_lat, tamil_font=eyebrow_ta)

    note_lat, note_ta = _load_font_pair(font_path, 19, bold=False)
    honest_note = (
        "விவர அட்டை · படம் இல்லை"
        if language == "ta"
        else "Spec card · No merchant image"
    )
    nw = _measure_mixed_width(draw, honest_note, note_lat, note_ta)
    if nw < fw - 260:
        _draw_mixed_text(
            draw,
            (x1 - 36 - nw, y0 + 60),
            honest_note,
            fill="#94A3B8",
            latin_font=note_lat,
            tamil_font=note_ta,
        )

    inner_x = x0 + 36
    inner_w = fw - 72
    cursor_y = y0 + 104

    if specs:
        # Render up to 4 verified specifications as structured mini feature cards
        visible_specs = specs[:4]
        use_two_cols = fw >= 860 and len(visible_specs) >= 2 and fh >= 360
        spec_lat, spec_ta = _load_font_pair(font_path, 26 if use_two_cols else 28, bold=True)

        if use_two_cols:
            gap = 20
            col_w = (inner_w - gap) // 2
            rows = (len(visible_specs) + 1) // 2
            avail_h = (y1 - 36) - cursor_y
            card_h = min(160, max(106, (avail_h - gap * (rows - 1)) // rows))
            for idx, item in enumerate(visible_specs):
                r = idx // 2
                c = idx % 2
                cx0 = inner_x + c * (col_w + gap)
                cy0 = cursor_y + r * (card_h + gap)
                cx1 = cx0 + col_w
                cy1 = cy0 + card_h
                _draw_rounded_card(
                    canvas,
                    (cx0, cy0, cx1, cy1),
                    radius=18,
                    fill_rgba=(20, 34, 61, 232),
                    border_rgba=(sec_rgb[0], sec_rgb[1], sec_rgb[2], 78),
                    border_width=1,
                    shadow=False,
                )
                _draw_check_icon(draw, cx0 + 32, cy0 + card_h // 2, 16, secondary_hex)
                lines = wrap_mixed_text(draw, item, spec_lat, spec_ta, col_w - 80, max_lines=3)
                line_h = 33
                text_y = cy0 + (card_h - len(lines) * line_h) // 2 - 2
                for line in lines:
                    _draw_mixed_text(
                        draw,
                        (cx0 + 62, text_y),
                        line,
                        fill="#F1F5F9",
                        latin_font=spec_lat,
                        tamil_font=spec_ta,
                    )
                    text_y += line_h
        else:
            gap = 16
            avail_h = (y1 - 34) - cursor_y
            card_h = min(116, max(76, (avail_h - gap * (len(visible_specs) - 1)) // max(1, len(visible_specs))))
            for item in visible_specs:
                _draw_rounded_card(
                    canvas,
                    (inner_x, cursor_y, inner_x + inner_w, cursor_y + card_h),
                    radius=18,
                    fill_rgba=(20, 34, 61, 232),
                    border_rgba=(sec_rgb[0], sec_rgb[1], sec_rgb[2], 78),
                    border_width=1,
                    shadow=False,
                )
                _draw_check_icon(draw, inner_x + 34, cursor_y + card_h // 2, 16, secondary_hex)
                lines = wrap_mixed_text(draw, item, spec_lat, spec_ta, inner_w - 86, max_lines=2)
                line_h = 34
                text_y = cursor_y + (card_h - len(lines) * line_h) // 2 - 2
                for line in lines:
                    _draw_mixed_text(
                        draw,
                        (inner_x + 66, text_y),
                        line,
                        fill="#F1F5F9",
                        latin_font=spec_lat,
                        tamil_font=spec_ta,
                    )
                    text_y += line_h
                cursor_y += card_h + gap
    else:
        # Clean typographic emblem showcase when neither photo nor specs are supplied
        mid_x = x0 + fw // 2
        mid_y = y0 + fh // 2 + 12
        _draw_spark_icon(draw, mid_x, mid_y - 72, 26, accent_hex)
        hero_lat, hero_ta = _load_font_pair(font_path, 38, bold=True)
        lines = wrap_mixed_text(draw, product_title, hero_lat, hero_ta, inner_w - 40, max_lines=3)
        ty = mid_y - 18
        for line in lines:
            _draw_centered_mixed_text(draw, mid_x, ty, line, fill="#F8FAFC", latin_font=hero_lat, tamil_font=hero_ta)
            ty += 48
        sub_lat, sub_ta = _load_font_pair(font_path, 24, bold=False)
        sub_msg = (
            f"{merchant} · சரிபார்க்கப்பட்ட விவரம்"
            if language == "ta"
            else f"Verified listing via {merchant}"
        )
        _draw_centered_mixed_text(draw, mid_x, min(y1 - 62, ty + 14), sub_msg, fill="#94A3B8", latin_font=sub_lat, tamil_font=sub_ta)


def _draw_header_bar(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    *,
    width: int,
    margin: int,
    header_label: str,
    brand_name: str,
    accent_hex: str,
    font_path: str | None,
) -> None:
    # Crisp top accent stripe
    draw.rectangle([0, 0, width, 12], fill=accent_hex)

    acc_rgb = _hex_to_rgb(accent_hex)
    label_lat, label_ta = _load_font_pair(font_path, 22, bold=True)
    label_w = _measure_mixed_width(draw, header_label, label_lat, label_ta)
    tag_x1 = int(margin + label_w + 34)
    _draw_rounded_card(
        canvas,
        (margin, 38, tag_x1, 82),
        radius=10,
        fill_rgba=(acc_rgb[0], acc_rgb[1], acc_rgb[2], 38),
        border_rgba=(acc_rgb[0], acc_rgb[1], acc_rgb[2], 140),
        border_width=1,
        shadow=False,
    )
    _draw_mixed_text(draw, (margin + 17, 48), header_label, fill="#F8FAFC", latin_font=label_lat, tamil_font=label_ta)

    wm_lat, wm_ta = _load_font_pair(font_path, 23, bold=True)
    wm_text = (brand_name or "AffiliatePilot AI").strip()[:30]
    wm_w = _measure_mixed_width(draw, wm_text, wm_lat, wm_ta)
    _draw_mixed_text(draw, (width - margin - wm_w, 48), wm_text, fill="#CBD5E1", latin_font=wm_lat, tamil_font=wm_ta)


def _draw_disclosure_footer(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    *,
    width: int,
    height: int,
    margin: int,
    disclosure: str,
    accent_hex: str,
    font_path: str | None,
    bottom_pad: int = 34,
    max_lines: int = 3,
    font_size: int = 21,
) -> int:
    """Render high-contrast mixed Tamil/English affiliate disclosure footer; return top Y coordinate."""
    content_width = width - margin * 2
    disc_lat, disc_ta = _load_font_pair(font_path, font_size, bold=False)
    lines = wrap_mixed_text(draw, disclosure, disc_lat, disc_ta, content_width - 36, max_lines=max_lines)
    if not lines:
        return height - bottom_pad
    line_h = int(font_size * 1.46)
    block_h = len(lines) * line_h + 26
    top_y = height - bottom_pad - block_h

    acc_rgb = _hex_to_rgb(accent_hex)
    _draw_rounded_card(
        canvas,
        (margin, top_y, width - margin, height - bottom_pad),
        radius=16,
        fill_rgba=(6, 12, 24, 235),
        border_rgba=(acc_rgb[0], acc_rgb[1], acc_rgb[2], 70),
        border_width=1,
        shadow=False,
    )
    y_cur = top_y + 13
    for line in lines:
        _draw_mixed_text(
            draw,
            (margin + 18, y_cur),
            line,
            fill="#CBD5E1",
            latin_font=disc_lat,
            tamil_font=disc_ta,
        )
        y_cur += line_h
    return top_y


def _draw_price_block(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    *,
    x: int,
    y: int,
    max_width: int,
    price_text: str,
    original_price_text: str | None,
    is_verified_deal: bool,
    secondary_hex: str,
    font_path: str | None,
    large: bool = False,
) -> int:
    """Render prominent verified price (or honest Amazon notice) without fabricating discounts."""
    is_restricted = "amazon" in (price_text or "").lower() and "check" in (price_text or "").lower()
    price_color = "#FBBF24" if is_restricted else secondary_hex
    price_size = (42 if large else 34) if is_restricted else (66 if large else 52)
    p_lat, p_ta = _load_font_pair(font_path, price_size, bold=True)

    price_lines = wrap_mixed_text(draw, price_text, p_lat, p_ta, max_width - 40, max_lines=2)
    line_h = int(price_size * 1.18)
    show_orig = bool(not is_restricted and is_verified_deal and original_price_text and original_price_text.strip())
    card_h = len(price_lines) * line_h + 32 + (36 if show_orig else 0)

    rgb = _hex_to_rgb(price_color)
    _draw_rounded_card(
        canvas,
        (x, y, x + max_width, y + card_h),
        radius=20,
        fill_rgba=(rgb[0], rgb[1], rgb[2], 24),
        border_rgba=(rgb[0], rgb[1], rgb[2], 130),
        border_width=2,
        shadow=False,
    )
    cy = y + 16
    for line in price_lines:
        _draw_mixed_text(draw, (x + 22, cy), line, fill=price_color, latin_font=p_lat, tamil_font=p_ta)
        cy += line_h

    if show_orig and original_price_text:
        o_lat, o_ta = _load_font_pair(font_path, 26, bold=False)
        orig_clean = original_price_text.strip()
        ow = _measure_mixed_width(draw, orig_clean, o_lat, o_ta)
        _draw_mixed_text(draw, (x + 24, cy + 2), orig_clean, fill="#94A3B8", latin_font=o_lat, tamil_font=o_ta)
        draw.line([x + 22, cy + 19, x + 26 + ow, cy + 19], fill="#94A3B8", width=2)

    return y + card_h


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
    original_price_text: str | None = None,
    category: str | None = None,
    background_config: dict | None = None,
    recent_background_ids: Iterable[str] = (),
) -> dict:
    """Render a modern e-commerce PNG enforcing media rights, mixed Tamil/English fonts, and verified facts."""
    if not has_media_rights and block_without_rights:
        raise PermissionError("Media rights unavailable and workspace policy blocks text-only fallback.")

    if format_type not in SIZES:
        raise ValueError(f"Unsupported graphic format: {format_type}")

    width, height = SIZES[format_type]
    bg_top, bg_bottom, default_accent, _, default_label = PRESET_PALETTES.get(
        preset_key, PRESET_PALETTES["featured_product"]
    )
    # Never display a deal badge unless an actual verified discount or active offer expiry exists.
    header_label = default_label
    if preset_key == "deal_of_the_day" and not is_verified_deal:
        header_label = "FEATURED PRODUCT"

    bg_meta: dict | None = None
    if background_config:
        from .background_engine import render_dynamic_background_plate, resolve_scene_backgrounds

        bg_plan = resolve_scene_backgrounds(
            background_config=background_config,
            category=category,
            recent_background_ids=list(recent_background_ids),
            scene_count=1,
        )
        lead_bg = bg_plan["scenes"][0]
        accent_hex = lead_bg["primary"]
        secondary_hex = lead_bg["secondary"]
        canvas = render_dynamic_background_plate(
            width, height, lead_bg, scene_idx=0, include_particles=True
        ).convert("RGB")
        bg_meta = {
            "mode": bg_plan["mode"],
            "preset_id": bg_plan["preset_id"],
            "preset_label": bg_plan["preset_label"],
            "primary_color": lead_bg["primary"],
            "secondary_color": lead_bg["secondary"],
            "gradient_intensity": lead_bg["gradient_intensity"],
            "spotlight_position": lead_bg["spotlight_position"],
            "bg_blur": lead_bg["bg_blur"],
            "is_light": lead_bg["is_light"],
        }
    else:
        accent_hex = _safe_hex(brand_primary_color, default_accent)
        secondary_hex = _safe_hex(brand_secondary_color, "#10B981")
        top_hex = _safe_hex(brand_bg_color, bg_top)
        canvas = _create_premium_backdrop(width, height, top_hex, bg_bottom, accent_hex, secondary_hex)
    draw = ImageDraw.Draw(canvas)

    margin = 64
    content_width = width - (margin * 2)
    is_tall = height >= 1350
    is_vertical = height >= 1920
    spec_items = [s.strip() for s in (specs or []) if s and s.strip()]

    _draw_header_bar(
        canvas,
        draw,
        width=width,
        margin=margin,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        font_path=font_path,
    )

    # Reserve footer band for high-contrast mixed-script affiliate disclosure
    disc_top_y = _draw_disclosure_footer(
        canvas,
        draw,
        width=width,
        height=height,
        margin=margin,
        disclosure=disclosure,
        accent_hex=accent_hex,
        font_path=font_path,
        bottom_pad=34,
        max_lines=3,
        font_size=21,
    )

    # Prominent visual frame (authorized product image OR polished verified spec card)
    photo_top = 104
    photo_height = int(height * (0.40 if is_vertical else 0.42 if is_tall else 0.39))
    frame_box = (margin, photo_top, width - margin, photo_top + photo_height)

    used_text_only = True
    if has_media_rights and product_image_path and Path(product_image_path).exists():
        if _paste_product_photo(canvas, draw, Path(product_image_path), frame_box, accent_hex=accent_hex):
            used_text_only = False

    if used_text_only:
        _draw_spec_showcase_card(
            canvas,
            draw,
            frame_box,
            product_title=product_title,
            merchant=merchant,
            specs=spec_items,
            accent_hex=accent_hex,
            secondary_hex=secondary_hex,
            font_path=font_path,
            language=language,
            category=category,
        )

    # Product details section
    cursor_y = photo_top + photo_height + 32

    merchant_lat, merchant_ta = _load_font_pair(font_path, 24, bold=True)
    _draw_mixed_text(
        draw,
        (margin, cursor_y),
        (merchant or "").strip(),
        fill=accent_hex,
        latin_font=merchant_lat,
        tamil_font=merchant_ta,
    )
    cursor_y += 38

    is_light_bg = bool(bg_meta and bg_meta.get("is_light"))
    title_fill = "#0F172A" if is_light_bg else "#F8FAFC"
    spec_card_fill = (255, 255, 255, 232) if is_light_bg else (18, 30, 54, 224)
    spec_text_fill = "#0F172A" if is_light_bg else "#E2E8F0"

    title_size = 44 if len(product_title or "") < 46 else 38
    t_lat, t_ta = _load_font_pair(font_path, title_size, bold=True)
    title_lines = wrap_mixed_text(draw, product_title, t_lat, t_ta, content_width, max_lines=3 if is_tall else 2)
    title_line_h = int(title_size * 1.26)
    for line in title_lines:
        if cursor_y + title_line_h > disc_top_y - 120:
            break
        _draw_mixed_text(draw, (margin, cursor_y), line, fill=title_fill, latin_font=t_lat, tamil_font=t_ta)
        cursor_y += title_line_h
    cursor_y += 18

    # Price block
    if cursor_y < disc_top_y - 96:
        cursor_y = _draw_price_block(
            canvas,
            draw,
            x=margin,
            y=cursor_y,
            max_width=content_width,
            price_text=price_text,
            original_price_text=original_price_text,
            is_verified_deal=is_verified_deal,
            secondary_hex=secondary_hex,
            font_path=font_path,
            large=is_tall,
        )

    # Additional verified spec feature cards underneath when authorized photo was used & space permits
    if not used_text_only and spec_items and cursor_y < disc_top_y - 90:
        cursor_y += 22
        sp_lat, sp_ta = _load_font_pair(font_path, 24, bold=True)
        visible = spec_items[: 4 if is_tall else 2]
        use_two_cols = len(visible) >= 2
        gap = 16
        if use_two_cols:
            col_w = (content_width - gap) // 2
            for idx, item in enumerate(visible):
                r = idx // 2
                c = idx % 2
                cx0 = margin + c * (col_w + gap)
                cy0 = cursor_y + r * 78
                if cy0 + 64 > disc_top_y - 20:
                    break
                _draw_rounded_card(
                    canvas,
                    (cx0, cy0, cx0 + col_w, cy0 + 64),
                    radius=14,
                    fill_rgba=spec_card_fill,
                    border_rgba=(148, 163, 184, 72 if is_light_bg else 52),
                    border_width=1,
                    shadow=False,
                )
                _draw_check_icon(draw, cx0 + 26, cy0 + 32, 12, secondary_hex)
                clipped = wrap_mixed_text(draw, item, sp_lat, sp_ta, col_w - 64, max_lines=1)
                if clipped:
                    _draw_mixed_text(
                        draw,
                        (cx0 + 48, cy0 + 17),
                        clipped[0],
                        fill=spec_text_fill,
                        latin_font=sp_lat,
                        tamil_font=sp_ta,
                    )
        else:
            for item in visible:
                if cursor_y + 64 > disc_top_y - 20:
                    break
                _draw_rounded_card(
                    canvas,
                    (margin, cursor_y, width - margin, cursor_y + 64),
                    radius=14,
                    fill_rgba=spec_card_fill,
                    border_rgba=(148, 163, 184, 72 if is_light_bg else 52),
                    border_width=1,
                    shadow=False,
                )
                _draw_check_icon(draw, margin + 26, cursor_y + 32, 12, secondary_hex)
                clipped = wrap_mixed_text(draw, item, sp_lat, sp_ta, content_width - 68, max_lines=1)
                if clipped:
                    _draw_mixed_text(
                        draw,
                        (margin + 50, cursor_y + 17),
                        clipped[0],
                        fill=spec_text_fill,
                        latin_font=sp_lat,
                        tamil_font=sp_ta,
                    )
                cursor_y += 76

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, format="PNG", optimize=True)
    diag = get_font_diagnostics()
    return {
        "output_path": str(out),
        "width": width,
        "height": height,
        "used_text_only_fallback": used_text_only,
        "raqm_enabled": check_raqm_support(),
        "is_verified_deal": bool(is_verified_deal),
        "header_label": header_label,
        "font_diagnostics": diag,
        **({"background_engine": bg_meta} if bg_meta else {}),
    }


def _reel_shell(
    *,
    preset_key: str,
    header_label: str,
    brand_name: str,
    accent_hex: str,
    secondary_hex: str,
    top_hex: str,
    disclosure: str,
    font_path: str | None,
) -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
    """Create a cohesive 1080x1920 Reel frame shell reserving safe zone for ASS subtitles."""
    width, height = 1080, 1920
    _, bg_bottom, _, _, _ = PRESET_PALETTES.get(preset_key, PRESET_PALETTES["featured_product"])
    canvas = _create_premium_backdrop(width, height, top_hex, bg_bottom, accent_hex, secondary_hex)
    draw = ImageDraw.Draw(canvas)
    margin = 68

    _draw_header_bar(
        canvas,
        draw,
        width=width,
        margin=margin,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        font_path=font_path,
    )
    disc_top_y = _draw_disclosure_footer(
        canvas,
        draw,
        width=width,
        height=height,
        margin=margin,
        disclosure=disclosure,
        accent_hex=accent_hex,
        font_path=font_path,
        bottom_pad=38,
        max_lines=3,
        font_size=20,
    )
    # Subtitle safe zone sits above disclosure (y ~= disc_top_y - 230 .. disc_top_y - 16)
    content_bottom_y = disc_top_y - 250
    return canvas, draw, content_bottom_y


def render_reel_storyboard_frames(
    *,
    output_dir: str | Path,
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
    language: str = "ta",
    original_price_text: str | None = None,
    category: str | None = None,
) -> dict:
    """Render 4–5 cohesive 1080x1920 vertical scene frames for dynamic animated Reels.

    Strictly uses verified product facts only — never fabricates specs, ratings, reviews, or discounts.
    Leaves a dedicated lower safe area so burned Tamil/English ASS subtitles never cover key content
    or affiliate disclosures.
    """
    if not has_media_rights and block_without_rights:
        raise PermissionError("Media rights unavailable and workspace policy blocks text-only fallback.")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    bg_top, _, default_accent, _, default_label = PRESET_PALETTES.get(
        preset_key, PRESET_PALETTES["featured_product"]
    )
    header_label = "FEATURED PRODUCT" if (preset_key == "deal_of_the_day" and not is_verified_deal) else default_label
    accent_hex = _safe_hex(brand_primary_color, default_accent)
    secondary_hex = _safe_hex(brand_secondary_color, "#10B981")
    top_hex = _safe_hex(brand_bg_color, bg_top)
    margin = 68
    content_w = 1080 - margin * 2
    spec_items = [s.strip() for s in (specs or []) if s and s.strip()][:6]
    has_valid_image = bool(has_media_rights and product_image_path and Path(product_image_path).exists())
    used_text_only = not has_valid_image

    scenes: list[dict[str, str]] = []

    # Scene 1: Hero Reveal (prominent photo or polished spec emblem card + product title)
    c1, d1, bottom1 = _reel_shell(
        preset_key=preset_key,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        top_hex=top_hex,
        disclosure=disclosure,
        font_path=font_path,
    )
    hero_h = 840
    hero_box = (margin, 126, 1080 - margin, 126 + hero_h)
    if has_valid_image:
        if not _paste_product_photo(c1, d1, Path(product_image_path), hero_box, accent_hex=accent_hex):
            used_text_only = True
    if used_text_only:
        _draw_spec_showcase_card(
            c1,
            d1,
            hero_box,
            product_title=product_title,
            merchant=merchant,
            specs=spec_items[:4],
            accent_hex=accent_hex,
            secondary_hex=secondary_hex,
            font_path=font_path,
            language=language,
            category=category,
        )
    y1 = 126 + hero_h + 44
    m_lat, m_ta = _load_font_pair(font_path, 28, bold=True)
    _draw_mixed_text(d1, (margin, y1), merchant, fill=accent_hex, latin_font=m_lat, tamil_font=m_ta)
    y1 += 48
    t_lat, t_ta = _load_font_pair(font_path, 50, bold=True)
    for line in wrap_mixed_text(d1, product_title, t_lat, t_ta, content_w, max_lines=3):
        if y1 + 64 > bottom1:
            break
        _draw_mixed_text(d1, (margin, y1), line, fill="#F8FAFC", latin_font=t_lat, tamil_font=t_ta)
        y1 += 62
    p1 = out_dir / "scene_01_hero.png"
    c1.save(p1, format="PNG", optimize=True)
    scenes.append({"name": "hero", "path": str(p1)})

    # Scene 2: Price & Merchant Spotlight
    c2, d2, bottom2 = _reel_shell(
        preset_key=preset_key,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        top_hex=top_hex,
        disclosure=disclosure,
        font_path=font_path,
    )
    if has_valid_image and not used_text_only:
        _paste_product_photo(c2, d2, Path(product_image_path), (margin + 120, 142, 1080 - margin - 120, 682), accent_hex=accent_hex)
        y2 = 744
    else:
        _draw_rounded_card(
            c2,
            (margin, 210, 1080 - margin, 570),
            radius=30,
            fill_rgba=(13, 24, 46, 236),
            border_rgba=(*_hex_to_rgb(accent_hex), 120),
            border_width=2,
            shadow=True,
        )
        eb_lat, eb_ta = _load_font_pair(font_path, 26, bold=True)
        eb = "சரிபார்க்கப்பட்ட தயாரிப்பு" if language == "ta" else "VERIFIED LISTING"
        _draw_centered_mixed_text(d2, 540, 272, eb, fill=accent_hex, latin_font=eb_lat, tamil_font=eb_ta)
        ht_lat, ht_ta = _load_font_pair(font_path, 46, bold=True)
        ty = 342
        for line in wrap_mixed_text(d2, product_title, ht_lat, ht_ta, content_w - 96, max_lines=3):
            _draw_centered_mixed_text(d2, 540, ty, line, fill="#F8FAFC", latin_font=ht_lat, tamil_font=ht_ta)
            ty += 58
        y2 = 640

    lbl_lat, lbl_ta = _load_font_pair(font_path, 26, bold=True)
    price_eyebrow = (
        "தற்போதைய விலை விவரம்" if language == "ta" else "LISTING & PRICE CHECK"
    )
    _draw_mixed_text(d2, (margin, y2), price_eyebrow, fill="#94A3B8", latin_font=lbl_lat, tamil_font=lbl_ta)
    y2 += 48
    y2 = _draw_price_block(
        c2,
        d2,
        x=margin,
        y=y2,
        max_width=content_w,
        price_text=price_text,
        original_price_text=original_price_text,
        is_verified_deal=is_verified_deal,
        secondary_hex=secondary_hex,
        font_path=font_path,
        large=True,
    )
    y2 += 34
    if y2 + 90 <= bottom2:
        info_lat, info_ta = _load_font_pair(font_path, 28, bold=False)
        info_text = (
            f"விற்பனையாளர்: {merchant}" if language == "ta" else f"Storefront: {merchant}"
        )
        _draw_mixed_text(d2, (margin, y2), info_text, fill="#E2E8F0", latin_font=info_lat, tamil_font=info_ta)
        y2 += 46
        sub_note = (
            "விலை மற்றும் இருப்பு மாற்றத்திற்கு உட்பட்டது."
            if language == "ta"
            else "Prices and availability may change at checkout."
        )
        _draw_mixed_text(d2, (margin, y2), sub_note, fill="#94A3B8", latin_font=info_lat, tamil_font=info_ta)
    p2 = out_dir / "scene_02_price.png"
    c2.save(p2, format="PNG", optimize=True)
    scenes.append({"name": "price", "path": str(p2)})

    # Scene 3 (and optional Scene 4): Verified Specification Feature Cards
    if spec_items:
        chunks = [spec_items[:3]]
        if len(spec_items) > 3:
            chunks.append(spec_items[3:6])
        for s_idx, chunk in enumerate(chunks, start=1):
            cs, ds, bottoms = _reel_shell(
                preset_key=preset_key,
                header_label=header_label,
                brand_name=brand_name,
                accent_hex=accent_hex,
                secondary_hex=secondary_hex,
                top_hex=top_hex,
                disclosure=disclosure,
                font_path=font_path,
            )
            hl_lat, hl_ta = _load_font_pair(font_path, 44, bold=True)
            heading = (
                "சரிபார்க்கப்பட்ட சிறப்பம்சங்கள்"
                if language == "ta"
                else "Verified Key Highlights"
            )
            _draw_mixed_text(ds, (margin, 180), heading, fill="#F8FAFC", latin_font=hl_lat, tamil_font=hl_ta)
            ds.rounded_rectangle([margin, 250, margin + 150, 260], radius=5, fill=secondary_hex)

            cy = 320
            gap = 34
            max_card_area = bottoms - cy - 40
            card_h = min(260, max(168, (max_card_area - gap * (len(chunk) - 1)) // len(chunk)))
            sp_lat, sp_ta = _load_font_pair(font_path, 36, bold=True)
            idx_lat, idx_ta = _load_font_pair(font_path, 22, bold=True)

            for i, spec_text in enumerate(chunk):
                card_num = (s_idx - 1) * 3 + i + 1
                _draw_rounded_card(
                    cs,
                    (margin, cy, 1080 - margin, cy + card_h),
                    radius=26,
                    fill_rgba=(15, 27, 50, 238),
                    border_rgba=(*_hex_to_rgb(secondary_hex), 100),
                    border_width=2,
                    shadow=True,
                )
                _draw_check_icon(ds, margin + 52, cy + card_h // 2, 24, secondary_hex)
                _draw_mixed_text(
                    ds,
                    (margin + 104, cy + 32),
                    f"SPEC {card_num:02d}",
                    fill=accent_hex,
                    latin_font=idx_lat,
                    tamil_font=idx_ta,
                )
                lines = wrap_mixed_text(ds, spec_text, sp_lat, sp_ta, content_w - 140, max_lines=3)
                ty = cy + 72
                for line in lines:
                    _draw_mixed_text(ds, (margin + 104, ty), line, fill="#F8FAFC", latin_font=sp_lat, tamil_font=sp_ta)
                    ty += 48
                cy += card_h + gap

            ps = out_dir / f"scene_0{2 + s_idx}_specs_{s_idx}.png"
            cs.save(ps, format="PNG", optimize=True)
            scenes.append({"name": f"specs_{s_idx}", "path": str(ps)})

    # Final Scene: Clean Summary & CTA Card
    cf, df, bottomf = _reel_shell(
        preset_key=preset_key,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        top_hex=top_hex,
        disclosure=disclosure,
        font_path=font_path,
    )
    _draw_rounded_card(
        cf,
        (margin, 240, 1080 - margin, min(bottomf - 30, 1180)),
        radius=34,
        fill_rgba=(13, 24, 46, 240),
        border_rgba=(*_hex_to_rgb(accent_hex), 130),
        border_width=2,
        shadow=True,
    )
    _draw_spark_icon(df, 540, 345, 28, secondary_hex)
    ft_lat, ft_ta = _load_font_pair(font_path, 48, bold=True)
    fy = 415
    for line in wrap_mixed_text(df, product_title, ft_lat, ft_ta, content_w - 108, max_lines=3):
        _draw_centered_mixed_text(df, 540, fy, line, fill="#F8FAFC", latin_font=ft_lat, tamil_font=ft_ta)
        fy += 62

    fp_lat, fp_ta = _load_font_pair(font_path, 42, bold=True)
    is_restricted = "amazon" in (price_text or "").lower() and "check" in (price_text or "").lower()
    _draw_centered_mixed_text(
        df,
        540,
        fy + 30,
        price_text,
        fill="#FBBF24" if is_restricted else secondary_hex,
        latin_font=fp_lat,
        tamil_font=fp_ta,
    )

    cta_text = (
        "முழு விவரங்களை தளத்தில் பார்க்கவும்"
        if language == "ta"
        else "View full details on the storefront"
    )
    cta_lat, cta_ta = _load_font_pair(font_path, 30, bold=True)
    cta_w = min(content_w - 120, int(_measure_mixed_width(df, cta_text, cta_lat, cta_ta) + 84))
    cta_x0 = 540 - cta_w // 2
    cta_y0 = min(bottomf - 150, fy + 140)
    _draw_rounded_card(
        cf,
        (cta_x0, cta_y0, cta_x0 + cta_w, cta_y0 + 84),
        radius=18,
        fill_rgba=(*_hex_to_rgb(accent_hex), 235),
        border_rgba=(255, 255, 255, 90),
        border_width=2,
        shadow=False,
    )
    _draw_centered_mixed_text(df, 540, cta_y0 + 22, cta_text, fill="#FFFFFF", latin_font=cta_lat, tamil_font=cta_ta)

    pf = out_dir / f"scene_0{len(scenes) + 1}_cta.png"
    cf.save(pf, format="PNG", optimize=True)
    scenes.append({"name": "cta", "path": str(pf)})

    return {
        "scenes": scenes,
        "scene_count": len(scenes),
        "used_text_only_fallback": used_text_only,
        "raqm_enabled": check_raqm_support(),
        "header_label": header_label,
        "is_verified_deal": bool(is_verified_deal),
        "font_diagnostics": get_font_diagnostics(),
    }


def _showcase_shell(
    *,
    preset_key: str,
    header_label: str,
    brand_name: str,
    accent_hex: str,
    secondary_hex: str,
    top_hex: str,
    disclosure: str,
    font_path: str | None,
    stage_index: int,
    stage_count: int = 4,
) -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
    """Create a full-bleed 1080x1920 tech showcase frame shell (no subtitle gap; readable disclosure)."""
    width, height = 1080, 1920
    _, bg_bottom, _, _, _ = PRESET_PALETTES.get(preset_key, PRESET_PALETTES["featured_product"])
    canvas = _create_premium_backdrop(width, height, top_hex, bg_bottom, accent_hex, secondary_hex)
    draw = ImageDraw.Draw(canvas)
    margin = 68

    _draw_header_bar(
        canvas,
        draw,
        width=width,
        margin=margin,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        font_path=font_path,
    )

    # Minimal sleek progress indicator bar at top beneath header (no busy chrome)
    bar_y = 102
    gap = 12
    seg_w = (width - margin * 2 - gap * (stage_count - 1)) // stage_count
    for i in range(stage_count):
        sx0 = margin + i * (seg_w + gap)
        color = accent_hex if i <= stage_index else "#1E293B"
        draw.rounded_rectangle([sx0, bar_y, sx0 + seg_w, bar_y + 5], radius=3, fill=color)

    disc_top_y = _draw_disclosure_footer(
        canvas,
        draw,
        width=width,
        height=height,
        margin=margin,
        disclosure=disclosure,
        accent_hex=accent_hex,
        font_path=font_path,
        bottom_pad=42,
        max_lines=3,
        font_size=21,
    )
    return canvas, draw, disc_top_y - 36


def render_tech_showcase_frames(
    *,
    output_dir: str | Path,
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
    language: str = "ta",
    original_price_text: str | None = None,
    category: str | None = None,
) -> dict:
    """Render 4 cohesive 1080x1920 music-only tech showcase frames:

      1. reveal       (0-3s):  Cinematic product reveal & name
      2. hero_feature (3-8s):  Main verified product feature (or verified price spotlight)
      3. specs        (8-14s): Additional verified specification cards
      4. cta          (14-20s): Clean product showcase closing card, price & affiliate CTA

    Never fabricates specs, ratings, reviews, discounts, or unauthorized product images.
    """
    if not has_media_rights and block_without_rights:
        raise PermissionError("Media rights unavailable and workspace policy blocks text-only fallback.")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    bg_top, _, default_accent, _, default_label = PRESET_PALETTES.get(
        preset_key, PRESET_PALETTES["electronics_spotlight"]
    )
    header_label = "FEATURED PRODUCT" if (preset_key == "deal_of_the_day" and not is_verified_deal) else default_label
    accent_hex = _safe_hex(brand_primary_color, default_accent)
    secondary_hex = _safe_hex(brand_secondary_color, "#10B981")
    top_hex = _safe_hex(brand_bg_color, bg_top)
    margin = 68
    content_w = 1080 - margin * 2
    spec_items = [s.strip() for s in (specs or []) if s and s.strip()][:5]
    has_valid_image = bool(has_media_rights and product_image_path and Path(product_image_path).exists())
    used_text_only = not has_valid_image

    scenes: list[dict[str, str]] = []

    # ------------------------------------------------------------------
    # Scene 1 (0-3s): Cinematic Product Reveal & Name
    # ------------------------------------------------------------------
    c1, d1, b1 = _showcase_shell(
        preset_key=preset_key,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        top_hex=top_hex,
        disclosure=disclosure,
        font_path=font_path,
        stage_index=0,
    )
    hero_top = 154
    hero_h = 980
    hero_box = (margin, hero_top, 1080 - margin, hero_top + hero_h)
    if has_valid_image:
        if not _paste_product_photo(c1, d1, Path(product_image_path), hero_box, accent_hex=accent_hex):
            used_text_only = True
    if used_text_only:
        _draw_spec_showcase_card(
            c1,
            d1,
            hero_box,
            product_title=product_title,
            merchant=merchant,
            specs=spec_items[:4],
            accent_hex=accent_hex,
            secondary_hex=secondary_hex,
            font_path=font_path,
            language=language,
            category=category,
        )

    y1 = hero_top + hero_h + 62
    m_lat, m_ta = _load_font_pair(font_path, 28, bold=True)
    _draw_centered_mixed_text(d1, 540, y1, (merchant or "VERIFIED STORE").upper(), fill=accent_hex, latin_font=m_lat, tamil_font=m_ta)
    y1 += 54
    t_lat, t_ta = _load_font_pair(font_path, 58, bold=True)
    for line in wrap_mixed_text(d1, product_title, t_lat, t_ta, content_w - 20, max_lines=3):
        if y1 + 72 > b1:
            break
        _draw_centered_mixed_text(d1, 540, y1, line, fill="#F8FAFC", latin_font=t_lat, tamil_font=t_ta)
        y1 += 72
    p1 = out_dir / "showcase_01_reveal.png"
    c1.save(p1, format="PNG", optimize=True)
    scenes.append({"name": "reveal", "window": "0-3s", "path": str(p1)})

    # ------------------------------------------------------------------
    # Scene 2 (3-8s): Main Verified Product Feature Spotlight
    # ------------------------------------------------------------------
    c2, d2, b2 = _showcase_shell(
        preset_key=preset_key,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        top_hex=top_hex,
        disclosure=disclosure,
        font_path=font_path,
        stage_index=1,
    )
    if has_valid_image and not used_text_only:
        _paste_product_photo(c2, d2, Path(product_image_path), (margin + 80, 166, 1080 - margin - 80, 746), accent_hex=accent_hex)
        card_top = 810
    else:
        card_top = 340

    main_feature = spec_items[0] if spec_items else None
    if main_feature:
        card_h = min(680, b2 - card_top - 40)
        _draw_rounded_card(
            c2,
            (margin, card_top, 1080 - margin, card_top + card_h),
            radius=34,
            fill_rgba=(13, 24, 46, 242),
            border_rgba=(*_hex_to_rgb(secondary_hex), 135),
            border_width=2,
            shadow=True,
        )
        _draw_check_icon(d2, 540, card_top + 96, 36, secondary_hex)
        eb_lat, eb_ta = _load_font_pair(font_path, 26, bold=True)
        eyebrow = "முக்கிய சிறப்பம்சம்" if language == "ta" else "KEY VERIFIED FEATURE"
        _draw_centered_mixed_text(d2, 540, card_top + 162, eyebrow, fill=accent_hex, latin_font=eb_lat, tamil_font=eb_ta)

        ft_lat, ft_ta = _load_font_pair(font_path, 52, bold=True)
        fy = card_top + 236
        for line in wrap_mixed_text(d2, main_feature, ft_lat, ft_ta, content_w - 110, max_lines=4):
            _draw_centered_mixed_text(d2, 540, fy, line, fill="#F8FAFC", latin_font=ft_lat, tamil_font=ft_ta)
            fy += 68
    else:
        # Honest fallback: verified price & merchant spotlight when no spec bullets exist
        lbl_lat, lbl_ta = _load_font_pair(font_path, 28, bold=True)
        eb = "தற்போதைய விலை விவரம்" if language == "ta" else "VERIFIED LISTING PRICE"
        _draw_centered_mixed_text(d2, 540, card_top + 40, eb, fill="#94A3B8", latin_font=lbl_lat, tamil_font=lbl_ta)
        _draw_price_block(
            c2,
            d2,
            x=margin,
            y=card_top + 108,
            max_width=content_w,
            price_text=price_text,
            original_price_text=original_price_text,
            is_verified_deal=is_verified_deal,
            secondary_hex=secondary_hex,
            font_path=font_path,
            large=True,
        )
    p2 = out_dir / "showcase_02_feature.png"
    c2.save(p2, format="PNG", optimize=True)
    scenes.append({"name": "hero_feature", "window": "3-8s", "path": str(p2)})

    # ------------------------------------------------------------------
    # Scene 3 (8-14s): Additional Verified Specifications
    # ------------------------------------------------------------------
    c3, d3, b3 = _showcase_shell(
        preset_key=preset_key,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        top_hex=top_hex,
        disclosure=disclosure,
        font_path=font_path,
        stage_index=2,
    )
    hl_lat, hl_ta = _load_font_pair(font_path, 48, bold=True)
    heading = "சரிபார்க்கப்பட்ட விவரங்கள்" if language == "ta" else "Verified Specifications"
    _draw_mixed_text(d3, (margin, 178), heading, fill="#F8FAFC", latin_font=hl_lat, tamil_font=hl_ta)
    d3.rounded_rectangle([margin, 252, margin + 170, 262], radius=5, fill=secondary_hex)

    extra_specs = spec_items[1:5] if len(spec_items) > 1 else spec_items[:3]
    if extra_specs:
        cy = 326
        gap = 34
        avail = b3 - cy - 50
        card_h = min(280, max(168, (avail - gap * (len(extra_specs) - 1)) // len(extra_specs)))
        sp_lat, sp_ta = _load_font_pair(font_path, 38, bold=True)
        num_lat, num_ta = _load_font_pair(font_path, 22, bold=True)
        for idx, item in enumerate(extra_specs, start=1):
            _draw_rounded_card(
                c3,
                (margin, cy, 1080 - margin, cy + card_h),
                radius=28,
                fill_rgba=(15, 27, 50, 240),
                border_rgba=(*_hex_to_rgb(secondary_hex), 108),
                border_width=2,
                shadow=True,
            )
            _draw_check_icon(d3, margin + 54, cy + card_h // 2, 24, secondary_hex)
            _draw_mixed_text(
                d3,
                (margin + 108, cy + 30),
                f"SPEC {idx:02d}",
                fill=accent_hex,
                latin_font=num_lat,
                tamil_font=num_ta,
            )
            lines = wrap_mixed_text(d3, item, sp_lat, sp_ta, content_w - 148, max_lines=3)
            ty = cy + 72
            for line in lines:
                _draw_mixed_text(d3, (margin + 108, ty), line, fill="#F8FAFC", latin_font=sp_lat, tamil_font=sp_ta)
                ty += 50
            cy += card_h + gap
    else:
        # Honest merchant & availability card if no extra specs exist
        _draw_rounded_card(
            c3,
            (margin, 380, 1080 - margin, 820),
            radius=32,
            fill_rgba=(13, 24, 46, 238),
            border_rgba=(*_hex_to_rgb(accent_hex), 120),
            border_width=2,
            shadow=True,
        )
        _draw_spark_icon(d3, 540, 490, 28, accent_hex)
        m2_lat, m2_ta = _load_font_pair(font_path, 42, bold=True)
        _draw_centered_mixed_text(d3, 540, 560, merchant, fill="#F8FAFC", latin_font=m2_lat, tamil_font=m2_ta)
        sub_lat, sub_ta = _load_font_pair(font_path, 28, bold=False)
        note = (
            "விலையும் இருப்பும் அதிகாரப்பூர்வ தளத்தில் சரிபார்க்கவும்."
            if language == "ta"
            else "Check live stock & full details on the storefront."
        )
        ny = 640
        for line in wrap_mixed_text(d3, note, sub_lat, sub_ta, content_w - 120, max_lines=2):
            _draw_centered_mixed_text(d3, 540, ny, line, fill="#CBD5E1", latin_font=sub_lat, tamil_font=sub_ta)
            ny += 40

    p3 = out_dir / "showcase_03_specs.png"
    c3.save(p3, format="PNG", optimize=True)
    scenes.append({"name": "specs", "window": "8-14s", "path": str(p3)})

    # ------------------------------------------------------------------
    # Scene 4 (14-20s): Product Showcase Recap, Price & Affiliate CTA
    # ------------------------------------------------------------------
    c4, d4, b4 = _showcase_shell(
        preset_key=preset_key,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        top_hex=top_hex,
        disclosure=disclosure,
        font_path=font_path,
        stage_index=3,
    )
    if has_valid_image and not used_text_only:
        _paste_product_photo(c4, d4, Path(product_image_path), (margin + 150, 178, 1080 - margin - 150, 698), accent_hex=accent_hex)
        recap_top = 758
    else:
        recap_top = 290

    card_bottom = min(b4 - 40, recap_top + 690)
    _draw_rounded_card(
        c4,
        (margin, recap_top, 1080 - margin, card_bottom),
        radius=34,
        fill_rgba=(13, 24, 46, 242),
        border_rgba=(*_hex_to_rgb(accent_hex), 135),
        border_width=2,
        shadow=True,
    )
    ry = recap_top + 54
    rt_lat, rt_ta = _load_font_pair(font_path, 46, bold=True)
    for line in wrap_mixed_text(d4, product_title, rt_lat, rt_ta, content_w - 96, max_lines=3):
        _draw_centered_mixed_text(d4, 540, ry, line, fill="#F8FAFC", latin_font=rt_lat, tamil_font=rt_ta)
        ry += 58
    ry += 28

    _draw_price_block(
        c4,
        d4,
        x=margin + 44,
        y=ry,
        max_width=content_w - 88,
        price_text=price_text,
        original_price_text=original_price_text,
        is_verified_deal=is_verified_deal,
        secondary_hex=secondary_hex,
        font_path=font_path,
        large=True,
    )

    cta_text = (
        "இணைப்பு வழியே விவரங்களைப் பார்க்க"
        if language == "ta"
        else "Check Details via Link"
    )
    cta_lat, cta_ta = _load_font_pair(font_path, 32, bold=True)
    cta_w = min(content_w - 110, int(_measure_mixed_width(d4, cta_text, cta_lat, cta_ta) + 92))
    cta_x0 = 540 - cta_w // 2
    cta_y0 = card_bottom - 134
    _draw_rounded_card(
        c4,
        (cta_x0, cta_y0, cta_x0 + cta_w, cta_y0 + 88),
        radius=20,
        fill_rgba=(*_hex_to_rgb(accent_hex), 240),
        border_rgba=(255, 255, 255, 100),
        border_width=2,
        shadow=False,
    )
    _draw_centered_mixed_text(d4, 540, cta_y0 + 24, cta_text, fill="#FFFFFF", latin_font=cta_lat, tamil_font=cta_ta)

    p4 = out_dir / "showcase_04_cta.png"
    c4.save(p4, format="PNG", optimize=True)
    scenes.append({"name": "cta", "window": "14-20s", "path": str(p4)})

    return {
        "scenes": scenes,
        "scene_count": len(scenes),
        "used_text_only_fallback": used_text_only,
        "raqm_enabled": check_raqm_support(),
        "header_label": header_label,
        "is_verified_deal": bool(is_verified_deal),
        "font_diagnostics": get_font_diagnostics(),
        "structure": "0-3s reveal | 3-8s hero_feature | 8-14s specs | 14-20s cta",
    }

