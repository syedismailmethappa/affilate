"""Independent multi-layer RGBA storyboard generator for 1080x1920 cinematic Reels.

Architecture:
Instead of baking flat full-frame PNGs where titles and disclosures zoom awkwardly,
this module generates separate crisp RGBA layers for each of the 4 scenes:
  1. bg_s{i}.png      (1240x2204 rich template geometry plate — spotlight beam, cyber HUD, frosted cards, studio floor, gold frame, etc.)
  2. subj_s{i}.png    (transparent product silhouette / macro crop / framed media — animated independently in FFmpeg)
  3. hud_s{i}.png     (1080x1920 crisp RGBA overlay with brand, Tamil/English mixed typography, progress bar, spec vector icons, CTA & IG-safe affiliate disclosure)
  4. preview_s{i}.png (1080x1920 flattened preview for instant inspection and fallback)

Safe Area Compliance (Instagram Reels 1080x1920):
- Top 145px kept clear of critical titles/buttons (only thin accent line / progress strip).
- Bottom 210px kept clear of Instagram Reels caption/CTA chrome; disclosure sits safely above.
"""
from __future__ import annotations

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

REEL_W = 1080
REEL_H = 1920
BG_W = 1240
BG_H = 2204

# Conservative Instagram Reels 9:16 safe margins
IG_SAFE_LEFT = 72
IG_SAFE_RIGHT = 72
IG_SAFE_TOP = 148
IG_SAFE_BOTTOM_CHROME = 205  # y >= 1715 reserved for IG bottom caption/music ticker


def _shorten_title_for_mobile(title: str, max_chars: int = 72) -> str:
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
    min_size: int = 24,
    bold: bool = True,
) -> tuple[Any, Any, list[str], int]:
    """Auto-scale font down cleanly until mixed Tamil/English headline fits without clipping."""
    size = start_size
    while size >= min_size:
        lat_f, ta_f = _load_font_pair(font_path, size, bold=bold)
        lines = wrap_mixed_text(draw, text, lat_f, ta_f, max_width, max_lines=max_lines)
        # If no forced ellipsis or we hit min size, use this size
        if not lines or not lines[-1].endswith("...") or size == min_size:
            return lat_f, ta_f, lines, size
        size -= 4
    lat_f, ta_f = _load_font_pair(font_path, min_size, bold=bold)
    return lat_f, ta_f, wrap_mixed_text(draw, text, lat_f, ta_f, max_width, max_lines=max_lines), min_size


def _draw_template_background_plate(
    *,
    template: dict[str, Any],
    accent_hex: str,
    secondary_hex: str,
    bg_hex: str,
    scene_idx: int,
) -> Image.Image:
    """Render template-specific architectural lighting & depth at 1240x2204 for parallax background motion."""
    geom = template["geometry"]
    is_light = bool(template.get("is_light"))
    bg_top = bg_hex if not is_light else template["bg_top"]
    bg_bot = template["bg_bottom"]

    plate = _create_premium_backdrop(BG_W, BG_H, bg_top, bg_bot, accent_hex, secondary_hex).convert("RGBA")
    overlay = Image.new("RGBA", (BG_W, BG_H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    acc = _hex_to_rgb(accent_hex, (59, 130, 246))
    sec = _hex_to_rgb(secondary_hex, (16, 185, 129))

    if geom == "studio_cyclorama":
        # Bright minimalist gallery studio floor gradient + subtle pedestal arc
        od.rectangle([0, int(BG_H * 0.56), BG_W, BG_H], fill=(226, 232, 240, 145))
        od.ellipse([140, 960, BG_W - 140, 1180], fill=(148, 163, 184, 52))
    elif geom == "overhead_stage_cone" or geom == "cinematic_letterbox_beam":
        # Dramatic theatrical top-down light cone illuminating product stage
        cone_alpha = 46 if scene_idx % 2 == 0 else 36
        od.polygon([(BG_W // 2 - 90, 0), (BG_W // 2 + 90, 0), (BG_W - 60, 1280), (60, 1280)], fill=(*acc, cone_alpha))
        od.ellipse([170, 960, BG_W - 170, 1190], fill=(*acc, 55))
    elif geom == "kinetic_diagonal_slash" or geom == "aurora_diagonal_wash":
        shift = scene_idx * 35
        od.polygon(
            [(0, 180 + shift), (BG_W, 0), (BG_W, 740 + shift), (0, 980)],
            fill=(*acc, 44),
        )
        od.polygon(
            [(220, 1200 - shift), (BG_W, 920), (BG_W, 1460), (0, 1740)],
            fill=(*sec, 30),
        )
    elif geom == "cyber_hud_brackets":
        # High-precision optical grid & corner coordinate ticks
        for gx in range(80, BG_W, 80):
            od.line([(gx, 0), (gx, BG_H)], fill=(*sec, 20), width=1)
        for gy in range(80, BG_H, 80):
            od.line([(0, gy), (BG_W, gy)], fill=(*acc, 22), width=1)
        od.ellipse([180, 420, BG_W - 180, 1240], outline=(*sec, 65), width=2)
    elif geom == "floating_pedestal_halo":
        od.ellipse([180, 380, BG_W - 180, 1180], fill=(*acc, 48))
        od.ellipse([260, 1020, BG_W - 260, 1160], fill=(*sec, 72))
    elif geom == "frosted_glass_layers":
        od.ellipse([-120, 240, 620, 980], fill=(*acc, 78))
        od.ellipse([640, 740, BG_W + 140, 1520], fill=(*sec, 62))
    elif geom == "luxury_double_gold":
        od.ellipse([240, 360, BG_W - 240, 1160], fill=(*acc, 32))
    elif geom == "dual_macro_loupe":
        od.ellipse([200, 340, BG_W - 200, 1140], outline=(*acc, 75), width=3)
        od.ellipse([260, 400, BG_W - 260, 1080], fill=(*acc, 28))

    # Ambient light sweep streak (varied per scene)
    sweep_x = 180 + scene_idx * 180
    od.polygon(
        [(sweep_x, 0), (sweep_x + 210, 0), (max(0, sweep_x - 320), BG_H), (max(0, sweep_x - 530), BG_H)],
        fill=(255, 255, 255, 16 if not is_light else 42),
    )

    overlay = overlay.filter(ImageFilter.GaussianBlur(radius=38))
    return Image.alpha_composite(plate, overlay).convert("RGBA")


def _prepare_subject_layer(
    *,
    image_path: Path | None,
    shadow_path: Path | None,
    target_box: tuple[int, int, int, int],
    template: dict[str, Any],
    accent_hex: str,
) -> Image.Image:
    """Create transparent 1080x1920 subject layer containing only the product visual + shadow."""
    layer = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    if not image_path or not image_path.exists():
        return layer

    x0, y0, x1, y1 = target_box
    bw = max(64, x1 - x0)
    bh = max(64, y1 - y0)
    is_light = bool(template.get("is_light"))
    acc_rgb = _hex_to_rgb(accent_hex, (59, 130, 246))

    with Image.open(image_path) as raw:
        subj = raw.convert("RGBA")

    has_alpha = subj.getchannel("A").getextrema()[0] < 245
    ratio = min((bw * 0.90) / max(1, subj.width), (bh * 0.90) / max(1, subj.height))
    nw = max(1, int(round(subj.width * ratio)))
    nh = max(1, int(round(subj.height * ratio)))
    resized = subj.resize((nw, nh), Image.Resampling.LANCZOS)

    px = x0 + (bw - nw) // 2
    py = y0 + (bh - nh) // 2

    if has_alpha:
        # Realistic studio contact drop shadow + subtle ambient rim behind transparent product
        if shadow_path and shadow_path.exists():
            with Image.open(shadow_path) as sh_raw:
                sh_res = sh_raw.convert("RGBA").resize((nw, nh), Image.Resampling.LANCZOS)
                layer.paste(sh_res, (px, py + 18), sh_res)
        else:
            sh_mask = resized.getchannel("A").filter(ImageFilter.GaussianBlur(radius=18))
            sh_fill = Image.new("RGBA", (nw, nh), (0, 0, 0, 110))
            layer.paste(sh_fill, (px, py + 16), sh_mask)
        layer.paste(resized, (px, py), resized)
    else:
        # Framed photographic card for lifestyle/non-transparent product imagery
        frame_pad = 18
        fx0, fy0 = max(24, px - frame_pad), max(24, py - frame_pad)
        fx1, fy1 = min(REEL_W - 24, px + nw + frame_pad), min(REEL_H - 24, py + nh + frame_pad)
        _draw_rounded_card(
            layer,
            (fx0, fy0, fx1, fy1),
            radius=28,
            fill_rgba=(255, 255, 255, 238) if is_light else (14, 24, 44, 235),
            border_rgba=(*acc_rgb, 130),
            border_width=2,
            shadow=True,
        )
        mask = Image.new("L", (nw, nh), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, nw, nh], radius=20, fill=255)
        layer.paste(resized, (px, py), mask)

    return layer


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
    """Draw locked HUD frame, template decorative borders, progress indicator & IG-safe disclosure."""
    is_light = bool(template.get("is_light"))
    geom = template["geometry"]
    acc_rgb = _hex_to_rgb(accent_hex, (59, 130, 246))
    text_primary = template["text_primary"]
    text_muted = template["text_muted"]

    # Top accent bar + template-specific non-intrusive borders
    draw.rectangle([0, 0, REEL_W, 8], fill=accent_hex)
    if geom == "luxury_double_gold":
        draw.rectangle([30, 30, REEL_W - 30, REEL_H - 30], outline=(*acc_rgb, 160), width=2)
        draw.rectangle([42, 42, REEL_W - 42, REEL_H - 42], outline=(*acc_rgb, 75), width=1)
    elif geom == "cyber_hud_brackets":
        bk = 36
        t_col = (*acc_rgb, 210)
        for (bx, by, dx, dy) in (
            (54, IG_SAFE_TOP - 20, bk, bk),
            (REEL_W - 54, IG_SAFE_TOP - 20, -bk, bk),
            (54, REEL_H - IG_SAFE_BOTTOM_CHROME + 20, bk, -bk),
            (REEL_W - 54, REEL_H - IG_SAFE_BOTTOM_CHROME + 20, -bk, -bk),
        ):
            draw.line([(bx, by), (bx + dx, by)], fill=t_col, width=4)
            draw.line([(bx, by), (bx, by + dy)], fill=t_col, width=4)

    # Progress bar cleanly positioned inside IG safe top margin
    bar_y = IG_SAFE_TOP
    gap = 12
    seg_w = (REEL_W - IG_SAFE_LEFT - IG_SAFE_RIGHT - gap * (stage_count - 1)) // stage_count
    inactive_bar = (203, 213, 225, 160) if is_light else (30, 41, 59, 190)
    for i in range(stage_count):
        sx0 = IG_SAFE_LEFT + i * (seg_w + gap)
        draw.rounded_rectangle(
            [sx0, bar_y, sx0 + seg_w, bar_y + 5],
            radius=3,
            fill=accent_hex if i <= stage_index else inactive_bar,
        )

    # Compact brand + scene tag row beneath progress bar
    tag_y = bar_y + 22
    tag_lat, tag_ta = _load_font_pair(font_path, 22, bold=True)
    _draw_mixed_text(
        draw,
        (IG_SAFE_LEFT, tag_y),
        header_label[:26],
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

    # IG-safe affiliate disclosure banner sitting cleanly above Instagram's bottom Reels UI chrome
    content_w = REEL_W - IG_SAFE_LEFT - IG_SAFE_RIGHT
    disc_lat, disc_ta = _load_font_pair(font_path, 20, bold=False)
    disc_lines = wrap_mixed_text(draw, disclosure, disc_lat, disc_ta, content_w - 36, max_lines=3)
    disc_top = REEL_H - IG_SAFE_BOTTOM_CHROME - (len(disc_lines) * 29 + 24 if disc_lines else 0)
    if disc_lines:
        _draw_rounded_card(
            hud,
            (IG_SAFE_LEFT, disc_top, REEL_W - IG_SAFE_RIGHT, REEL_H - IG_SAFE_BOTTOM_CHROME),
            radius=14,
            fill_rgba=(241, 245, 249, 228) if is_light else (7, 13, 27, 228),
            border_rgba=(*acc_rgb, 80),
            border_width=1,
            shadow=False,
        )
        cy = disc_top + 12
        disc_color = "#334155" if is_light else "#CBD5E1"
        for ln in disc_lines:
            _draw_mixed_text(draw, (IG_SAFE_LEFT + 18, cy), ln, fill=disc_color, latin_font=disc_lat, tamil_font=disc_ta)
            cy += 29
    return disc_top - 24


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
    """Generate 4 layered RGBA commercial storyboard scenes (bg + subject + HUD overlay)."""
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
    if template_id == "deal_of_the_day" and not is_verified_deal:
        header_label = "FEATURED PRODUCT"

    img_path = Path(product_image_path) if (has_media_rights and product_image_path and Path(product_image_path).exists()) else None
    closeup_path = (
        Path(product_closeup_path)
        if (has_media_rights and product_closeup_path and Path(product_closeup_path).exists())
        else img_path
    )
    shadow_path = Path(product_shadow_path) if (product_shadow_path and Path(product_shadow_path).exists()) else None
    used_text_only = img_path is None

    clean_title = _shorten_title_for_mobile(product_title, max_chars=66)
    spec_items = [s.strip() for s in (specs or []) if s and s.strip()][:5]
    overrides = scene_overrides or {}
    content_w = REEL_W - IG_SAFE_LEFT - IG_SAFE_RIGHT
    card_fill = (255, 255, 255, 232) if is_light else (12, 22, 42, 226)
    acc_rgb = _hex_to_rgb(accent_hex, (59, 130, 246))
    sec_rgb = _hex_to_rgb(secondary_hex, (16, 185, 129))

    scenes_out: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # SCENE 1 (0–3s): Visual Hook — Prominent Product + Short Verified Headline
    # ------------------------------------------------------------------
    s1_ov = overrides.get("reveal", {})
    s1_hook_title = _shorten_title_for_mobile(s1_ov.get("headline") or clean_title, 66)
    s1_sub = s1_ov.get("subline") or ((merchant or "VERIFIED PICK").upper())

    bg1 = _draw_template_background_plate(
        template=tpl, accent_hex=accent_hex, secondary_hex=secondary_hex, bg_hex=bg_hex, scene_idx=0
    )
    hero_zone = tuple(tpl.get("hero_zone") or (90, 290, 990, 1060))
    if tpl["geometry"] == "swiss_editorial_rule":
        hero_zone = (90, 440, 990, 1140)
    subj1 = _prepare_subject_layer(
        image_path=img_path,
        shadow_path=shadow_path,
        target_box=hero_zone,  # type: ignore[arg-type]
        template=tpl,
        accent_hex=accent_hex,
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
        # Headline above the product for editorial launch composition
        t_lat, t_ta, t_lines, _ = _fit_font_lines(
            d1, s1_hook_title, font_path=font_path, max_width=content_w, max_lines=2, start_size=56
        )
        ty = IG_SAFE_TOP + 76
        for ln in t_lines:
            _draw_mixed_text(d1, (IG_SAFE_LEFT, ty), ln, fill=text_primary, latin_font=t_lat, tamil_font=t_ta)
            ty += 68
        d1.rectangle([IG_SAFE_LEFT, ty + 6, IG_SAFE_LEFT + 130, ty + 11], fill=accent_hex)
        m_lat, m_ta = _load_font_pair(font_path, 26, bold=True)
        _draw_centered_mixed_text(d1, REEL_W // 2, min(bottom1 - 56, hero_zone[3] + 54), s1_sub, fill=accent_hex, latin_font=m_lat, tamil_font=m_ta)
    else:
        y1 = hero_zone[3] + 52
        m_lat, m_ta = _load_font_pair(font_path, 26, bold=True)
        _draw_centered_mixed_text(d1, REEL_W // 2, y1, s1_sub, fill=accent_hex, latin_font=m_lat, tamil_font=m_ta)
        y1 += 50
        t_lat, t_ta, t_lines, t_sz = _fit_font_lines(
            d1, s1_hook_title, font_path=font_path, max_width=content_w - 16, max_lines=3, start_size=56
        )
        line_h = int(t_sz * 1.24)
        for ln in t_lines:
            if y1 + line_h > bottom1:
                break
            _draw_centered_mixed_text(d1, REEL_W // 2, y1, ln, fill=text_primary, latin_font=t_lat, tamil_font=t_ta)
            y1 += line_h

    # ------------------------------------------------------------------
    # SCENE 2 (3–8s): Product Feature + Authorized Macro Close-Up Motion
    # ------------------------------------------------------------------
    s2_ov = overrides.get("feature", {})
    main_feature = s2_ov.get("headline") or (spec_items[0] if spec_items else price_text)
    s2_eyebrow = s2_ov.get("subline") or (
        "முக்கிய சிறப்பம்சம்" if (language == "ta" and spec_items) else "KEY VERIFIED HIGHLIGHT" if spec_items else "LISTING SPOTLIGHT"
    )

    bg2 = _draw_template_background_plate(
        template=tpl, accent_hex=accent_hex, secondary_hex=secondary_hex, bg_hex=bg_hex, scene_idx=1
    )
    if tpl["geometry"] == "editorial_split_column":
        s2_box = (IG_SAFE_LEFT, 260, 620, 1020)
    elif tpl["geometry"] == "dual_macro_loupe":
        s2_box = (110, 260, 970, 960)
    else:
        s2_box = (130, 250, 950, 930)
    subj2 = _prepare_subject_layer(
        image_path=closeup_path,
        shadow_path=shadow_path if closeup_path == img_path else None,
        target_box=s2_box,
        template=tpl,
        accent_hex=accent_hex,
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

    feat_card_top = 980 if tpl["geometry"] != "editorial_split_column" else 1070
    feat_card_bot = min(bottom2 - 18, feat_card_top + 430)
    _draw_rounded_card(
        hud2,
        (IG_SAFE_LEFT, feat_card_top, REEL_W - IG_SAFE_RIGHT, feat_card_bot),
        radius=30,
        fill_rgba=card_fill,
        border_rgba=(*sec_rgb, 130),
        border_width=2,
        shadow=True,
    )
    _draw_check_icon(d2, IG_SAFE_LEFT + 64, feat_card_top + 78, 24, secondary_hex)
    eb_lat, eb_ta = _load_font_pair(font_path, 24, bold=True)
    _draw_mixed_text(d2, (IG_SAFE_LEFT + 110, feat_card_top + 62), s2_eyebrow, fill=accent_hex, latin_font=eb_lat, tamil_font=eb_ta)

    f_lat, f_ta, f_lines, f_sz = _fit_font_lines(
        d2, main_feature, font_path=font_path, max_width=content_w - 84, max_lines=4, start_size=48
    )
    fy = feat_card_top + 138
    for ln in f_lines:
        if fy + int(f_sz * 1.25) > feat_card_bot - 22:
            break
        _draw_mixed_text(d2, (IG_SAFE_LEFT + 44, fy), ln, fill=text_primary, latin_font=f_lat, tamil_font=f_ta)
        fy += int(f_sz * 1.28)

    # ------------------------------------------------------------------
    # SCENE 3 (8–14s): Product Always Visible + Up to 3 Verified Specs w/ Icons
    # ------------------------------------------------------------------
    s3_ov = overrides.get("specs", {})
    s3_heading = s3_ov.get("headline") or ("சரிபார்க்கப்பட்ட விவரங்கள்" if language == "ta" else "Verified Specifications")
    visible_specs = spec_items[1:4] if len(spec_items) > 1 else spec_items[:3]
    if s3_ov.get("subline"):
        visible_specs = [x.strip() for x in str(s3_ov["subline"]).split("|") if x.strip()][:3] or visible_specs

    bg3 = _draw_template_background_plate(
        template=tpl, accent_hex=accent_hex, secondary_hex=secondary_hex, bg_hex=bg_hex, scene_idx=2
    )
    # Keep product image visibly anchored on upper canvas so specs never float in empty space
    subj3 = _prepare_subject_layer(
        image_path=img_path,
        shadow_path=shadow_path,
        target_box=(200, 235, 880, 740),
        template=tpl,
        accent_hex=accent_hex,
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

    spec_start_y = 785
    hl_lat, hl_ta = _load_font_pair(font_path, 42, bold=True)
    _draw_mixed_text(d3, (IG_SAFE_LEFT, spec_start_y), s3_heading, fill=text_primary, latin_font=hl_lat, tamil_font=hl_ta)
    d3.rounded_rectangle([IG_SAFE_LEFT, spec_start_y + 58, IG_SAFE_LEFT + 140, spec_start_y + 65], radius=3, fill=secondary_hex)

    cy = spec_start_y + 92
    if visible_specs:
        gap = 22
        avail = bottom3 - cy - 20
        card_h = min(176, max(122, (avail - gap * (len(visible_specs) - 1)) // len(visible_specs)))
        sp_lat, sp_ta = _load_font_pair(font_path, 32, bold=True)
        for idx, spec_item in enumerate(visible_specs[:3], start=1):
            _draw_rounded_card(
                hud3,
                (IG_SAFE_LEFT, cy, REEL_W - IG_SAFE_RIGHT, cy + card_h),
                radius=22,
                fill_rgba=card_fill,
                border_rgba=(*sec_rgb, 110),
                border_width=2,
                shadow=True,
            )
            _draw_check_icon(d3, IG_SAFE_LEFT + 44, cy + card_h // 2, 18, secondary_hex)
            lines = wrap_mixed_text(d3, spec_item, sp_lat, sp_ta, content_w - 116, max_lines=2)
            ty = cy + max(20, (card_h - len(lines) * 42) // 2 - 2)
            for ln in lines:
                _draw_mixed_text(d3, (IG_SAFE_LEFT + 88, ty), ln, fill=text_primary, latin_font=sp_lat, tamil_font=sp_ta)
                ty += 42
            cy += card_h + gap
    else:
        _draw_rounded_card(
            hud3,
            (IG_SAFE_LEFT, cy, REEL_W - IG_SAFE_RIGHT, min(bottom3 - 24, cy + 280)),
            radius=28,
            fill_rgba=card_fill,
            border_rgba=(*acc_rgb, 115),
            border_width=2,
            shadow=True,
        )
        _draw_spark_icon(d3, REEL_W // 2, cy + 84, 24, accent_hex)
        m3_lat, m3_ta = _load_font_pair(font_path, 38, bold=True)
        _draw_centered_mixed_text(d3, REEL_W // 2, cy + 132, merchant, fill=text_primary, latin_font=m3_lat, tamil_font=m3_ta)
        sub3 = "விலை மற்றும் இருப்பு அதிகாரப்பூர்வ தளத்தில் சரிபார்க்கவும்." if language == "ta" else "Verified listing details on storefront."
        s3_lat, s3_ta = _load_font_pair(font_path, 26, bold=False)
        _draw_centered_mixed_text(d3, REEL_W // 2, cy + 195, sub3, fill=text_muted, latin_font=s3_lat, tamil_font=s3_ta)

    # ------------------------------------------------------------------
    # SCENE 4 (14–20s): Call to Action — Hero Product + Price + Storefront CTA
    # ------------------------------------------------------------------
    s4_ov = overrides.get("cta", {})
    cta_label = s4_ov.get("headline") or (
        "இணைப்பு வழியே விவரங்களைப் பார்க்க" if language == "ta" else "Check Details via Storefront Link"
    )
    cta_sub = s4_ov.get("subline") or clean_title

    bg4 = _draw_template_background_plate(
        template=tpl, accent_hex=accent_hex, secondary_hex=secondary_hex, bg_hex=bg_hex, scene_idx=3
    )
    subj4 = _prepare_subject_layer(
        image_path=img_path,
        shadow_path=shadow_path,
        target_box=(160, 235, 920, 790),
        template=tpl,
        accent_hex=accent_hex,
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

    recap_top = 835
    recap_bot = min(bottom4 - 18, recap_top + 640)
    _draw_rounded_card(
        hud4,
        (IG_SAFE_LEFT, recap_top, REEL_W - IG_SAFE_RIGHT, recap_bot),
        radius=32,
        fill_rgba=card_fill,
        border_rgba=(*acc_rgb, 140),
        border_width=2,
        shadow=True,
    )
    rt_lat, rt_ta, rt_lines, rt_sz = _fit_font_lines(
        d4, cta_sub, font_path=font_path, max_width=content_w - 84, max_lines=2, start_size=44
    )
    ry = recap_top + 40
    for ln in rt_lines:
        _draw_centered_mixed_text(d4, REEL_W // 2, ry, ln, fill=text_primary, latin_font=rt_lat, tamil_font=rt_ta)
        ry += int(rt_sz * 1.25)

    ry += 24
    ry = _draw_price_block(
        hud4,
        d4,
        x=IG_SAFE_LEFT + 36,
        y=ry,
        max_width=content_w - 72,
        price_text=price_text,
        original_price_text=original_price_text,
        is_verified_deal=is_verified_deal,
        secondary_hex=secondary_hex,
        font_path=font_path,
        large=True,
    )

    cta_lat, cta_ta = _load_font_pair(font_path, 30, bold=True)
    cta_w = min(content_w - 84, int(_measure_mixed_width(d4, cta_label, cta_lat, cta_ta) + 84))
    cta_x0 = (REEL_W - cta_w) // 2
    cta_y0 = min(recap_bot - 114, ry + 34)
    _draw_rounded_card(
        hud4,
        (cta_x0, cta_y0, cta_x0 + cta_w, cta_y0 + 82),
        radius=18,
        fill_rgba=(*acc_rgb, 242),
        border_rgba=(255, 255, 255, 110),
        border_width=2,
        shadow=False,
    )
    _draw_centered_mixed_text(d4, REEL_W // 2, cta_y0 + 22, cta_label, fill="#FFFFFF", latin_font=cta_lat, tamil_font=cta_ta)

    # Save layer stacks + crisp preview composites
    scene_specs = [
        ("reveal", "0-3s", bg1, subj1, hud1),
        ("hero_feature", "3-8s", bg2, subj2, hud2),
        ("specs", "8-14s", bg3, subj3, hud3),
        ("cta", "14-20s", bg4, subj4, hud4),
    ]
    for idx, (name, window, bg_im, subj_im, hud_im) in enumerate(scene_specs, start=1):
        bg_p = out_dir / f"layer_{idx:02d}_bg.png"
        subj_p = out_dir / f"layer_{idx:02d}_subj.png"
        hud_p = out_dir / f"layer_{idx:02d}_hud.png"
        prev_p = out_dir / f"showcase_{idx:02d}_{name}.png"

        bg_im.save(bg_p, format="PNG")
        subj_im.save(subj_p, format="PNG")
        hud_im.save(hud_p, format="PNG")

        # Flattened preview crop for UI / compatibility inspection
        bg_crop = bg_im.resize((REEL_W, REEL_H), Image.Resampling.BILINEAR)
        comp = Image.alpha_composite(bg_crop, subj_im)
        comp = Image.alpha_composite(comp, hud_im).convert("RGB")
        comp.save(prev_p, format="PNG", optimize=True)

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
        "structure": "0-3s reveal | 3-8s hero_feature | 8-14s specs | 14-20s cta",
    }
