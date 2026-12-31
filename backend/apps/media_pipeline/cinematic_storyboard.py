"""Unified Graphic-to-Video multi-layer RGBA storyboard generator (1080x1920).

Adapts all 15 Graphic Studio templates into animated vertical 9:16 Reels while
preserving 100% compatibility with existing `CINEMATIC_VIDEO_TEMPLATES` IDs.

Architecture:
- Generates 4 cohesive, distinct scenes (0-3s Reveal, 3-8s Hero Feature,
  8-14s Verified Specs/Comparison, 14-20s Price & Link-in-Bio CTA).
- Keeps the authorized product visual continuously visible in every scene,
  occupying 50-65% of the usable 9:16 frame while preserving original colors
  and proportions.
- Coordinates lighting plates, typography styles, card geometry, brand
  monogram/logo badge, and IG-safe affiliate disclosure (y <= 1720).

Per-scene layers exported for independent FFmpeg animation:
  1. v3_layer_{i}_bg.png        (1240x2204 coordinated backdrop plate)
  2. v3_layer_{i}_shadow.png    (1080x1920 contact shadow + rim glow layer)
  3. v3_layer_{i}_subj.png      (1080x1920 crisp RGBA authorized product hero)
  4. v3_layer_{i}_hud.png       (1080x1920 HUD chrome, typography, spec cards, CTA)
  5. v3_showcase_{i}_{name}.png (1080x1920 flattened preview composite)
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFilter

from .background_engine import (
    render_dynamic_background_plate,
    resolve_scene_backgrounds,
)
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
from .motion_engine import (
    MOTION_RENDERER_VERSION,
    assign_real_multi_angle_paths,
    extract_verified_counters,
    resolve_motion_style,
)
from .templates_library import (
    CINEMATIC_TEMPLATE_BY_ID,
    resolve_cinematic_template,
    resolve_graphic_to_video_template,
)

RENDERER_VERSION = MOTION_RENDERER_VERSION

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
    """Preserve full verified product name for multiline wrapping."""
    cleaned = " ".join((title or "").split())
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[: max_chars - 1].rsplit(" ", 1)[0].rstrip(" ,-|/")
    return f"{cut}..." if cut else f"{cleaned[: max_chars - 3]}..."


def _normalize_price_display(price_text: str | None) -> str:
    cleaned = " ".join((price_text or "").split())
    return cleaned if cleaned else "Check price on Amazon"


def _fit_font_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    font_path: str | None,
    max_width: int,
    max_lines: int,
    start_size: int,
    min_size: int = 24,
    bold: bool = True,
) -> tuple[Any, Any, list[str], int]:
    """Auto-scale font smoothly down until mixed Tamil/English text wraps without ellipsis."""
    size = start_size
    while size >= min_size:
        lat_f, ta_f = _load_font_pair(font_path, size, bold=bold)
        lines = wrap_mixed_text(draw, text, lat_f, ta_f, max_width, max_lines=max_lines)
        if not lines or not lines[-1].endswith("...") or size == min_size:
            return lat_f, ta_f, lines, size
        size -= 3
    lat_f, ta_f = _load_font_pair(font_path, min_size, bold=bold)
    return (
        lat_f,
        ta_f,
        wrap_mixed_text(draw, text, lat_f, ta_f, max_width, max_lines=max_lines),
        min_size,
    )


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
    bg_spec: dict[str, Any] | None = None,
) -> Image.Image:
    """Render distinct per-scene lighting & architectural backdrop plates (1240x2204).

    Adapts to all 15 Graphic-to-Video template geometries & layout types while ensuring
    every scene has unique spatial energy across the 4-scene choreography.
    """
    geom = str(template.get("geometry") or "cinematic_letterbox_beam")
    layout_type = str(template.get("layout_type") or "editorial")
    is_light = bool(bg_spec["is_light"]) if bg_spec else bool(template.get("is_light"))
    eff_accent = bg_spec["primary"] if bg_spec else accent_hex
    eff_secondary = bg_spec["secondary"] if bg_spec else secondary_hex
    acc = _hex_to_rgb(eff_accent, (59, 130, 246))
    sec = _hex_to_rgb(eff_secondary, (16, 185, 129))

    if bg_spec:
        plate = render_dynamic_background_plate(
            BG_W, BG_H, bg_spec, scene_idx=scene_idx, include_particles=True
        ).convert("RGBA")
    else:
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
            base_bot = str(template.get("bg_bottom") or "#0B1629")
            scene_stops = [
                (_shift_hex(base_top, 0.88), _blend_hex(base_bot, eff_accent, 0.24)),
                (_blend_hex(base_top, eff_accent, 0.22), _shift_hex(base_bot, 0.90)),
                (_blend_hex(base_top, eff_secondary, 0.20), _blend_hex(base_bot, "#060D1A", 0.34)),
                (_blend_hex(base_top, eff_accent, 0.16), _blend_hex(base_bot, eff_secondary, 0.26)),
            ]
            bg_top, bg_bot = scene_stops[scene_idx % 4]
        plate = _create_premium_backdrop(
            BG_W, BG_H, bg_top, bg_bot, eff_accent, eff_secondary
        ).convert("RGBA")

    sharp = Image.new("RGBA", (BG_W, BG_H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sharp)
    glow = Image.new("RGBA", (BG_W, BG_H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)

    if scene_idx == 0:
        # SCENE 1 — Overhead spotlight cone + pedestal horizon behind large 50-65% hero
        gd.polygon(
            [(BG_W // 2 - 120, 0), (BG_W // 2 + 120, 0), (BG_W - 20, 1440), (20, 1440)],
            fill=(*acc, 78 if not is_light else 48),
        )
        gd.ellipse([110, 300, BG_W - 110, 1240], fill=(*sec, 54 if not is_light else 34))
        gd.ellipse([160, 1130, BG_W - 160, 1340], fill=(*acc, 96 if not is_light else 58))
        sd.rectangle([0, 1255, BG_W, BG_H], fill=(226, 232, 240, 150) if is_light else (4, 8, 18, 110))
        sd.line([(0, 1255), (BG_W, 1255)], fill=(*acc, 130), width=3)
        sd.ellipse([190, 1185, BG_W - 190, 1320], outline=(*sec, 135), width=3)
        sd.ellipse(
            [260, 1210, BG_W - 260, 1295],
            outline=(255, 255, 255, 85 if not is_light else 130),
            width=2,
        )
    elif scene_idx == 1:
        # SCENE 2 — High-contrast commercial diagonal wash + optical rings
        gd.polygon([(0, 0), (BG_W, 0), (BG_W, 640), (0, 1080)], fill=(*sec, 62 if not is_light else 38))
        gd.polygon([(0, 1180), (BG_W, 820), (BG_W, 1540), (0, 1860)], fill=(*acc, 66 if not is_light else 40))
        sd.polygon([(0, 920), (BG_W, 560), (BG_W, 608), (0, 968)], fill=(*acc, 72))
        sd.polygon([(0, 988), (BG_W, 628), (BG_W, 640), (0, 1000)], fill=(*sec, 95))
        sd.ellipse([155, 220, BG_W - 155, 1100], outline=(*sec, 68), width=2)
        sd.ellipse([225, 290, BG_W - 225, 1030], outline=(*acc, 50), width=2)
        grid_col = (*sec, 22) if not is_light else (15, 23, 42, 16)
        for gx in range(70, BG_W, 90):
            sd.line([(gx, 0), (gx, 1180)], fill=grid_col, width=1)
        for gy in range(70, 1180, 90):
            sd.line([(0, gy), (BG_W, gy)], fill=grid_col, width=1)
    elif scene_idx == 2:
        # SCENE 3 — Architectural columns + scan rule separating 50%+ product hero from specs
        gd.ellipse([200, 140, BG_W - 200, 980], fill=(*acc, 70 if not is_light else 40))
        gd.ellipse([-120, 1080, 560, 1780], fill=(*sec, 52))
        gd.ellipse([BG_W - 560, 1140, BG_W + 120, 1860], fill=(*acc, 48))
        col_fill = (255, 255, 255, 9) if not is_light else (15, 23, 42, 9)
        for cx in range(110, BG_W - 80, 190):
            sd.rectangle([cx, 0, cx + 82, BG_H], fill=col_fill)
        sd.line([(0, 1045), (BG_W, 1045)], fill=(*sec, 130), width=3)
        sd.line([(80, 1060), (BG_W - 80, 1060)], fill=(*acc, 75), width=1)
        sd.rectangle([0, 260, 10, 1680], fill=(*sec, 150))
        sd.rectangle([BG_W - 10, 260, BG_W, 1680], fill=(*acc, 150))
    else:
        # SCENE 4 — Converging commercial launch beams + CTA podium halo
        gd.polygon(
            [(0, 0), (360, 0), (BG_W // 2 + 120, 1040), (BG_W // 2 - 220, 1040)],
            fill=(*acc, 72 if not is_light else 44),
        )
        gd.polygon(
            [(BG_W - 360, 0), (BG_W, 0), (BG_W // 2 + 220, 1040), (BG_W // 2 - 120, 1040)],
            fill=(*sec, 62 if not is_light else 38),
        )
        gd.ellipse([140, 240, BG_W - 140, 1080], fill=(*acc, 64 if not is_light else 36))
        gd.ellipse([180, 1280, BG_W - 180, 1960], fill=(*sec, 62 if not is_light else 34))
        sd.ellipse([150, 220, BG_W - 150, 1080], outline=(*acc, 78), width=3)
        sd.ellipse([240, 300, BG_W - 240, 1000], outline=(*sec, 58), width=2)
        sd.line([(0, 1070), (BG_W, 1070)], fill=(*acc, 105), width=2)

    # Graphic-Studio template signature geometries (all 15 presets distinctly expressed)
    if geom == "studio_cyclorama" or layout_type == "studio_light":
        sd.rectangle([0, int(BG_H * 0.54), BG_W, BG_H], fill=(226, 232, 240, 128))
        sd.ellipse([160, 200, BG_W - 160, 1080], outline=(*acc, 28), width=2)
    elif geom in ("luxury_double_gold", "emerald_launch_frame") or layout_type == "luxury_frame":
        sd.rectangle([48, 48, BG_W - 48, BG_H - 48], outline=(*acc, 130), width=3)
        sd.rectangle([68, 68, BG_W - 68, BG_H - 68], outline=(*sec, 72), width=1)
        # Corner diamond ornament ticks
        for cx, cy in ((58, 58), (BG_W - 58, 58), (58, BG_H - 58), (BG_W - 58, BG_H - 58)):
            sd.polygon([(cx, cy - 10), (cx + 10, cy), (cx, cy + 10), (cx - 10, cy)], fill=(*sec, 190))
    elif geom in ("cyber_hud_brackets", "cyber_mesh_matrix") or layout_type == "cyber_grid":
        mesh_col = (*sec, 26)
        for gx in range(80, BG_W, 100):
            sd.line([(gx, 0), (gx, BG_H)], fill=mesh_col, width=1)
        for gy in range(120, BG_H, 160):
            sd.line([(0, gy), (BG_W, gy)], fill=(*acc, 16), width=1)
    elif geom == "kinetic_diagonal_slash" or layout_type == "diagonal":
        sd.polygon([(BG_W - 320, 0), (BG_W, 0), (BG_W, 480), (BG_W - 580, 480)], fill=(*acc, 68))
        sd.polygon([(0, BG_H - 480), (540, BG_H - 480), (260, BG_H), (0, BG_H)], fill=(*sec, 54))
    elif geom in ("aurora_diagonal_wash", "aurora_prism_wash"):
        gd.ellipse([-140, 180, 620, 960], fill=(*sec, 72))
        gd.ellipse([BG_W - 640, 820, BG_W + 140, 1640], fill=(*acc, 68))
    elif geom in ("festival_celebration_arch", "summer_radiant_rays") or layout_type == "promo":
        # Celebratory radiant rays & festive header arch
        gd.ellipse([180, -260, BG_W - 180, 660], fill=(*acc, 86))
        sd.arc([90, 80, BG_W - 90, 740], start=190, end=350, fill=(*sec, 120), width=4)
        sd.polygon([(0, 0), (320, 0), (0, 320)], fill=(*sec, 55))
        sd.polygon([(BG_W, 0), (BG_W - 320, 0), (BG_W, 320)], fill=(*acc, 55))
    elif geom in ("editorial_split_column", "asymmetric_tech_ribbon") or layout_type == "split":
        sd.rectangle([0, 0, 42, BG_H], fill=(*acc, 90))
        sd.rectangle([42, 0, 50, BG_H], fill=(*sec, 120))
        sd.rectangle([BG_W - 22, 180, BG_W, BG_H - 180], fill=(*sec, 48))
    elif geom in ("precision_spec_table", "modular_card_deck") or layout_type in ("comparison", "spec_grid"):
        for cx in range(140, BG_W - 100, 180):
            sd.line([(cx, 120), (cx, BG_H - 120)], fill=(*acc, 18), width=1)
        sd.line([(64, 195), (BG_W - 64, 195)], fill=(*sec, 95), width=2)
    elif geom == "swiss_editorial_rule" or layout_type == "typography":
        sd.line([(64, 340), (BG_W - 64, 340)], fill=(*acc, 110), width=3)
        sd.line([(64, BG_H - 220), (BG_W - 64, BG_H - 220)], fill=(*sec, 85), width=2)

    # Diagonal specular light sweep advancing across scenes
    sweep_x = 120 + scene_idx * 240
    gd.polygon(
        [(sweep_x, 0), (sweep_x + 220, 0), (max(0, sweep_x - 360), BG_H), (max(0, sweep_x - 580), BG_H)],
        fill=(255, 255, 255, 28 if not is_light else 56),
    )

    glow = glow.filter(ImageFilter.GaussianBlur(radius=46))
    combined = Image.alpha_composite(plate, glow)
    combined = Image.alpha_composite(combined, sharp)
    return combined.convert("RGBA")


def _trim_transparent_subject(subj: Image.Image) -> tuple[Image.Image, tuple[int, int, int, int] | None, tuple[int, int]]:
    """Crop transparent outer padding so scaling uses the actual visible product bounding box."""
    orig_size = subj.size
    alpha = subj.getchannel("A")
    if alpha.getextrema()[0] >= 245:
        return subj, None, orig_size
    bbox = alpha.getbbox()
    if not bbox or bbox == (0, 0, orig_size[0], orig_size[1]):
        return subj, None, orig_size
    if bbox[2] - bbox[0] < 8 or bbox[3] - bbox[1] < 8:
        return subj, None, orig_size
    return subj.crop(bbox), bbox, orig_size


def _measure_visible_subject_aspect(image_path: Path | None) -> float:
    """Return trimmed visible width/height ratio (1.0 when unavailable)."""
    if not image_path or not image_path.exists():
        return 1.0
    try:
        with Image.open(image_path) as raw:
            subj = raw.convert("RGBA")
        trimmed, _, _ = _trim_transparent_subject(subj)
        return float(trimmed.width) / float(max(1, trimmed.height))
    except Exception:
        return 1.0


def _prepare_subject_and_shadow_layers(
    *,
    image_path: Path | None,
    shadow_path: Path | None,
    target_box: tuple[int, int, int, int],
    template: dict[str, Any],
    accent_hex: str,
    secondary_hex: str,
    scene_idx: int = 0,
    composition: str = "editorial_hero",
) -> tuple[Image.Image, Image.Image]:
    """Return independent (subject_layer, shadow_layer) at 1080x1920 preserving colors & aspect."""
    subj_layer = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    shd_layer = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    if not image_path or not image_path.exists():
        return subj_layer, shd_layer

    x0, y0, x1, y1 = target_box
    bw = max(64, x1 - x0)
    bh = max(64, y1 - y0)
    is_light = bool(template.get("is_light"))
    acc_rgb = _hex_to_rgb(accent_hex, (59, 130, 246))
    sec_rgb = _hex_to_rgb(secondary_hex, (16, 185, 129))
    dramatic_shadow = composition == "shadow_theatre"

    with Image.open(image_path) as raw:
        subj = raw.convert("RGBA")

    has_alpha = subj.getchannel("A").getextrema()[0] < 245
    subj, crop_bbox, orig_size = _trim_transparent_subject(subj)

    if has_alpha:
        fit_ratio = 0.93 if composition in ("reflection_floor", "pedestal_stage") else 0.96
    else:
        fit_ratio = 0.94
    ratio = min((bw * fit_ratio) / max(1, subj.width), (bh * fit_ratio) / max(1, subj.height))
    nw = max(1, int(round(subj.width * ratio)))
    nh = max(1, int(round(subj.height * ratio)))
    resized = subj.resize((nw, nh), Image.Resampling.LANCZOS)

    px = x0 + (bw - nw) // 2
    y_offset = -12 if composition in ("reflection_floor", "pedestal_stage") else 0
    py = max(y0, min(y1 - nh, y0 + (bh - nh) // 2 + y_offset))

    if composition == "pedestal_stage":
        pl_d = ImageDraw.Draw(shd_layer)
        pl_w = int(min(REEL_W - 140, max(nw * 1.12, 420)))
        pl_h = 40
        pl_x0 = px + (nw - pl_w) // 2
        pl_y0 = min(y1 - pl_h + 10, py + nh - 8)
        pl_d.ellipse(
            [pl_x0, pl_y0, pl_x0 + pl_w, pl_y0 + pl_h],
            fill=(255, 255, 255, 68) if is_light else (*acc_rgb, 84),
            outline=(*sec_rgb, 185),
            width=3,
        )
        pl_d.ellipse(
            [pl_x0 + 26, pl_y0 + 10, pl_x0 + pl_w - 26, pl_y0 + pl_h - 8],
            fill=(0, 0, 0, 90 if is_light else 150),
        )

    if has_alpha:
        rim = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
        rim_d = ImageDraw.Draw(rim)
        pad_r = 26
        rim_color = sec_rgb if scene_idx % 2 == 1 else acc_rgb
        rim_d.ellipse(
            [px - pad_r, py - pad_r // 2, px + nw + pad_r, py + nh + pad_r // 2],
            fill=(*rim_color, 76 if not is_light else 38),
        )
        sh_w = int(nw * (0.92 if dramatic_shadow else 0.78))
        sh_h = max(22, min(72 if dramatic_shadow else 56, int(nh * 0.09)))
        sh_x0 = px + (nw - sh_w) // 2 + (16 if dramatic_shadow else 0)
        sh_y0 = min(y1 - sh_h + 8, py + nh - sh_h // 3)
        rim_d.ellipse(
            [sh_x0, sh_y0, sh_x0 + sh_w, sh_y0 + sh_h],
            fill=(0, 0, 0, 195 if dramatic_shadow else (145 if not is_light else 95)),
        )
        rim = rim.filter(ImageFilter.GaussianBlur(radius=28))
        shd_layer = Image.alpha_composite(shd_layer, rim)

        if shadow_path and shadow_path.exists():
            with Image.open(shadow_path) as sh_raw:
                sh_rgba = sh_raw.convert("RGBA")
                if crop_bbox:
                    if sh_rgba.size == orig_size:
                        sh_rgba = sh_rgba.crop(crop_bbox)
                    else:
                        sx = sh_rgba.width / max(1, orig_size[0])
                        sy = sh_rgba.height / max(1, orig_size[1])
                        sh_box = (
                            int(round(crop_bbox[0] * sx)),
                            int(round(crop_bbox[1] * sy)),
                            max(1, int(round(crop_bbox[2] * sx))),
                            max(1, int(round(crop_bbox[3] * sy))),
                        )
                        if sh_box[2] > sh_box[0] and sh_box[3] > sh_box[1]:
                            sh_rgba = sh_rgba.crop(sh_box)
                sh_res = sh_rgba.resize((nw, nh), Image.Resampling.LANCZOS)
                shd_layer.paste(
                    sh_res,
                    (px + (22 if dramatic_shadow else 6), py + (24 if dramatic_shadow else 18)),
                    sh_res,
                )
        else:
            sh_mask = resized.getchannel("A").filter(
                ImageFilter.GaussianBlur(radius=22 if dramatic_shadow else 18)
            )
            sh_fill = Image.new("RGBA", (nw, nh), (0, 0, 0, 180 if dramatic_shadow else 130))
            shd_layer.paste(
                sh_fill,
                (px + (24 if dramatic_shadow else 6), py + (26 if dramatic_shadow else 18)),
                sh_mask,
            )

        if composition == "reflection_floor":
            # Render floor reflection onto shadow layer and cap strictly within target zone
            max_refl_space = max(0, (y1 + 10) - (py + nh + 2))
            refl_h = min(max_refl_space, max(20, min(96, int(nh * 0.16))))
            if refl_h >= 18:
                flipped = resized.transpose(Image.Transpose.FLIP_TOP_BOTTOM).crop((0, 0, nw, refl_h))
                grad = Image.new("L", (1, refl_h), 0)
                for ry in range(refl_h):
                    grad.putpixel((0, ry), max(0, int(105 * (1.0 - ry / max(1, refl_h)) ** 1.6)))
                grad_mask = grad.resize((nw, refl_h))
                orig_a = flipped.getchannel("A")
                combined_a = Image.composite(grad_mask, Image.new("L", (nw, refl_h), 0), orig_a)
                flipped.putalpha(combined_a)
                shd_layer.paste(flipped, (px, py + nh + 2), flipped)

        subj_layer.paste(resized, (px, py), resized)
    else:
        frame_pad = 12
        fx0, fy0 = max(20, px - frame_pad), max(IG_SAFE_TOP + 54, py - frame_pad)
        fx1, fy1 = min(REEL_W - 20, px + nw + frame_pad), min(y1 + 4, py + nh + frame_pad)

        glow = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
        glow_col = sec_rgb if scene_idx % 2 == 1 else acc_rgb
        ImageDraw.Draw(glow).rounded_rectangle(
            [
                fx0 - (16 if dramatic_shadow else 10),
                fy0 - 6,
                fx1 + (24 if dramatic_shadow else 10),
                fy1 + (24 if dramatic_shadow else 14),
            ],
            radius=36,
            fill=(*glow_col, 82 if not is_light else 40),
        )
        glow = glow.filter(ImageFilter.GaussianBlur(radius=26))
        shd_layer = Image.alpha_composite(shd_layer, glow)

        sh_card = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
        ImageDraw.Draw(sh_card).rounded_rectangle(
            [
                fx0 + (20 if dramatic_shadow else 8),
                fy0 + (22 if dramatic_shadow else 14),
                fx1 + (22 if dramatic_shadow else 10),
                fy1 + (24 if dramatic_shadow else 18),
            ],
            radius=30,
            fill=(0, 0, 0, 175 if dramatic_shadow else (120 if not is_light else 68)),
        )
        sh_card = sh_card.filter(ImageFilter.GaussianBlur(radius=20))
        shd_layer = Image.alpha_composite(shd_layer, sh_card)

        if composition == "reflection_floor":
            max_refl_space = max(0, (y1 + 10) - (fy1 + 4))
            refl_h = min(max_refl_space, max(18, min(88, int(nh * 0.14))))
            if refl_h >= 16:
                flipped = resized.transpose(Image.Transpose.FLIP_TOP_BOTTOM).crop((0, 0, nw, refl_h))
                grad = Image.new("L", (1, refl_h), 0)
                for ry in range(refl_h):
                    grad.putpixel((0, ry), max(0, int(92 * (1.0 - ry / max(1, refl_h)) ** 1.7)))
                flipped.putalpha(grad.resize((nw, refl_h)))
                shd_layer.paste(flipped, (px, fy1 + 4), flipped)

        _draw_rounded_card(
            subj_layer,
            (fx0, fy0, fx1, fy1),
            radius=28,
            fill_rgba=(255, 255, 255, 248) if is_light else (10, 18, 36, 244),
            border_rgba=(*acc_rgb, 185),
            border_width=3,
            shadow=False,
        )
        mask = Image.new("L", (nw, nh), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, nw, nh], radius=22, fill=255)
        subj_layer.paste(resized, (px, py), mask)

        ad = ImageDraw.Draw(subj_layer)
        bk = 26
        b_col = (*sec_rgb, 235)
        for (bx, by, dx, dy) in (
            (fx0 - 3, fy0 - 3, bk, bk),
            (fx1 + 3, fy0 - 3, -bk, bk),
            (fx0 - 3, fy1 + 3, bk, -bk),
            (fx1 + 3, fy1 + 3, -bk, -bk),
        ):
            ad.line([(bx, by), (bx + dx, by)], fill=b_col, width=4)
            ad.line([(bx, by), (bx, by + dy)], fill=b_col, width=4)

    return subj_layer, shd_layer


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
    """Backward-compatible helper returning composited shadow+subject RGBA layer."""
    subj, shd = _prepare_subject_and_shadow_layers(
        image_path=image_path,
        shadow_path=shadow_path,
        target_box=target_box,
        template=template,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        scene_idx=scene_idx,
    )
    return Image.alpha_composite(shd, subj)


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


def _draw_brand_badge(
    hud: Image.Image,
    draw: ImageDraw.ImageDraw,
    *,
    right_x: int,
    top_y: int,
    brand_name: str,
    accent_hex: str,
    secondary_hex: str,
    text_color: str,
    font_path: str | None,
    brand_logo_path: Path | None = None,
) -> None:
    """Draw compact brand mark (uploaded logo or sharp 2-letter monogram) + brand name."""
    wm_text = (brand_name or "AffiliatePilot AI").strip()[:26]
    wm_lat, wm_ta = _load_font_pair(font_path, 22, bold=True)
    wm_w = _measure_mixed_width(draw, wm_text, wm_lat, wm_ta)
    badge_size = 34
    badge_x0 = right_x - wm_w - badge_size - 10
    badge_y0 = top_y - 2

    acc_rgb = _hex_to_rgb(accent_hex, (59, 130, 246))
    sec_rgb = _hex_to_rgb(secondary_hex, (16, 185, 129))
    logo_drawn = False
    if brand_logo_path and brand_logo_path.exists():
        try:
            with Image.open(brand_logo_path) as logo_raw:
                logo = logo_raw.convert("RGBA")
                logo.thumbnail((badge_size - 4, badge_size - 4), Image.Resampling.LANCZOS)
                draw.rounded_rectangle(
                    [badge_x0, badge_y0, badge_x0 + badge_size, badge_y0 + badge_size],
                    radius=9,
                    fill=(255, 255, 255, 235),
                    outline=(*acc_rgb, 185),
                    width=1,
                )
                lx = badge_x0 + (badge_size - logo.width) // 2
                ly = badge_y0 + (badge_size - logo.height) // 2
                hud.paste(logo, (lx, ly), logo)
                logo_drawn = True
        except Exception:
            logo_drawn = False

    if not logo_drawn:
        initials = "".join(ch for ch in wm_text.upper() if ch.isalnum())[:2] or "AP"
        draw.rounded_rectangle(
            [badge_x0, badge_y0, badge_x0 + badge_size, badge_y0 + badge_size],
            radius=9,
            fill=(*acc_rgb, 235),
            outline=(*sec_rgb, 220),
            width=2,
        )
        m_lat, m_ta = _load_font_pair(font_path, 16, bold=True)
        _draw_centered_mixed_text(
            draw,
            badge_x0 + badge_size // 2,
            badge_y0 + 7,
            initials,
            fill="#FFFFFF",
            latin_font=m_lat,
            tamil_font=m_ta,
        )

    _draw_mixed_text(
        draw,
        (right_x - wm_w, top_y),
        wm_text,
        fill=text_color,
        latin_font=wm_lat,
        tamil_font=wm_ta,
    )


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
    brand_logo_path: Path | None = None,
) -> int:
    """Draw locked IG-safe HUD frame, 4-stage progress bar, brand badge, and disclosure."""
    is_light = bool(template.get("is_light"))
    geom = str(template.get("geometry") or "cinematic_letterbox_beam")
    layout_type = str(template.get("layout_type") or "editorial")
    acc_rgb = _hex_to_rgb(accent_hex, (59, 130, 246))
    sec_rgb = _hex_to_rgb(secondary_hex, (16, 185, 129))
    text_muted = str(template.get("text_muted") or ("#475569" if is_light else "#94A3B8"))

    # Top accent ribbon
    draw.rectangle([0, 0, REEL_W // 2, 10], fill=accent_hex)
    draw.rectangle([REEL_W // 2, 0, REEL_W, 10], fill=secondary_hex)

    if geom in ("luxury_double_gold", "emerald_launch_frame") or layout_type == "luxury_frame":
        draw.rectangle([28, 28, REEL_W - 28, REEL_H - 28], outline=(*acc_rgb, 185), width=2)
        draw.rectangle([40, 40, REEL_W - 40, REEL_H - 40], outline=(*sec_rgb, 95), width=1)
    elif geom in ("cyber_hud_brackets", "cyber_mesh_matrix") or layout_type == "cyber_grid":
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
    elif layout_type == "promo":
        draw.rectangle([IG_SAFE_LEFT, IG_SAFE_TOP - 14, REEL_W - IG_SAFE_RIGHT, IG_SAFE_TOP - 10], fill=secondary_hex)

    # Progress bar inside IG safe top margin
    bar_y = IG_SAFE_TOP
    gap = 10
    seg_w = (REEL_W - IG_SAFE_LEFT - IG_SAFE_RIGHT - gap * (stage_count - 1)) // stage_count
    inactive_bar = (203, 213, 225, 170) if is_light else (51, 65, 85, 190)
    for i in range(stage_count):
        sx0 = IG_SAFE_LEFT + i * (seg_w + gap)
        fill_col = secondary_hex if i == stage_index else (accent_hex if i < stage_index else inactive_bar)
        draw.rounded_rectangle([sx0, bar_y, sx0 + seg_w, bar_y + 7], radius=4, fill=fill_col)

    # Stage eyebrow + brand monogram/logo
    tag_y = bar_y + 20
    draw.rounded_rectangle([IG_SAFE_LEFT, tag_y + 5, IG_SAFE_LEFT + 8, tag_y + 29], radius=3, fill=secondary_hex)
    tag_lat, tag_ta = _load_font_pair(font_path, 23, bold=True)
    _draw_mixed_text(
        draw,
        (IG_SAFE_LEFT + 18, tag_y),
        f"{header_label[:22]}  ·  0{stage_index + 1}/0{stage_count}",
        fill=accent_hex,
        latin_font=tag_lat,
        tamil_font=tag_ta,
    )
    _draw_brand_badge(
        hud,
        draw,
        right_x=REEL_W - IG_SAFE_RIGHT,
        top_y=tag_y,
        brand_name=brand_name,
        accent_hex=accent_hex,
        secondary_hex=secondary_hex,
        text_color=text_muted,
        font_path=font_path,
        brand_logo_path=brand_logo_path,
    )

    # IG-safe affiliate disclosure anchored cleanly above Reels bottom chrome (y <= 1720)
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
            _draw_mixed_text(
                draw,
                (IG_SAFE_LEFT + 18, cy),
                ln,
                fill=disc_color,
                latin_font=disc_lat,
                tamil_font=disc_ta,
            )
            cy += 30
    return disc_top - 20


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
    background_config: dict[str, Any] | None = None,
    recent_background_ids: Iterable[str] = (),
    motion_style: str = "cinematic_zoom",
    product_image_paths: Iterable[str | Path] | None = None,
    preset_key: str | None = None,
    brand_logo_path: str | Path | None = None,
) -> dict[str, Any]:
    """Generate 4 Unified Graphic-to-Video RGBA storyboard scenes (bg + shadow + subject + HUD)."""
    if not has_media_rights and block_without_rights:
        raise PermissionError("Authorized product media is required to render a cinematic video.")

    tpl = resolve_graphic_to_video_template(preset_key=preset_key, template_id=template_id)
    cleaned_tid = (template_id or "").strip().lower()
    if cleaned_tid in CINEMATIC_TEMPLATE_BY_ID:
        cin_tpl_id = cleaned_tid
    else:
        cin_tpl_id = str(tpl.get("cinematic_template_id") or resolve_cinematic_template(template_id or preset_key)["id"])

    resolved_motion = resolve_motion_style(motion_style or str(tpl.get("default_animation") or "cinematic_zoom"))
    composition = str(resolved_motion.get("composition") or "editorial_hero")
    layout_type = str(tpl.get("layout_type") or "editorial")
    font_style = str(tpl.get("font_style") or "geometric")
    safe_price = _normalize_price_display(price_text)

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    bg_plan = resolve_scene_backgrounds(
        background_config=background_config,
        category=category,
        recent_background_ids=list(recent_background_ids),
        scene_count=4,
        template_spec=tpl,
    )
    sc_bgs = bg_plan["scenes"]

    # Honor custom BrandKit colors only when template is default or explicit brand override with no custom bg engine colors
    has_bg_custom = isinstance(background_config, dict) and (
        background_config.get("mode") in ("manual", "per_scene", "random")
        or bool(background_config.get("primary_color"))
    )

    def _scene_theme(i: int) -> dict[str, Any]:
        sbg = sc_bgs[i % len(sc_bgs)]
        apply_brand_accent = bool(
            brand_primary_color
            and background_config is None
            and tpl["id"] == "cinematic_tech"
        )
        eff_acc = _safe_hex(brand_primary_color, sbg["primary"]) if apply_brand_accent else sbg["primary"]
        eff_sec = _safe_hex(brand_secondary_color, sbg["secondary"]) if apply_brand_accent else sbg["secondary"]
        return {
            "bg_spec": sbg,
            "tpl": {
                **tpl,
                "is_light": bool(sbg["is_light"]),
                "text_primary": sbg["text_primary"],
                "text_muted": sbg["text_muted"],
            },
            "is_light": bool(sbg["is_light"]),
            "text_primary": sbg["text_primary"],
            "text_muted": sbg["text_muted"],
            "card_fill": tuple(sbg["card_fill_rgba"]),
            "cta_text": sbg["cta_text"],
            "accent_hex": eff_acc,
            "secondary_hex": eff_sec,
            "acc_rgb": _hex_to_rgb(eff_acc, (59, 130, 246)),
            "sec_rgb": _hex_to_rgb(eff_sec, (16, 185, 129)),
        }

    bg_hex = str(tpl.get("bg_top") or "#040A18")
    if brand_bg_color and not has_bg_custom and tpl["id"] == "cinematic_tech":
        bg_hex = _safe_hex(brand_bg_color, bg_hex)

    header_label = str(tpl.get("eyebrow") or "FEATURED PRODUCT")
    if tpl["id"] in ("summer_sale", "festival_promo") and not is_verified_deal:
        header_label = "FEATURED PRODUCT"

    img_path = (
        Path(product_image_path)
        if (has_media_rights and product_image_path and Path(product_image_path).exists())
        else None
    )
    closeup_path = (
        Path(product_closeup_path)
        if (has_media_rights and product_closeup_path and Path(product_closeup_path).exists())
        else img_path
    )
    authorized_paths: list[Path] = []
    if has_media_rights:
        for raw_p in (product_image_paths or []):
            if raw_p and Path(raw_p).exists():
                p_obj = Path(raw_p)
                if p_obj not in authorized_paths:
                    authorized_paths.append(p_obj)
        if img_path and img_path not in authorized_paths:
            authorized_paths.insert(0, img_path)

    scene_img_paths = assign_real_multi_angle_paths(
        authorized_paths,
        scene_count=4,
        closeup_fallback=closeup_path,
    )
    shadow_path = (
        Path(product_shadow_path)
        if (product_shadow_path and Path(product_shadow_path).exists())
        else None
    )
    logo_path = (
        Path(brand_logo_path)
        if (brand_logo_path and Path(brand_logo_path).exists())
        else None
    )
    used_text_only = len(authorized_paths) == 0

    full_title = _clean_full_title(product_title, max_chars=180)
    spec_items = [s.strip() for s in (specs or []) if s and s.strip()][:6]
    verified_counters = extract_verified_counters(spec_items, max_items=3)
    overrides = scene_overrides or {}
    content_w = REEL_W - IG_SAFE_LEFT - IG_SAFE_RIGHT
    scenes_out: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # SCENE 1 (0–3s): 50–65% Hero Product Reveal + Full Verified Title
    # ------------------------------------------------------------------
    t0 = _scene_theme(0)
    s1_ov = overrides.get("reveal", {})
    s1_hook_title = _clean_full_title(s1_ov.get("headline") or full_title, 180)
    s1_sub = s1_ov.get("subline") or ((merchant or "VERIFIED PICK").upper())

    bg1 = _draw_template_background_plate(
        template=t0["tpl"],
        accent_hex=t0["accent_hex"],
        secondary_hex=t0["secondary_hex"],
        bg_hex=bg_hex,
        scene_idx=0,
        bg_spec=t0["bg_spec"],
    )
    is_editorial_top = layout_type == "typography" or tpl.get("geometry") == "swiss_editorial_rule"
    hero_zone_1 = (64, 312, 1016, 1196) if is_editorial_top else (64, 204, 1016, 1110)
    subj1, shd1 = _prepare_subject_and_shadow_layers(
        image_path=scene_img_paths[0],
        shadow_path=shadow_path if scene_img_paths[0] == img_path else None,
        target_box=hero_zone_1,
        template=t0["tpl"],
        accent_hex=t0["accent_hex"],
        secondary_hex=t0["secondary_hex"],
        scene_idx=0,
        composition=composition,
    )
    hud1 = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    d1 = ImageDraw.Draw(hud1)
    bottom1 = _draw_hud_chrome(
        hud1,
        d1,
        template=t0["tpl"],
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=t0["accent_hex"],
        secondary_hex=t0["secondary_hex"],
        disclosure=disclosure,
        font_path=font_path,
        stage_index=0,
        brand_logo_path=logo_path,
    )

    if is_editorial_top:
        t_lat, t_ta, t_lines, t_sz = _fit_font_lines(
            d1, s1_hook_title, font_path=font_path, max_width=content_w, max_lines=2, start_size=44, min_size=26
        )
        ty = IG_SAFE_TOP + 58
        for ln in t_lines:
            _draw_shadowed_mixed_text(
                d1, (IG_SAFE_LEFT, ty), ln, fill=t0["text_primary"], latin_font=t_lat, tamil_font=t_ta, is_light=t0["is_light"]
            )
            ty += int(t_sz * 1.15)
        _draw_rounded_card(
            hud1,
            (IG_SAFE_LEFT, 1212, REEL_W - IG_SAFE_RIGHT, bottom1),
            radius=24,
            fill_rgba=t0["card_fill"],
            border_rgba=(*t0["acc_rgb"], 145),
            border_width=2,
            shadow=True,
        )
        m_lat, m_ta = _load_font_pair(font_path, 28, bold=True)
        _draw_centered_mixed_text(
            d1,
            REEL_W // 2,
            1248,
            f"{s1_sub}  ·  {safe_price}",
            fill=t0["secondary_hex"],
            latin_font=m_lat,
            tamil_font=m_ta,
        )
    else:
        dock_top = 1126
        dock_bot = bottom1
        _draw_rounded_card(
            hud1,
            (IG_SAFE_LEFT, dock_top, REEL_W - IG_SAFE_RIGHT, dock_bot),
            radius=28,
            fill_rgba=t0["card_fill"],
            border_rgba=(*t0["acc_rgb"], 160),
            border_width=2,
            shadow=True,
        )
        d1.rounded_rectangle(
            [IG_SAFE_LEFT + 32, dock_top + 26, IG_SAFE_LEFT + 116, dock_top + 33],
            radius=4,
            fill=t0["secondary_hex"],
        )
        m_lat, m_ta = _load_font_pair(font_path, 24, bold=True)
        _draw_mixed_text(
            d1,
            (IG_SAFE_LEFT + 132, dock_top + 16),
            s1_sub,
            fill=t0["secondary_hex"],
            latin_font=m_lat,
            tamil_font=m_ta,
        )

        title_start_sz = 54 if font_style in ("bold", "editorial") else 50
        t_lat, t_ta, t_lines, t_sz = _fit_font_lines(
            d1,
            s1_hook_title,
            font_path=font_path,
            max_width=content_w - 64,
            max_lines=4,
            start_size=title_start_sz,
            min_size=28,
        )
        line_h = int(t_sz * 1.18)
        y1 = dock_top + 60
        for ln in t_lines:
            if y1 + line_h > dock_bot - 64:
                break
            _draw_shadowed_mixed_text(
                d1,
                (IG_SAFE_LEFT + 32, y1),
                ln,
                fill=t0["text_primary"],
                latin_font=t_lat,
                tamil_font=t_ta,
                is_light=t0["is_light"],
            )
            y1 += line_h

        p_lat, p_ta = _load_font_pair(font_path, 30, bold=True)
        _draw_mixed_text(
            d1,
            (IG_SAFE_LEFT + 32, dock_bot - 56),
            safe_price,
            fill=t0["accent_hex"],
            latin_font=p_lat,
            tamil_font=p_ta,
        )

    # ------------------------------------------------------------------
    # SCENE 2 (3–8s): 50–65% Product Spotlight + Primary Feature Card
    # ------------------------------------------------------------------
    t1 = _scene_theme(1)
    s2_ov = overrides.get("feature", {})
    main_feature = s2_ov.get("headline") or (spec_items[0] if spec_items else full_title)
    s2_eyebrow = s2_ov.get("subline") or (
        "முக்கிய சிறப்பம்சம்"
        if (language == "ta" and spec_items)
        else "KEY VERIFIED HIGHLIGHT"
        if spec_items
        else "LISTING SPOTLIGHT"
    )
    is_split = layout_type == "split" or composition == "split_features"
    s2_aspect = _measure_visible_subject_aspect(scene_img_paths[1])
    use_side_rail = is_split and s2_aspect <= 0.72
    # Keep 880px vertical target zone so all products (square/tall/wide) maintain 50-65% height without clipping
    s2_box = (64, 204, 744, 1084) if use_side_rail else (64, 204, 1016, 1084)

    bg2 = _draw_template_background_plate(
        template=t1["tpl"],
        accent_hex=t1["accent_hex"],
        secondary_hex=t1["secondary_hex"],
        bg_hex=bg_hex,
        scene_idx=1,
        bg_spec=t1["bg_spec"],
    )
    subj2, shd2 = _prepare_subject_and_shadow_layers(
        image_path=scene_img_paths[1],
        shadow_path=shadow_path if scene_img_paths[1] == img_path else None,
        target_box=s2_box,
        template=t1["tpl"],
        accent_hex=t1["accent_hex"],
        secondary_hex=t1["secondary_hex"],
        scene_idx=1,
        composition=composition,
    )
    hud2 = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(hud2)
    bottom2 = _draw_hud_chrome(
        hud2,
        d2,
        template=t1["tpl"],
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=t1["accent_hex"],
        secondary_hex=t1["secondary_hex"],
        disclosure=disclosure,
        font_path=font_path,
        stage_index=1,
        brand_logo_path=logo_path,
    )

    if use_side_rail:
        rail_x0, rail_y0, rail_x1, rail_y1 = 762, 212, REEL_W - IG_SAFE_RIGHT, 1076
        _draw_rounded_card(
            hud2,
            (rail_x0, rail_y0, rail_x1, rail_y1),
            radius=24,
            fill_rgba=t1["card_fill"],
            border_rgba=(*t1["acc_rgb"], 155),
            border_width=2,
            shadow=True,
        )
        r_lat, r_ta = _load_font_pair(font_path, 22, bold=True)
        _draw_centered_mixed_text(
            d2,
            (rail_x0 + rail_x1) // 2,
            rail_y0 + 34,
            "02",
            fill=t1["secondary_hex"],
            latin_font=r_lat,
            tamil_font=r_ta,
        )
        cat_lbl = (category or merchant or "VERIFIED")[:12].upper()
        c_lat, c_ta = _load_font_pair(font_path, 20, bold=True)
        c_lines = wrap_mixed_text(d2, cat_lbl, c_lat, c_ta, rail_x1 - rail_x0 - 20, max_lines=3)
        cy_rail = rail_y0 + 96
        for ln in c_lines:
            _draw_centered_mixed_text(
                d2,
                (rail_x0 + rail_x1) // 2,
                cy_rail,
                ln,
                fill=t1["text_primary"],
                latin_font=c_lat,
                tamil_font=c_ta,
            )
            cy_rail += 30
        _draw_centered_mixed_text(
            d2,
            (rail_x0 + rail_x1) // 2,
            rail_y1 - 80,
            tpl["label"][:12].upper(),
            fill=t1["accent_hex"],
            latin_font=c_lat,
            tamil_font=c_ta,
        )

    feat_card_top = 1100
    feat_card_bot = bottom2
    _draw_rounded_card(
        hud2,
        (IG_SAFE_LEFT, feat_card_top, REEL_W - IG_SAFE_RIGHT, feat_card_bot),
        radius=32,
        fill_rgba=t1["card_fill"],
        border_rgba=(*t1["sec_rgb"], 175),
        border_width=3,
        shadow=True,
    )

    if is_split and not use_side_rail:
        # Split deck in lower card preserves asymmetric editorial aesthetic while keeping 50-65% hero size
        sidebar_w = 248
        sb_x0 = IG_SAFE_LEFT + 18
        sb_x1 = sb_x0 + sidebar_w
        _draw_rounded_card(
            hud2,
            (sb_x0, feat_card_top + 18, sb_x1, feat_card_bot - 18),
            radius=22,
            fill_rgba=(*t1["acc_rgb"], 28),
            border_rgba=(*t1["acc_rgb"], 130),
            border_width=2,
            shadow=False,
        )
        r_lat, r_ta = _load_font_pair(font_path, 34, bold=True)
        _draw_centered_mixed_text(
            d2,
            (sb_x0 + sb_x1) // 2,
            feat_card_top + 46,
            "02",
            fill=t1["secondary_hex"],
            latin_font=r_lat,
            tamil_font=r_ta,
        )
        cat_lbl = (category or merchant or "VERIFIED")[:14].upper()
        c_lat, c_ta = _load_font_pair(font_path, 21, bold=True)
        c_lines = wrap_mixed_text(d2, cat_lbl, c_lat, c_ta, sidebar_w - 24, max_lines=2)
        cy_sb = feat_card_top + 108
        for ln in c_lines:
            _draw_centered_mixed_text(
                d2,
                (sb_x0 + sb_x1) // 2,
                cy_sb,
                ln,
                fill=t1["text_primary"],
                latin_font=c_lat,
                tamil_font=c_ta,
            )
            cy_sb += 28
        _draw_centered_mixed_text(
            d2,
            (sb_x0 + sb_x1) // 2,
            feat_card_bot - 64,
            tpl["label"][:14].upper(),
            fill=t1["accent_hex"],
            latin_font=c_lat,
            tamil_font=c_ta,
        )
        txt_x = sb_x1 + 32
        txt_max_w = (REEL_W - IG_SAFE_RIGHT - 28) - txt_x
        _draw_check_icon(d2, txt_x + 14, feat_card_top + 56, 20, t1["secondary_hex"])
        eb_lat, eb_ta = _load_font_pair(font_path, 23, bold=True)
        _draw_mixed_text(
            d2,
            (txt_x + 48, feat_card_top + 41),
            s2_eyebrow,
            fill=t1["accent_hex"],
            latin_font=eb_lat,
            tamil_font=eb_ta,
        )
        f_lat, f_ta, f_lines, f_sz = _fit_font_lines(
            d2,
            main_feature,
            font_path=font_path,
            max_width=txt_max_w,
            max_lines=5,
            start_size=44,
            min_size=26,
        )
        fy = feat_card_top + 96
        for ln in f_lines:
            if fy + int(f_sz * 1.22) > feat_card_bot - 22:
                break
            _draw_shadowed_mixed_text(
                d2,
                (txt_x, fy),
                ln,
                fill=t1["text_primary"],
                latin_font=f_lat,
                tamil_font=f_ta,
                is_light=t1["is_light"],
            )
            fy += int(f_sz * 1.22)
        if len(spec_items) > 1 and fy + 40 <= feat_card_bot - 16:
            sub2_lat, sub2_ta = _load_font_pair(font_path, 23, bold=False)
            sub2_lines = wrap_mixed_text(d2, spec_items[1], sub2_lat, sub2_ta, txt_max_w, max_lines=1)
            if sub2_lines:
                _draw_mixed_text(
                    d2,
                    (txt_x, feat_card_bot - 48),
                    f"+ {sub2_lines[0]}",
                    fill=t1["text_muted"],
                    latin_font=sub2_lat,
                    tamil_font=sub2_ta,
                )
    else:
        d2.rounded_rectangle(
            [IG_SAFE_LEFT + 22, feat_card_top + 34, IG_SAFE_LEFT + 34, feat_card_bot - 34],
            radius=6,
            fill=t1["secondary_hex"],
        )
        _draw_check_icon(d2, IG_SAFE_LEFT + 82, feat_card_top + 60, 22, t1["secondary_hex"])
        eb_lat, eb_ta = _load_font_pair(font_path, 24, bold=True)
        _draw_mixed_text(
            d2,
            (IG_SAFE_LEFT + 122, feat_card_top + 45),
            s2_eyebrow,
            fill=t1["accent_hex"],
            latin_font=eb_lat,
            tamil_font=eb_ta,
        )

        f_lat, f_ta, f_lines, f_sz = _fit_font_lines(
            d2,
            main_feature,
            font_path=font_path,
            max_width=content_w - 108,
            max_lines=5,
            start_size=46,
            min_size=26,
        )
        fy = feat_card_top + 102
        for ln in f_lines:
            if fy + int(f_sz * 1.22) > feat_card_bot - 22:
                break
            _draw_shadowed_mixed_text(
                d2,
                (IG_SAFE_LEFT + 58, fy),
                ln,
                fill=t1["text_primary"],
                latin_font=f_lat,
                tamil_font=f_ta,
                is_light=t1["is_light"],
            )
            fy += int(f_sz * 1.22)

        if len(spec_items) > 1 and fy + 40 <= feat_card_bot - 16:
            sub2_lat, sub2_ta = _load_font_pair(font_path, 24, bold=False)
            sub2_lines = wrap_mixed_text(d2, spec_items[1], sub2_lat, sub2_ta, content_w - 108, max_lines=1)
            if sub2_lines:
                _draw_mixed_text(
                    d2,
                    (IG_SAFE_LEFT + 58, feat_card_bot - 50),
                    f"+ {sub2_lines[0]}",
                    fill=t1["text_muted"],
                    latin_font=sub2_lat,
                    tamil_font=sub2_ta,
                )

    # ------------------------------------------------------------------
    # SCENE 3 (8–14s): 50–65% Hero Anchored + Verified Specs / Comparison Deck
    # ------------------------------------------------------------------
    t2 = _scene_theme(2)
    s3_ov = overrides.get("specs", {})
    s3_heading = s3_ov.get("headline") or (
        "சரிபார்க்கப்பட்ட விவரங்கள்"
        if language == "ta"
        else ("Spec Breakdown" if layout_type == "comparison" else "Verified Specifications")
    )
    visible_specs = spec_items[1:5] if len(spec_items) > 1 else spec_items[:4]
    if s3_ov.get("subline"):
        visible_specs = [x.strip() for x in str(s3_ov["subline"]).split("|") if x.strip()][:4] or visible_specs

    bg3 = _draw_template_background_plate(
        template=t2["tpl"],
        accent_hex=t2["accent_hex"],
        secondary_hex=t2["secondary_hex"],
        bg_hex=bg_hex,
        scene_idx=2,
        bg_spec=t2["bg_spec"],
    )
    # 840px tall target box keeps trimmed square/portrait products at 51-56% of usable height
    subj3, shd3 = _prepare_subject_and_shadow_layers(
        image_path=scene_img_paths[2],
        shadow_path=shadow_path if scene_img_paths[2] == img_path else None,
        target_box=(64, 204, 1016, 1044),
        template=t2["tpl"],
        accent_hex=t2["accent_hex"],
        secondary_hex=t2["secondary_hex"],
        scene_idx=2,
        composition=composition,
    )
    hud3 = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    d3 = ImageDraw.Draw(hud3)
    bottom3 = _draw_hud_chrome(
        hud3,
        d3,
        template=t2["tpl"],
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=t2["accent_hex"],
        secondary_hex=t2["secondary_hex"],
        disclosure=disclosure,
        font_path=font_path,
        stage_index=2,
        brand_logo_path=logo_path,
    )

    spec_start_y = 1060
    hl_lat, hl_ta = _load_font_pair(font_path, 38, bold=True)
    _draw_shadowed_mixed_text(
        d3,
        (IG_SAFE_LEFT, spec_start_y),
        s3_heading,
        fill=t2["text_primary"],
        latin_font=hl_lat,
        tamil_font=hl_ta,
        is_light=t2["is_light"],
    )
    d3.rounded_rectangle(
        [IG_SAFE_LEFT, spec_start_y + 48, IG_SAFE_LEFT + 180, spec_start_y + 55],
        radius=4,
        fill=t2["secondary_hex"],
    )

    cy = spec_start_y + 70
    if verified_counters:
        cnt_gap = 14
        cnt_w = (content_w - cnt_gap * (len(verified_counters) - 1)) // len(verified_counters)
        cnt_h = 80
        cv_lat, cv_ta = _load_font_pair(font_path, 32, bold=True)
        cl_lat, cl_ta = _load_font_pair(font_path, 16, bold=True)
        for ci, c_item in enumerate(verified_counters):
            cx0 = IG_SAFE_LEFT + ci * (cnt_w + cnt_gap)
            _draw_rounded_card(
                hud3,
                (cx0, cy, cx0 + cnt_w, cy + cnt_h),
                radius=18,
                fill_rgba=t2["card_fill"],
                border_rgba=(*t2["acc_rgb"], 165),
                border_width=2,
                shadow=True,
            )
            _draw_centered_mixed_text(
                d3, cx0 + cnt_w // 2, cy + 11, c_item["value"], fill=t2["accent_hex"], latin_font=cv_lat, tamil_font=cv_ta
            )
            _draw_centered_mixed_text(
                d3, cx0 + cnt_w // 2, cy + 49, c_item["label"][:18], fill=t2["text_muted"], latin_font=cl_lat, tamil_font=cl_ta
            )
        cy += cnt_h + 12

    avail3 = max(120, bottom3 - cy)
    if visible_specs and layout_type in ("comparison", "spec_grid"):
        # Structured 2-column grid for feature_breakdown & verified_comparison templates
        grid_specs = visible_specs[:4]
        cols = 2
        rows = (len(grid_specs) + 1) // 2
        col_gap = 16
        row_gap = 14
        tile_w = (content_w - col_gap) // cols
        tile_h = min(190, max(106, (avail3 - row_gap * max(0, rows - 1)) // max(1, rows)))
        sp_lat, sp_ta = _load_font_pair(font_path, 25, bold=True)
        num_lat, num_ta = _load_font_pair(font_path, 23, bold=True)
        for s_idx, spec_item in enumerate(grid_specs):
            r_i = s_idx // cols
            c_i = s_idx % cols
            tx0 = IG_SAFE_LEFT + c_i * (tile_w + col_gap)
            ty0 = cy + r_i * (tile_h + row_gap)
            if ty0 + tile_h > bottom3:
                break
            _draw_rounded_card(
                hud3,
                (tx0, ty0, tx0 + tile_w, ty0 + tile_h),
                radius=20,
                fill_rgba=t2["card_fill"],
                border_rgba=(*t2["sec_rgb"], 145) if s_idx % 2 == 0 else (*t2["acc_rgb"], 145),
                border_width=2,
                shadow=True,
            )
            badge_col = t2["secondary_hex"] if s_idx % 2 == 0 else t2["accent_hex"]
            _draw_mixed_text(d3, (tx0 + 20, ty0 + 16), f"0{s_idx + 1}", fill=badge_col, latin_font=num_lat, tamil_font=num_ta)
            lines = wrap_mixed_text(d3, spec_item, sp_lat, sp_ta, tile_w - 40, max_lines=3)
            lty = ty0 + 48
            for ln in lines:
                if lty + 30 > ty0 + tile_h - 10:
                    break
                _draw_mixed_text(d3, (tx0 + 20, lty), ln, fill=t2["text_primary"], latin_font=sp_lat, tamil_font=sp_ta)
                lty += 30
    elif visible_specs:
        cards = visible_specs[:3]
        gap = 12
        card_h = min(150, max(96, (avail3 - gap * (len(cards) - 1)) // len(cards)))
        font_sz = 28 if card_h >= 115 else 25
        sp_lat, sp_ta = _load_font_pair(font_path, font_sz, bold=True)
        num_lat, num_ta = _load_font_pair(font_path, 34, bold=True)
        for idx, spec_item in enumerate(cards, start=1):
            if cy + card_h > bottom3:
                break
            _draw_rounded_card(
                hud3,
                (IG_SAFE_LEFT, cy, REEL_W - IG_SAFE_RIGHT, cy + card_h),
                radius=22,
                fill_rgba=t2["card_fill"],
                border_rgba=(*t2["acc_rgb"], 130) if idx % 2 == 0 else (*t2["sec_rgb"], 140),
                border_width=2,
                shadow=True,
            )
            stripe_col = t2["accent_hex"] if idx % 2 == 0 else t2["secondary_hex"]
            d3.rounded_rectangle(
                [IG_SAFE_LEFT, cy + 14, IG_SAFE_LEFT + 10, cy + card_h - 14],
                radius=4,
                fill=stripe_col,
            )
            _draw_mixed_text(
                d3,
                (IG_SAFE_LEFT + 30, cy + max(14, (card_h - 44) // 2)),
                f"0{idx}",
                fill=stripe_col,
                latin_font=num_lat,
                tamil_font=num_ta,
            )
            lines = wrap_mixed_text(d3, spec_item, sp_lat, sp_ta, content_w - 142, max_lines=2)
            line_step = 36 if font_sz >= 30 else 32
            ty = cy + max(14, (card_h - len(lines) * line_step) // 2)
            for ln in lines:
                _draw_mixed_text(
                    d3,
                    (IG_SAFE_LEFT + 108, ty),
                    ln,
                    fill=t2["text_primary"],
                    latin_font=sp_lat,
                    tamil_font=sp_ta,
                )
                ty += line_step
            cy += card_h + gap
    else:
        _draw_rounded_card(
            hud3,
            (IG_SAFE_LEFT, cy, REEL_W - IG_SAFE_RIGHT, min(bottom3, cy + 360)),
            radius=28,
            fill_rgba=t2["card_fill"],
            border_rgba=(*t2["acc_rgb"], 150),
            border_width=2,
            shadow=True,
        )
        _draw_spark_icon(d3, REEL_W // 2, cy + 82, 28, t2["accent_hex"])
        m3_lat, m3_ta = _load_font_pair(font_path, 40, bold=True)
        _draw_centered_mixed_text(
            d3, REEL_W // 2, cy + 138, merchant, fill=t2["text_primary"], latin_font=m3_lat, tamil_font=m3_ta
        )
        sub3 = (
            "விலை மற்றும் இருப்பு அதிகாரப்பூர்வ தளத்தில் சரிபார்க்கவும்."
            if language == "ta"
            else "Verified listing details available on storefront."
        )
        s3_lat, s3_ta = _load_font_pair(font_path, 26, bold=False)
        _draw_centered_mixed_text(
            d3, REEL_W // 2, cy + 204, sub3, fill=t2["text_muted"], latin_font=s3_lat, tamil_font=s3_ta
        )

    # ------------------------------------------------------------------
    # SCENE 4 (14–20s): 50–65% Closing Hero + Verified Price + Link-in-Bio CTA
    # ------------------------------------------------------------------
    t3 = _scene_theme(3)
    s4_ov = overrides.get("cta", {})
    cta_label = s4_ov.get("headline") or (
        "இணைப்பு வழியே விவரங்களைப் பார்க்க  →"
        if language == "ta"
        else "Link in Bio · View Product  →"
    )
    cta_sub = s4_ov.get("subline") or full_title

    bg4 = _draw_template_background_plate(
        template=t3["tpl"],
        accent_hex=t3["accent_hex"],
        secondary_hex=t3["secondary_hex"],
        bg_hex=bg_hex,
        scene_idx=3,
        bg_spec=t3["bg_spec"],
    )
    # 860px tall target box keeps trimmed square/portrait products at 52-57% of usable frame during CTA
    subj4, shd4 = _prepare_subject_and_shadow_layers(
        image_path=scene_img_paths[3],
        shadow_path=shadow_path if scene_img_paths[3] == img_path else None,
        target_box=(64, 204, 1016, 1064),
        template=t3["tpl"],
        accent_hex=t3["accent_hex"],
        secondary_hex=t3["secondary_hex"],
        scene_idx=3,
        composition=composition,
    )
    hud4 = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    d4 = ImageDraw.Draw(hud4)
    bottom4 = _draw_hud_chrome(
        hud4,
        d4,
        template=t3["tpl"],
        header_label=header_label,
        brand_name=brand_name,
        accent_hex=t3["accent_hex"],
        secondary_hex=t3["secondary_hex"],
        disclosure=disclosure,
        font_path=font_path,
        stage_index=3,
        brand_logo_path=logo_path,
    )

    recap_top = 1082
    recap_bot = bottom4
    _draw_rounded_card(
        hud4,
        (IG_SAFE_LEFT, recap_top, REEL_W - IG_SAFE_RIGHT, recap_bot),
        radius=32,
        fill_rgba=t3["card_fill"],
        border_rgba=(*t3["acc_rgb"], 175),
        border_width=3,
        shadow=True,
    )
    d4.rounded_rectangle(
        [IG_SAFE_LEFT + 220, recap_top, REEL_W - IG_SAFE_RIGHT - 220, recap_top + 8],
        radius=4,
        fill=t3["secondary_hex"],
    )

    rt_lat, rt_ta, rt_lines, rt_sz = _fit_font_lines(
        d4, cta_sub, font_path=font_path, max_width=content_w - 76, max_lines=2, start_size=38, min_size=26
    )
    ry = recap_top + 24
    for ln in rt_lines:
        _draw_centered_mixed_text(
            d4, REEL_W // 2, ry, ln, fill=t3["text_primary"], latin_font=rt_lat, tamil_font=rt_ta
        )
        ry += int(rt_sz * 1.18)

    ry += 12
    ry = _draw_price_block(
        hud4,
        d4,
        x=IG_SAFE_LEFT + 34,
        y=ry,
        max_width=content_w - 68,
        price_text=safe_price,
        original_price_text=original_price_text,
        is_verified_deal=is_verified_deal,
        secondary_hex=t3["secondary_hex"],
        font_path=font_path,
        large=True,
    )

    cta_lat, cta_ta = _load_font_pair(font_path, 32, bold=True)
    cta_w = min(content_w - 68, max(520, int(_measure_mixed_width(d4, cta_label, cta_lat, cta_ta) + 96)))
    cta_h = 88
    cta_x0 = (REEL_W - cta_w) // 2
    cta_y0 = min(recap_bot - cta_h - 22, max(ry + 14, recap_bot - cta_h - 28))
    _draw_rounded_card(
        hud4,
        (cta_x0, cta_y0, cta_x0 + cta_w, cta_y0 + cta_h),
        radius=22,
        fill_rgba=(*t3["acc_rgb"], 250),
        border_rgba=(*t3["sec_rgb"], 210),
        border_width=3,
        shadow=True,
    )
    sheen = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).rounded_rectangle(
        [cta_x0 + 6, cta_y0 + 5, cta_x0 + cta_w - 6, cta_y0 + cta_h // 2],
        radius=16,
        fill=(255, 255, 255, 42),
    )
    hud4 = Image.alpha_composite(hud4, sheen)
    d4 = ImageDraw.Draw(hud4)
    _draw_centered_mixed_text(
        d4, REEL_W // 2, cta_y0 + 25, cta_label, fill=t3["cta_text"], latin_font=cta_lat, tamil_font=cta_ta
    )

    scene_specs = [
        ("reveal", "0-3s", bg1, shd1, subj1, hud1, t0["bg_spec"]),
        ("hero_feature", "3-8s", bg2, shd2, subj2, hud2, t1["bg_spec"]),
        ("specs", "8-14s", bg3, shd3, subj3, hud3, t2["bg_spec"]),
        ("cta", "14-20s", bg4, shd4, subj4, hud4, t3["bg_spec"]),
    ]
    layer_hashes: dict[str, str] = {}
    for idx, (name, window, bg_im, shd_im, subj_im, hud_im, sbg) in enumerate(scene_specs, start=1):
        bg_p = out_dir / f"v3_layer_{idx:02d}_bg.png"
        shd_p = out_dir / f"v3_layer_{idx:02d}_shadow.png"
        subj_p = out_dir / f"v3_layer_{idx:02d}_subj.png"
        hud_p = out_dir / f"v3_layer_{idx:02d}_hud.png"
        prev_p = out_dir / f"v3_showcase_{idx:02d}_{name}.png"

        bg_im.save(bg_p, format="PNG")
        shd_im.save(shd_p, format="PNG")
        subj_im.save(subj_p, format="PNG")
        hud_im.save(hud_p, format="PNG")

        bg_crop = bg_im.resize((REEL_W, REEL_H), Image.Resampling.BILINEAR)
        comp = Image.alpha_composite(bg_crop, shd_im)
        comp = Image.alpha_composite(comp, subj_im)
        comp = Image.alpha_composite(comp, hud_im).convert("RGB")
        comp.save(prev_p, format="PNG", optimize=True)

        layer_hashes[f"scene_{idx}_bg"] = _sha256_prefix(bg_p)
        layer_hashes[f"scene_{idx}_shadow"] = _sha256_prefix(shd_p)
        layer_hashes[f"scene_{idx}_subj"] = _sha256_prefix(subj_p)
        layer_hashes[f"scene_{idx}_hud"] = _sha256_prefix(hud_p)

        scenes_out.append(
            {
                "name": name,
                "window": window,
                "path": str(prev_p),
                "bg_path": str(bg_p),
                "shadow_path": str(shd_p),
                "subject_path": str(subj_p),
                "hud_path": str(hud_p),
                "bg_spec": sbg,
            }
        )

    return {
        "renderer_version": RENDERER_VERSION,
        "scenes": scenes_out,
        "scene_count": len(scenes_out),
        "template_id": cin_tpl_id,
        "graphic_template_id": tpl["id"],
        "graphic_template_label": tpl["label"],
        "template_label": tpl["label"],
        "template_geometry": tpl["geometry"],
        "layout_type": layout_type,
        "font_style": font_style,
        "motion_style": resolved_motion["id"],
        "motion_composition": composition,
        "multi_angle_count": len(authorized_paths),
        "verified_counters_count": len(verified_counters),
        "background_engine": {
            "mode": bg_plan["mode"],
            "preset_id": bg_plan["preset_id"],
            "preset_label": bg_plan["preset_label"],
            "primary_color": bg_plan["primary_color"],
            "secondary_color": bg_plan["secondary_color"],
            "gradient_intensity": bg_plan["gradient_intensity"],
            "spotlight_position": bg_plan["spotlight_position"],
            "bg_blur": bg_plan["bg_blur"],
            "is_light": bg_plan["is_light"],
            "scene_background_ids": bg_plan["scene_background_ids"],
        },
        "used_text_only_fallback": used_text_only,
        "raqm_enabled": check_raqm_support(),
        "header_label": header_label,
        "is_verified_deal": bool(is_verified_deal),
        "font_diagnostics": get_font_diagnostics(),
        "layered_composition": True,
        "layer_hashes": layer_hashes,
        "structure": "0-3s reveal | 3-8s hero_feature | 8-14s specs | 14-20s cta",
    }
