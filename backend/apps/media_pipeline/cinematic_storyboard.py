"""Premium Cinematic V2 multi-layer RGBA storyboard generator (1080x1920).

Architecture:
Generates genuinely distinct per-scene lighting, architectural geometry,
prominent floating product cutouts with soft multi-layer contact shadows & rim glow,
full-title intelligent multiline wrapping, bold high-contrast typography, numbered
specification cards, and an elevated closing CTA — all strictly inside Instagram
Reels 9:16 safe margins.

Per-scene layers exported for independent FFmpeg animation:
  1. layer_{i}_bg.png        (1240x2204 scene-specific architectural lighting plate)
  2. layer_{i}_subj.png      (1080x1920 crisp RGBA product hero / macro detail + soft shadow + rim glow)
  3. layer_{i}_hud.png       (1080x1920 crisp RGBA typography, progress chrome, spec cards, CTA, IG-safe disclosure)
  4. showcase_{i}_{name}.png (1080x1920 flattened preview composite for inspection & visual regression)
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFilter

from .image_renderer import (
    _create_premium_backdrop,
    _draw_centered_mixed_text,
    _draw_check_icon,
    _draw_mixed_text,
    _draw_price_block,
    _draw_rounded_card,
    _draw_spark_icon,
    _hex_to_rgb,
    _load_font_pair,
    _measure_mixed_width,
    _safe_hex,
    check_raqm_support,
    get_font_diagnostics,
    wrap_mixed_text,
)
from .templates_library import resolve_cinematic_template

RENDERER_VERSION = "premium_cinematic_v2"

REEL_W = 1080
REEL_H = 1920
BG_W = 1240
BG_H = 2204

# Conservative Instagram Reels 9:16 safe margins
IG_SAFE_LEFT = 64
IG_SAFE_RIGHT = 64
IG_SAFE_TOP = 140
IG_SAFE_BOTTOM_CHROME = 200  # y >= 1720 reserved for IG caption / audio ticker


def _sha256_prefix(path: Path, length: int = 12) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:length]


def _clean_full_title(title: str, max_chars: int = 180) -> str:
    """Preserve full verified product name for multiline wrapping (no aggressive 66-char truncation)."""
    cleaned = " ".join((title or "").split())
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[: max_chars - 1].rsplit(" ", 1)[0].rstrip(" ,-|/")
    return f"{cut}..." if cut else f"{cleaned[: max_chars - 3]}..."


def _fit_font_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    font_path: str | None,
    max_width: int,
    max_lines: int,
    start_size: int,
    min_size: int = 26,
    bold: bool = True,
) -> tuple[Any, Any, list[str], int]:
    """Auto-scale font smoothly down until the full mixed Tamil/English text wraps without ellipsis."""
    size = start_size
    while size >= min_size:
        lat_f, ta_f = _load_font_pair(font_path, size, bold=bold)
        lines = wrap_mixed_text(draw, text, lat_f, ta_f, max_width, max_lines=max_lines)
        if not lines or not lines[-1].endswith("...") or size == min_size:
            return lat_f, ta_f, lines, size
        size -= 3
    lat_f, ta_f = _load_font_pair(font_path, min_size, bold=bold)
    return lat_f, ta_f, wrap_mixed_text(draw, text, lat_f, ta_f, max_width, max_lines=max_lines), min_size


def _shift_hex(hex_color: str, factor: float) -> str:
    r, g, b = _hex_to_rgb(hex_color, (16, 28, 52))
    nr = max(0, min(255, int(round(r * factor))))
    ng = max(0, min(255, int(round(g * factor))))
    nb = max(0, min(255, int(round(b * factor))))
    return f"#{nr:02X}{ng:02X}{nb:02X}"


def _blend_hex(hex_a: str, hex_b: str, t: float) -> str:
    a = _hex_to_rgb(hex_a, (10, 18, 34))
    b = _hex_to_rgb(hex_b, (59, 130, 246))
    clamped = max(0.0, min(1.0, t))
    nr = int(round(a[0] + (b[0] - a[0]) * clamped))
    ng = int(round(a[1] + (b[1] - a[1]) * clamped))
    nb = int(round(a[2] + (b[2] - a[2]) * clamped))
    return f"#{nr:02X}{ng:02X}{nb:02X}"


def _draw_template_background_plate(
    *,
    template: dict[str, Any],
    accent_hex: str,
    secondary_hex: str,
    bg_hex: str,
    scene_idx: int,
) -> Image.Image:
    """Render genuinely distinct per-scene architectural lighting & backdrop plates at 1240x2204.

    Each of the 4 scenes uses its own gradient bias, spotlight geometry, rim energy, and stage floor:
      - Scene 0 (Reveal):       Overhead theatrical spotlight cone + glowing horizon pedestal
      - Scene 1 (Hero Feature): High-contrast diagonal split wash + dual side rim arcs + optical grid
      - Scene 2 (Specs):        Blueprint precision matrix + cool top glow + vertical column rhythm
      - Scene 3 (CTA):          Converging commercial launch rays + deep radial hero halo + stage bar
    """
    geom = template["geometry"]
    is_light = bool(template.get("is_light"))
    acc = _hex_to_rgb(accent_hex, (59, 130, 246))
    sec = _hex_to_rgb(secondary_hex, (16, 185, 129))

    # Vary gradient color balance noticeably across scenes while staying cohesive with brand/template
    if is_light:
        scene_stops = [
            ("#FFFFFF", "#E2E8F0"),
            ("#F1F5F9", "#DBEAFE"),
            ("#ECFEFF", "#E2E8F0"),
            ("#F8FAFC", "#CBD5E1"),
        ]
        bg_top, bg_bot = scene_stops[scene_idx % 4]
    else:
        base_top = bg_hex
        base_bot = template["bg_bottom"]
        scene_stops = [
            (_shift_hex(base_top, 0.85), _blend_hex(base_bot, accent_hex, 0.24)),
            (_blend_hex(base_top, accent_hex, 0.22), _shift_hex(base_bot, 0.90)),
            (_blend_hex(base_top, secondary_hex, 0.20), _blend_hex(base_bot, "#060D1A", 0.35)),
            (_blend_hex(base_top, accent_hex, 0.16), _blend_hex(base_bot, secondary_hex, 0.28)),
        ]
        bg_top, bg_bot = scene_stops[scene_idx % 4]

    plate = _create_premium_backdrop(BG_W, BG_H, bg_top, bg_bot, accent_hex, secondary_hex).convert("RGBA")

    # Sharp architectural graphics layer (not heavily blurred, so scenes read crisp & distinct)
    sharp = Image.new("RGBA", (BG_W, BG_H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sharp)

    # Soft volumetric lighting layer
    glow = Image.new("RGBA", (BG_W, BG_H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)

    if scene_idx == 0:
        # SCENE 1 — Dramatic overhead spotlight cone + circular rim halo + studio pedestal horizon
        gd.polygon(
            [(BG_W // 2 - 110, 0), (BG_W // 2 + 110, 0), (BG_W - 20, 1440), (20, 1440)],
            fill=(*acc, 78 if not is_light else 48),
        )
        gd.ellipse([110, 320, BG_W - 110, 1260], fill=(*sec, 54 if not is_light else 36))
        gd.ellipse([160, 1140, BG_W - 160, 1340], fill=(*acc, 96 if not is_light else 64))
        # Crisp stage horizon ellipse ring & studio floor plane
        sd.rectangle([0, 1255, BG_W, BG_H], fill=(226, 232, 240, 150) if is_light else (4, 8, 18, 115))
        sd.line([(0, 1255), (BG_W, 1255)], fill=(*acc, 125), width=3)
        sd.ellipse([190, 1185, BG_W - 190, 1320], outline=(*sec, 135), width=3)
        sd.ellipse([260, 1210, BG_W - 260, 1295], outline=(255, 255, 255, 85 if not is_light else 130), width=2)

    elif scene_idx == 1:
        # SCENE 2 — Angled commercial energy slash + macro loupe halo + optical grid
        gd.polygon([(0, 0), (BG_W, 0), (BG_W, 640), (0, 1080)], fill=(*sec, 62 if not is_light else 40))
        gd.polygon([(0, 1180), (BG_W, 820), (BG_W, 1540), (0, 1860)], fill=(*acc, 66 if not is_light else 42))
        # Precision angled light slashes
        sd.polygon([(0, 920), (BG_W, 560), (BG_W, 608), (0, 968)], fill=(*acc, 72))
        sd.polygon([(0, 988), (BG_W, 628), (BG_W, 640), (0, 1000)], fill=(*sec, 95))
        # Precision optical framing rings around upper product zone
        sd.ellipse([155, 220, BG_W - 155, 1100], outline=(*sec, 68), width=2)
        sd.ellipse([225, 290, BG_W - 225, 1030], outline=(*acc, 50), width=2)
        # Subtle precision grid
        grid_col = (*sec, 22) if not is_light else (15, 23, 42, 16)
        for gx in range(70, BG_W, 90):
            sd.line([(gx, 0), (gx, 1180)], fill=grid_col, width=1)
        for gy in range(70, 1180, 90):
            sd.line([(0, gy), (BG_W, gy)], fill=grid_col, width=1)

    elif scene_idx == 2:
        # SCENE 3 — Architectural blueprint columns + dual vertical energy rails + upper halo
        gd.ellipse([210, 140, BG_W - 210, 920], fill=(*acc, 70 if not is_light else 42))
        gd.ellipse([-120, 1080, 560, 1780], fill=(*sec, 52))
        gd.ellipse([BG_W - 560, 1140, BG_W + 120, 1860], fill=(*acc, 48))
        # Vertical architectural columns
        col_fill = (255, 255, 255, 9) if not is_light else (15, 23, 42, 9)
        for cx in range(110, BG_W - 80, 190):
            sd.rectangle([cx, 0, cx + 82, BG_H], fill=col_fill)
        # Horizontal scan rule separating product hero and spec deck
        sd.line([(0, 825), (BG_W, 825)], fill=(*sec, 130), width=3)
        sd.line([(80, 840), (BG_W - 80, 840)], fill=(*acc, 75), width=1)
        # Side neon accent rails
        sd.rectangle([0, 260, 10, 1680], fill=(*sec, 150))
        sd.rectangle([BG_W - 10, 260, BG_W, 1680], fill=(*acc, 150))

    else:
        # SCENE 4 — Converging commercial launch beams + rich glowing podium behind closing CTA
        gd.polygon([(0, 0), (360, 0), (BG_W // 2 + 120, 1040), (BG_W // 2 - 220, 1040)], fill=(*acc, 72))
        gd.polygon([(BG_W - 360, 0), (BG_W, 0), (BG_W // 2 + 220, 1040), (BG_W // 2 - 120, 1040)], fill=(*sec, 62))
        gd.ellipse([140, 260, BG_W - 140, 1080], fill=(*acc, 64))
        gd.ellipse([180, 1280, BG_W - 180, 1960], fill=(*sec, 62))
        # Concentric launch halo arcs centered behind hero product
        sd.ellipse([150, 230, BG_W - 150, 1110], outline=(*acc, 78), width=3)
        sd.ellipse([240, 320, BG_W - 240, 1020], outline=(*sec, 58), width=2)
        sd.line([(0, 910), (BG_W, 910)], fill=(*acc, 105), width=2)

    # Template-specific signature geometry retained across all 15 templates
    if geom == "studio_cyclorama":
        sd.rectangle([0, int(BG_H * 0.56), BG_W, BG_H], fill=(226, 232, 240, 120))
    elif geom == "luxury_double_gold":
        sd.rectangle([48, 48, BG_W - 48, BG_H - 48], outline=(*acc, 120), width=3)
        sd.rectangle([68, 68, BG_W - 68, BG_H - 68], outline=(*sec, 60), width=1)
    elif geom == "cyber_hud_brackets":
        for gx in range(100, BG_W, 120):
            sd.line([(gx, 0), (gx, BG_H)], fill=(*sec, 18), width=1)
    elif geom == "kinetic_diagonal_slash":
        sd.polygon([(BG_W - 260, 0), (BG_W, 0), (BG_W, 420), (BG_W - 520, 420)], fill=(*acc, 60))

    # Diagonal soft specular sheen sweeping gently across different position per scene
    sweep_x = 120 + scene_idx * 240
    gd.polygon(
        [(sweep_x, 0), (sweep_x + 220, 0), (max(0, sweep_x - 360), BG_H), (max(0, sweep_x - 580), BG_H)],
        fill=(255, 255, 255, 28 if not is_light else 58),
    )

    glow = glow.filter(ImageFilter.GaussianBlur(radius=46))
    combined = Image.alpha_composite(plate, glow)
    combined = Image.alpha_composite(combined, sharp)
    return combined.convert("RGBA")


def _prepare_subject_layer(
    *,
    image_path: Path | None,
    shadow_path: Path | None,
    target_box: tuple[int, int, int, int],
    template: dict[str, Any],
    accent_hex: str,
    secondary_hex: str,
    scene_idx: int = 0,
) -> Image.Image:
    """Create high-impact transparent 1080x1920 product hero layer with rim light & realistic shadows."""
    layer = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    if not image_path or not image_path.exists():
        return layer

    x0, y0, x1, y1 = target_box
    bw = max(64, x1 - x0)
    bh = max(64, y1 - y0)
    is_light = bool(template.get("is_light"))
    acc_rgb = _hex_to_rgb(accent_hex, (59, 130, 246))
    sec_rgb = _hex_to_rgb(secondary_hex, (16, 185, 129))

    with Image.open(image_path) as raw:
        subj = raw.convert("RGBA")

    has_alpha = subj.getchannel("A").getextrema()[0] < 245
    # Fill target zone prominently (96% fit) without distorting product proportions
    ratio = min((bw * 0.96) / max(1, subj.width), (bh * 0.96) / max(1, subj.height))
    nw = max(1, int(round(subj.width * ratio)))
    nh = max(1, int(round(subj.height * ratio)))
    resized = subj.resize((nw, nh), Image.Resampling.LANCZOS)

    px = x0 + (bw - nw) // 2
    py = y0 + (bh - nh) // 2

    if has_alpha:
        # 1. Soft colored rim backlight behind transparent product cutout for commercial pop
        rim = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
        rim_d = ImageDraw.Draw(rim)
        pad_r = 28
        rim_color = sec_rgb if scene_idx % 2 == 1 else acc_rgb
        rim_d.ellipse(
            [px - pad_r, py - pad_r // 2, px + nw + pad_r, py + nh + pad_r // 2],
            fill=(*rim_color, 72 if not is_light else 36),
        )
        # Soft elliptical studio contact shadow directly under product base
        sh_w = int(nw * 0.78)
        sh_h = max(24, min(68, int(nh * 0.10)))
        sh_x0 = px + (nw - sh_w) // 2
        sh_y0 = min(REEL_H - 12, py + nh - sh_h // 3)
        rim_d.ellipse([sh_x0, sh_y0, sh_x0 + sh_w, sh_y0 + sh_h], fill=(0, 0, 0, 145 if not is_light else 95))
        rim = rim.filter(ImageFilter.GaussianBlur(radius=28))
        layer = Image.alpha_composite(layer, rim)

        # 2. Silhouette drop shadow
        if shadow_path and shadow_path.exists():
            with Image.open(shadow_path) as sh_raw:
                sh_res = sh_raw.convert("RGBA").resize((nw, nh), Image.Resampling.LANCZOS)
                layer.paste(sh_res, (px + 4, py + 24), sh_res)
        else:
            sh_mask = resized.getchannel("A").filter(ImageFilter.GaussianBlur(radius=20))
            sh_fill = Image.new("RGBA", (nw, nh), (0, 0, 0, 130))
            layer.paste(sh_fill, (px + 4, py + 22), sh_mask)

        # 3. Crisp product cutout
        layer.paste(resized, (px, py), resized)
    else:
        # Elevated framed photographic showcase card for opaque authorized product photos
        # (never stretches, never alters pixels when allow_modification=False)
        frame_pad = 16
        fx0, fy0 = max(20, px - frame_pad), max(20, py - frame_pad)
        fx1, fy1 = min(REEL_W - 20, px + nw + frame_pad), min(REEL_H - 20, py + nh + frame_pad)

        # Backlight glow under the framed card
        glow = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
        glow_col = sec_rgb if scene_idx % 2 == 1 else acc_rgb
        ImageDraw.Draw(glow).rounded_rectangle(
            [fx0 - 12, fy0 - 8, fx1 + 12, fy1 + 18],
            radius=38,
            fill=(*glow_col, 78 if not is_light else 38),
        )
        glow = glow.filter(ImageFilter.GaussianBlur(radius=26))
        layer = Image.alpha_composite(layer, glow)

        _draw_rounded_card(
            layer,
            (fx0, fy0, fx1, fy1),
            radius=30,
            fill_rgba=(255, 255, 255, 248) if is_light else (10, 18, 36, 244),
            border_rgba=(*acc_rgb, 185),
            border_width=3,
            shadow=True,
        )
        mask = Image.new("L", (nw, nh), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, nw, nh], radius=22, fill=255)
        layer.paste(resized, (px, py), mask)

        # Subtle specular corner accent brackets on the frame
        ad = ImageDraw.Draw(layer)
        bk = 28
        b_col = (*sec_rgb, 235)
        for (bx, by, dx, dy) in (
            (fx0 - 4, fy0 - 4, bk, bk),
            (fx1 + 4, fy0 - 4, -bk, bk),
            (fx0 - 4, fy1 + 4, bk, -bk),
            (fx1 + 4, fy1 + 4, -bk, -bk),
        ):
            ad.line([(bx, by), (bx + dx, by)], fill=b_col, width=4)
            ad.line([(bx, by), (bx, by + dy)], fill=b_col, width=4)

    return layer


def _draw_shadowed_mixed_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    *,
    fill: str,
    latin_font: Any,
    tamil_font: Any,
    is_light: bool = False,
) -> None:
    if not is_light:
        _draw_mixed_text(
            draw,
            (xy[0] + 2, xy[1] + 3),
            text,
            fill="#020617",
            latin_font=latin_font,
            tamil_font=tamil_font,
        )
    _draw_mixed_text(draw, xy, text, fill=fill, latin_font=latin_font, tamil_font=tamil_font)


def _draw_hud_chrome(
    hud: Image.Image,
    draw: ImageDraw.ImageDraw,
    *,
    template: dict[str, Any],
    header_label: str,
    brand_name: str,
    accent_hex: str,
    secondary_hex: str,
    disclosure: str,
    font_path: str | None,
    stage_index: int,
    stage_count: int = 4,
) -> int:
    """Draw locked IG-safe HUD frame, bold stage progress indicator, brand row, and readable disclosure."""
    is_light = bool(template.get("is_light"))
    geom = template["geometry"]
    acc_rgb = _hex_to_rgb(accent_hex, (59, 130, 246))
    sec_rgb = _hex_to_rgb(secondary_hex, (16, 185, 129))
    text_muted = template["text_muted"]

    # Top accent ribbon
    draw.rectangle([0, 0, REEL_W // 2, 10], fill=accent_hex)
    draw.rectangle([REEL_W // 2, 0, REEL_W, 10], fill=secondary_hex)

    if geom == "luxury_double_gold":
        draw.rectangle([28, 28, REEL_W - 28, REEL_H - 28], outline=(*acc_rgb, 180), width=2)
        draw.rectangle([40, 40, REEL_W - 40, REEL_H - 40], outline=(*sec_rgb, 90), width=1)
    elif geom == "cyber_hud_brackets":
        bk = 42
        t_col = (*acc_rgb, 225)
        for (bx, by, dx, dy) in (
            (46, IG_SAFE_TOP - 18, bk, bk),
            (REEL_W - 46, IG_SAFE_TOP - 18, -bk, bk),
            (46, REEL_H - IG_SAFE_BOTTOM_CHROME + 18, bk, -bk),
            (REEL_W - 46, REEL_H - IG_SAFE_BOTTOM_CHROME + 18, -bk, -bk),
        ):
            draw.line([(bx, by), (bx + dx, by)], fill=t_col, width=4)
            draw.line([(bx, by), (bx, by + dy)], fill=t_col, width=4)

    # Progress bar inside IG safe top margin
    bar_y = IG_SAFE_TOP
    gap = 10
    seg_w = (REEL_W - IG_SAFE_LEFT - IG_SAFE_RIGHT - gap * (stage_count - 1)) // stage_count
    inactive_bar = (203, 213, 225, 170) if is_light else (51, 65, 85, 190)
    for i in range(stage_count):
        sx0 = IG_SAFE_LEFT + i * (seg_w + gap)
        fill_col = secondary_hex if i == stage_index else (accent_hex if i < stage_index else inactive_bar)
        draw.rounded_rectangle([sx0, bar_y, sx0 + seg_w, bar_y + 7], radius=4, fill=fill_col)

    # Stage eyebrow + brand mark
    tag_y = bar_y + 20
    draw.rounded_rectangle([IG_SAFE_LEFT, tag_y + 5, IG_SAFE_LEFT + 8, tag_y + 29], radius=3, fill=secondary_hex)
    tag_lat, tag_ta = _load_font_pair(font_path, 23, bold=True)
    _draw_mixed_text(
        draw,
        (IG_SAFE_LEFT + 18, tag_y),
        f"{header_label[:24]}  ·  0{stage_index + 1}/0{stage_count}",
        fill=accent_hex,
        latin_font=tag_lat,
        tamil_font=tag_ta,
    )
    wm_text = (brand_name or "AffiliatePilot AI").strip()[:28]
    wm_lat, wm_ta = _load_font_pair(font_path, 22, bold=True)
    wm_w = _measure_mixed_width(draw, wm_text, wm_lat, wm_ta)
    _draw_mixed_text(
        draw,
        (REEL_W - IG_SAFE_RIGHT - wm_w, tag_y),
        wm_text,
        fill=text_muted,
        latin_font=wm_lat,
        tamil_font=wm_ta,
    )

    # IG-safe affiliate disclosure anchored cleanly above Reels bottom chrome
    content_w = REEL_W - IG_SAFE_LEFT - IG_SAFE_RIGHT
    disc_lat, disc_ta = _load_font_pair(font_path, 21, bold=False)
    disc_lines = wrap_mixed_text(draw, disclosure, disc_lat, disc_ta, content_w - 36, max_lines=3)
    disc_top = REEL_H - IG_SAFE_BOTTOM_CHROME - (len(disc_lines) * 30 + 22 if disc_lines else 0)
    if disc_lines:
        _draw_rounded_card(
            hud,
            (IG_SAFE_LEFT, disc_top, REEL_W - IG_SAFE_RIGHT, REEL_H - IG_SAFE_BOTTOM_CHROME),
            radius=14,
            fill_rgba=(241, 245, 249, 238) if is_light else (5, 10, 22, 236),
            border_rgba=(*acc_rgb, 110),
            border_width=1,
            shadow=False,
        )
        cy = disc_top + 11
        disc_color = "#1E293B" if is_light else "#E2E8F0"
        for ln in disc_lines:
            _draw_mixed_text(draw, (IG_SAFE_LEFT + 18, cy), ln, fill=disc_color, latin_font=disc_lat, tamil_font=disc_ta)
            cy += 30
    return disc_top - 22


def render_cinematic_storyboard_layers(
    *,
    output_dir: str | Path,
    template_id: str,
    product_title: str,
    merchant: str,
    price_text: str,
    disclosure: str,
    has_media_rights: bool,
    block_without_rights: bool = False,
    product_image_path: str | Path | None = None,
    product_closeup_path: str | Path | None = None,
    product_shadow_path: str | Path | None = None,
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
    scene_overrides: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Generate 4 Premium Cinematic V2 RGBA commercial storyboard scenes (bg + subject + HUD)."""
    if not has_media_rights and block_without_rights:
        raise PermissionError("Authorized product media is required to render a cinematic video.")

    tpl = resolve_cinematic_template(template_id)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    accent_hex = _safe_hex(brand_primary_color, tpl["accent"])
    secondary_hex = _safe_hex(brand_secondary_color, tpl["secondary"])
    bg_hex = _safe_hex(brand_bg_color, tpl["bg_top"])
    is_light = bool(tpl.get("is_light"))
    text_primary = tpl["text_primary"]
    text_muted = tpl["text_muted"]
    header_label = tpl["eyebrow"]
    if tpl["id"] in ("deal_of_the_day", "energetic_beat_sync") and not is_verified_deal:
        header_label = "FEATURED PRODUCT"

    img_path = Path(product_image_path) if (has_media_rights and product_image_path and Path(product_image_path).exists()) else None
    closeup_path = (
        Path(product_closeup_path)
        if (has_media_rights and product_closeup_path and Path(product_closeup_path).exists())
        else img_path
    )
    shadow_path = Path(product_shadow_path) if (product_shadow_path and Path(product_shadow_path).exists()) else None
    used_text_only = img_path is None

    full_title = _clean_full_title(product_title, max_chars=180)
    spec_items = [s.strip() for s in (specs or []) if s and s.strip()][:5]
    overrides = scene_overrides or {}
    content_w = REEL_W - IG_SAFE_LEFT - IG_SAFE_RIGHT
    card_fill = (255, 255, 255, 238) if is_light else (10, 19, 38, 234)
    acc_rgb = _hex_to_rgb(accent_hex, (59, 130, 246))
    sec_rgb = _hex_to_rgb(secondary_hex, (16, 185, 129))

    scenes_out: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # SCENE 1 (0–3s): Large Hero Product Reveal + Full Bold Multiline Title
    # ------------------------------------------------------------------
    s1_ov = overrides.get("reveal", {})
    s1_hook_title = _clean_full_title(s1_ov.get("headline") or full_title, 180)
    s1_sub = s1_ov.get("subline") or ((merchant or "VERIFIED PICK").upper())

    bg1 = _draw_template_background_plate(
        template=tpl, accent_hex=accent_hex, secondary_hex=secondary_hex, bg_hex=bg_hex, scene_idx=0
    )
    hero_zone = (56, 212, 1024, 1140) if tpl["geometry"] != "swiss_editorial_rule" else (56, 445, 1024, 1310)
    subj1 = _prepare_subject_layer(
        image_path=img_path,
        shadow_path=shadow_path,
        target_box=hero_zone,
        template=tpl,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        scene_idx=0,
    )
    hud1 = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    d1 = ImageDraw.Draw(hud1)
    bottom1 = _draw_hud_chrome(
        hud1,
        d1,
        template=tpl,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        disclosure=disclosure,
        font_path=font_path,
        stage_index=0,
    )

    if tpl["geometry"] == "swiss_editorial_rule":
        t_lat, t_ta, t_lines, t_sz = _fit_font_lines(
            d1, s1_hook_title, font_path=font_path, max_width=content_w, max_lines=3, start_size=56, min_size=30
        )
        ty = IG_SAFE_TOP + 68
        for ln in t_lines:
            _draw_shadowed_mixed_text(d1, (IG_SAFE_LEFT, ty), ln, fill=text_primary, latin_font=t_lat, tamil_font=t_ta, is_light=is_light)
            ty += int(t_sz * 1.18)
        d1.rounded_rectangle([IG_SAFE_LEFT, ty + 8, IG_SAFE_LEFT + 160, ty + 16], radius=4, fill=secondary_hex)
        m_lat, m_ta = _load_font_pair(font_path, 28, bold=True)
        _draw_centered_mixed_text(d1, REEL_W // 2, min(bottom1 - 62, hero_zone[3] + 34), f"{s1_sub}  ·  {price_text}", fill=secondary_hex, latin_font=m_lat, tamil_font=m_ta)
    else:
        # Elevated lower-third showcase dock reducing blank vertical space
        dock_top = 1172
        dock_bot = bottom1
        _draw_rounded_card(
            hud1,
            (IG_SAFE_LEFT, dock_top, REEL_W - IG_SAFE_RIGHT, dock_bot),
            radius=28,
            fill_rgba=card_fill,
            border_rgba=(*acc_rgb, 155),
            border_width=2,
            shadow=True,
        )
        d1.rounded_rectangle([IG_SAFE_LEFT + 32, dock_top + 26, IG_SAFE_LEFT + 116, dock_top + 33], radius=4, fill=secondary_hex)
        m_lat, m_ta = _load_font_pair(font_path, 24, bold=True)
        _draw_mixed_text(d1, (IG_SAFE_LEFT + 132, dock_top + 16), s1_sub, fill=secondary_hex, latin_font=m_lat, tamil_font=m_ta)

        t_lat, t_ta, t_lines, t_sz = _fit_font_lines(
            d1, s1_hook_title, font_path=font_path, max_width=content_w - 64, max_lines=4, start_size=56, min_size=30
        )
        line_h = int(t_sz * 1.18)
        y1 = dock_top + 60
        for ln in t_lines:
            if y1 + line_h > dock_bot - 16:
                break
            _draw_shadowed_mixed_text(
                d1, (IG_SAFE_LEFT + 32, y1), ln, fill=text_primary, latin_font=t_lat, tamil_font=t_ta, is_light=is_light
            )
            y1 += line_h

        # Crisp inline price highlight chip anchored inside bottom-right of Scene 1 dock
        if price_text and y1 + 36 <= dock_bot:
            p_lat, p_ta = _load_font_pair(font_path, 32, bold=True)
            _draw_mixed_text(d1, (IG_SAFE_LEFT + 32, dock_bot - 56), price_text, fill=accent_hex, latin_font=p_lat, tamil_font=p_ta)

    # ------------------------------------------------------------------
    # SCENE 2 (3–8s): Macro Product Detail + Bold Feature Spotlight Card
    # ------------------------------------------------------------------
    s2_ov = overrides.get("feature", {})
    main_feature = s2_ov.get("headline") or (spec_items[0] if spec_items else full_title)
    s2_eyebrow = s2_ov.get("subline") or (
        "முக்கிய சிறப்பம்சம்" if (language == "ta" and spec_items) else "KEY VERIFIED HIGHLIGHT" if spec_items else "LISTING SPOTLIGHT"
    )
    s2_box = (60, 208, 1020, 1018)

    bg2 = _draw_template_background_plate(
        template=tpl, accent_hex=accent_hex, secondary_hex=secondary_hex, bg_hex=bg_hex, scene_idx=1
    )
    subj2 = _prepare_subject_layer(
        image_path=closeup_path,
        shadow_path=shadow_path if closeup_path == img_path else None,
        target_box=s2_box,
        template=tpl,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        scene_idx=1,
    )
    hud2 = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(hud2)
    bottom2 = _draw_hud_chrome(
        hud2,
        d2,
        template=tpl,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        disclosure=disclosure,
        font_path=font_path,
        stage_index=1,
    )

    feat_card_top = 1042
    feat_card_bot = bottom2
    _draw_rounded_card(
        hud2,
        (IG_SAFE_LEFT, feat_card_top, REEL_W - IG_SAFE_RIGHT, feat_card_bot),
        radius=32,
        fill_rgba=card_fill,
        border_rgba=(*sec_rgb, 175),
        border_width=3,
        shadow=True,
    )
    # Left luminous vertical accent bar inside spotlight card
    d2.rounded_rectangle(
        [IG_SAFE_LEFT + 22, feat_card_top + 38, IG_SAFE_LEFT + 34, feat_card_bot - 38],
        radius=6,
        fill=secondary_hex,
    )
    _draw_check_icon(d2, IG_SAFE_LEFT + 82, feat_card_top + 68, 22, secondary_hex)
    eb_lat, eb_ta = _load_font_pair(font_path, 25, bold=True)
    _draw_mixed_text(d2, (IG_SAFE_LEFT + 122, feat_card_top + 52), s2_eyebrow, fill=accent_hex, latin_font=eb_lat, tamil_font=eb_ta)

    f_lat, f_ta, f_lines, f_sz = _fit_font_lines(
        d2, main_feature, font_path=font_path, max_width=content_w - 108, max_lines=5, start_size=54, min_size=30
    )
    fy = feat_card_top + 118
    for ln in f_lines:
        if fy + int(f_sz * 1.24) > feat_card_bot - 22:
            break
        _draw_shadowed_mixed_text(
            d2, (IG_SAFE_LEFT + 58, fy), ln, fill=text_primary, latin_font=f_lat, tamil_font=f_ta, is_light=is_light
        )
        fy += int(f_sz * 1.24)

    # Secondary verified context strip inside Scene 2 card footer (no dead space)
    if len(spec_items) > 1 and fy + 44 <= feat_card_bot - 16:
        sub2_lat, sub2_ta = _load_font_pair(font_path, 26, bold=False)
        sub2_lines = wrap_mixed_text(d2, spec_items[1], sub2_lat, sub2_ta, content_w - 108, max_lines=1)
        if sub2_lines:
            _draw_mixed_text(d2, (IG_SAFE_LEFT + 58, feat_card_bot - 56), f"+ {sub2_lines[0]}", fill=text_muted, latin_font=sub2_lat, tamil_font=sub2_ta)

    # ------------------------------------------------------------------
    # SCENE 3 (8–14s): Hero Product Anchored + Bold Numbered Specification Cards
    # ------------------------------------------------------------------
    s3_ov = overrides.get("specs", {})
    s3_heading = s3_ov.get("headline") or ("சரிபார்க்கப்பட்ட விவரங்கள்" if language == "ta" else "Verified Specifications")
    visible_specs = spec_items[1:4] if len(spec_items) > 1 else spec_items[:3]
    if s3_ov.get("subline"):
        visible_specs = [x.strip() for x in str(s3_ov["subline"]).split("|") if x.strip()][:3] or visible_specs

    bg3 = _draw_template_background_plate(
        template=tpl, accent_hex=accent_hex, secondary_hex=secondary_hex, bg_hex=bg_hex, scene_idx=2
    )
    subj3 = _prepare_subject_layer(
        image_path=img_path,
        shadow_path=shadow_path,
        target_box=(110, 204, 970, 740),
        template=tpl,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        scene_idx=2,
    )
    hud3 = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    d3 = ImageDraw.Draw(hud3)
    bottom3 = _draw_hud_chrome(
        hud3,
        d3,
        template=tpl,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        disclosure=disclosure,
        font_path=font_path,
        stage_index=2,
    )

    spec_start_y = 776
    hl_lat, hl_ta = _load_font_pair(font_path, 46, bold=True)
    _draw_shadowed_mixed_text(d3, (IG_SAFE_LEFT, spec_start_y), s3_heading, fill=text_primary, latin_font=hl_lat, tamil_font=hl_ta, is_light=is_light)
    d3.rounded_rectangle([IG_SAFE_LEFT, spec_start_y + 62, IG_SAFE_LEFT + 180, spec_start_y + 70], radius=4, fill=secondary_hex)

    cy = spec_start_y + 92
    if visible_specs:
        gap = 20
        avail = bottom3 - cy
        card_h = min(215, max(140, (avail - gap * (len(visible_specs) - 1)) // len(visible_specs)))
        sp_lat, sp_ta = _load_font_pair(font_path, 35, bold=True)
        num_lat, num_ta = _load_font_pair(font_path, 42, bold=True)
        for idx, spec_item in enumerate(visible_specs[:3], start=1):
            _draw_rounded_card(
                hud3,
                (IG_SAFE_LEFT, cy, REEL_W - IG_SAFE_RIGHT, cy + card_h),
                radius=24,
                fill_rgba=card_fill,
                border_rgba=(*acc_rgb, 130) if idx % 2 == 0 else (*sec_rgb, 140),
                border_width=2,
                shadow=True,
            )
            stripe_col = accent_hex if idx % 2 == 0 else secondary_hex
            d3.rounded_rectangle([IG_SAFE_LEFT, cy + 16, IG_SAFE_LEFT + 10, cy + card_h - 16], radius=4, fill=stripe_col)
            _draw_mixed_text(d3, (IG_SAFE_LEFT + 34, cy + (card_h - 52) // 2), f"0{idx}", fill=stripe_col, latin_font=num_lat, tamil_font=num_ta)
            lines = wrap_mixed_text(d3, spec_item, sp_lat, sp_ta, content_w - 150, max_lines=3)
            ty = cy + max(18, (card_h - len(lines) * 44) // 2 - 2)
            for ln in lines:
                _draw_mixed_text(d3, (IG_SAFE_LEFT + 116, ty), ln, fill=text_primary, latin_font=sp_lat, tamil_font=sp_ta)
                ty += 44
            cy += card_h + gap
    else:
        _draw_rounded_card(
            hud3,
            (IG_SAFE_LEFT, cy, REEL_W - IG_SAFE_RIGHT, min(bottom3, cy + 440)),
            radius=30,
            fill_rgba=card_fill,
            border_rgba=(*acc_rgb, 150),
            border_width=2,
            shadow=True,
        )
        _draw_spark_icon(d3, REEL_W // 2, cy + 100, 30, accent_hex)
        m3_lat, m3_ta = _load_font_pair(font_path, 44, bold=True)
        _draw_centered_mixed_text(d3, REEL_W // 2, cy + 164, merchant, fill=text_primary, latin_font=m3_lat, tamil_font=m3_ta)
        sub3 = "விலை மற்றும் இருப்பு அதிகாரப்பூர்வ தளத்தில் சரிபார்க்கவும்." if language == "ta" else "Verified listing details available on storefront."
        s3_lat, s3_ta = _load_font_pair(font_path, 28, bold=False)
        _draw_centered_mixed_text(d3, REEL_W // 2, cy + 236, sub3, fill=text_muted, latin_font=s3_lat, tamil_font=s3_ta)

    # ------------------------------------------------------------------
    # SCENE 4 (14–20s): Elevated Closing Hero + Price Block + Bold CTA
    # ------------------------------------------------------------------
    s4_ov = overrides.get("cta", {})
    cta_label = s4_ov.get("headline") or (
        "இணைப்பு வழியே விவரங்களைப் பார்க்க  →" if language == "ta" else "Check Verified Offer  →"
    )
    cta_sub = s4_ov.get("subline") or full_title

    bg4 = _draw_template_background_plate(
        template=tpl, accent_hex=accent_hex, secondary_hex=secondary_hex, bg_hex=bg_hex, scene_idx=3
    )
    subj4 = _prepare_subject_layer(
        image_path=img_path,
        shadow_path=shadow_path,
        target_box=(96, 200, 984, 790),
        template=tpl,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        scene_idx=3,
    )
    hud4 = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    d4 = ImageDraw.Draw(hud4)
    bottom4 = _draw_hud_chrome(
        hud4,
        d4,
        template=tpl,
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        disclosure=disclosure,
        font_path=font_path,
        stage_index=3,
    )

    recap_top = 824
    recap_bot = bottom4
    _draw_rounded_card(
        hud4,
        (IG_SAFE_LEFT, recap_top, REEL_W - IG_SAFE_RIGHT, recap_bot),
        radius=34,
        fill_rgba=card_fill,
        border_rgba=(*acc_rgb, 175),
        border_width=3,
        shadow=True,
    )
    # Specular top accent stripe inside closing CTA deck
    d4.rounded_rectangle([IG_SAFE_LEFT + 220, recap_top, REEL_W - IG_SAFE_RIGHT - 220, recap_top + 8], radius=4, fill=secondary_hex)

    rt_lat, rt_ta, rt_lines, rt_sz = _fit_font_lines(
        d4, cta_sub, font_path=font_path, max_width=content_w - 76, max_lines=3, start_size=46, min_size=28
    )
    ry = recap_top + 38
    for ln in rt_lines:
        _draw_centered_mixed_text(d4, REEL_W // 2, ry, ln, fill=text_primary, latin_font=rt_lat, tamil_font=rt_ta)
        ry += int(rt_sz * 1.22)

    ry += 22
    ry = _draw_price_block(
        hud4,
        d4,
        x=IG_SAFE_LEFT + 34,
        y=ry,
        max_width=content_w - 68,
        price_text=price_text,
        original_price_text=original_price_text,
        is_verified_deal=is_verified_deal,
        secondary_hex=secondary_hex,
        font_path=font_path,
        large=True,
    )

    # Bold high-contrast commercial CTA button with top specular sheen
    cta_lat, cta_ta = _load_font_pair(font_path, 34, bold=True)
    cta_w = min(content_w - 68, max(540, int(_measure_mixed_width(d4, cta_label, cta_lat, cta_ta) + 96)))
    cta_h = 98
    cta_x0 = (REEL_W - cta_w) // 2
    cta_y0 = min(recap_bot - cta_h - 32, max(ry + 28, recap_bot - cta_h - 56))
    _draw_rounded_card(
        hud4,
        (cta_x0, cta_y0, cta_x0 + cta_w, cta_y0 + cta_h),
        radius=22,
        fill_rgba=(*acc_rgb, 250),
        border_rgba=(*sec_rgb, 210),
        border_width=3,
        shadow=True,
    )
    # Specular sheen along upper third of CTA button
    sheen = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).rounded_rectangle(
        [cta_x0 + 6, cta_y0 + 5, cta_x0 + cta_w - 6, cta_y0 + cta_h // 2],
        radius=16,
        fill=(255, 255, 255, 42),
    )
    hud4 = Image.alpha_composite(hud4, sheen)
    d4 = ImageDraw.Draw(hud4)
    _draw_centered_mixed_text(d4, REEL_W // 2, cta_y0 + 27, cta_label, fill="#FFFFFF", latin_font=cta_lat, tamil_font=cta_ta)

    # Save layer stacks + crisp preview composites + SHA-256 layer hashes for diagnostics
    scene_specs = [
        ("reveal", "0-3s", bg1, subj1, hud1),
        ("hero_feature", "3-8s", bg2, subj2, hud2),
        ("specs", "8-14s", bg3, subj3, hud3),
        ("cta", "14-20s", bg4, subj4, hud4),
    ]
    layer_hashes: dict[str, str] = {}
    for idx, (name, window, bg_im, subj_im, hud_im) in enumerate(scene_specs, start=1):
        bg_p = out_dir / f"v2_layer_{idx:02d}_bg.png"
        subj_p = out_dir / f"v2_layer_{idx:02d}_subj.png"
        hud_p = out_dir / f"v2_layer_{idx:02d}_hud.png"
        prev_p = out_dir / f"v2_showcase_{idx:02d}_{name}.png"

        bg_im.save(bg_p, format="PNG")
        subj_im.save(subj_p, format="PNG")
        hud_im.save(hud_p, format="PNG")

        # Flattened preview crop matching exact 1080x1920 composition for UI & visual regression
        bg_crop = bg_im.resize((REEL_W, REEL_H), Image.Resampling.BILINEAR)
        comp = Image.alpha_composite(bg_crop, subj_im)
        comp = Image.alpha_composite(comp, hud_im).convert("RGB")
        comp.save(prev_p, format="PNG", optimize=True)

        layer_hashes[f"scene_{idx}_bg"] = _sha256_prefix(bg_p)
        layer_hashes[f"scene_{idx}_subj"] = _sha256_prefix(subj_p)
        layer_hashes[f"scene_{idx}_hud"] = _sha256_prefix(hud_p)

        scenes_out.append(
            {
                "name": name,
                "window": window,
                "path": str(prev_p),
                "bg_path": str(bg_p),
                "subject_path": str(subj_p),
                "hud_path": str(hud_p),
            }
        )

    return {
        "renderer_version": RENDERER_VERSION,
        "scenes": scenes_out,
        "scene_count": len(scenes_out),
        "template_id": tpl["id"],
        "template_label": tpl["label"],
        "template_geometry": tpl["geometry"],
        "used_text_only_fallback": used_text_only,
        "raqm_enabled": check_raqm_support(),
        "header_label": header_label,
        "is_verified_deal": bool(is_verified_deal),
        "font_diagnostics": get_font_diagnostics(),
        "layered_composition": True,
        "layer_hashes": layer_hashes,
        "structure": "0-3s reveal | 3-8s hero_feature | 8-14s specs | 14-20s cta",
    }
