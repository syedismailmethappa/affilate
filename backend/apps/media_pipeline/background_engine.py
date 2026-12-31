"""Dynamic Cinematic Background Engine for AffiliatePilot AI (12 premium presets).

Pure-Python + Pillow module (zero paid APIs, zero external network calls, zero DB migrations).
Supports:
- 12 curated light & dark studio presets
- Auto selection by product category with anti-repeat rotation
- Manual, Random per video, and Different background per scene modes
- Custom primary & secondary color overrides with automatic WCAG luminance text contrast
- Configurable animated gradient intensity (0.0..1.0), spotlight position, and blur (0..100)
- Independent 1240x2204 (Reel) & square/portrait (Image) RGBA background generation
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import re
from typing import Any, Iterable, Sequence

try:
    from PIL import Image, ImageDraw, ImageFilter
except ImportError:  # pragma: no cover - allows pure-Python config/FFmpeg usage without Pillow
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    ImageFilter = None  # type: ignore[assignment]

BACKGROUND_MODES: tuple[str, ...] = ("auto", "manual", "random", "per_scene")
SPOTLIGHT_POSITIONS: tuple[str, ...] = ("top", "center", "left", "right", "bottom")

_HEX_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")

BACKGROUND_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "luxury_black_gold",
        "index": 1,
        "label": "Luxury Black & Gold",
        "bg_top": "#070709",
        "bg_bottom": "#1C160B",
        "primary": "#D4AF37",
        "secondary": "#F5D061",
        "is_light": False,
        "spotlight_default": "top",
        "blur_default": 32,
        "recommended_categories": ["fashion", "beauty", "accessories", "jewelry"],
        "description": "Deep obsidian matte swept by warm champagne-gold volumetric rays.",
    },
    {
        "id": "clean_white_studio",
        "index": 2,
        "label": "Clean White Studio",
        "bg_top": "#FFFFFF",
        "bg_bottom": "#E2E8F0",
        "primary": "#0F172A",
        "secondary": "#2563EB",
        "is_light": True,
        "spotlight_default": "top",
        "blur_default": 42,
        "recommended_categories": ["home_kitchen", "books", "beauty", "health", "accessories"],
        "description": "Bright daylight cyclorama backdrop with crisp Swiss gallery shadows.",
    },
    {
        "id": "electric_blue",
        "index": 3,
        "label": "Electric Blue",
        "bg_top": "#04122B",
        "bg_bottom": "#0B2E6B",
        "primary": "#3B82F6",
        "secondary": "#22D3EE",
        "is_light": False,
        "spotlight_default": "center",
        "blur_default": 36,
        "recommended_categories": ["smartphones", "electronics", "computers", "gadgets"],
        "description": "High-energy cobalt and cyan commercial lighting tailored for tech hardware.",
    },
    {
        "id": "cyber_purple",
        "index": 4,
        "label": "Cyber Purple",
        "bg_top": "#0B041A",
        "bg_bottom": "#2B1055",
        "primary": "#8B5CF6",
        "secondary": "#EC4899",
        "is_light": False,
        "spotlight_default": "right",
        "blur_default": 34,
        "recommended_categories": ["electronics", "computers", "gaming", "smartphones"],
        "description": "Futuristic ultraviolet gradient with crisp magenta rim accents.",
    },
    {
        "id": "sunset_orange",
        "index": 5,
        "label": "Sunset Orange",
        "bg_top": "#240B14",
        "bg_bottom": "#5C1E0B",
        "primary": "#F97316",
        "secondary": "#FBBF24",
        "is_light": False,
        "spotlight_default": "left",
        "blur_default": 40,
        "recommended_categories": ["fashion", "sports", "fitness", "accessories", "other"],
        "description": "Warm amber-to-ember twilight wash built for launch energy and promos.",
    },
    {
        "id": "emerald_green",
        "index": 6,
        "label": "Emerald Green",
        "bg_top": "#031A14",
        "bg_bottom": "#0B3B2E",
        "primary": "#10B981",
        "secondary": "#34D399",
        "is_light": False,
        "spotlight_default": "top",
        "blur_default": 36,
        "recommended_categories": ["home_kitchen", "health", "books", "electronics"],
        "description": "Deep botanical emerald glow paired with crisp mint specular highlights.",
    },
    {
        "id": "pastel_pink",
        "index": 7,
        "label": "Pastel Pink",
        "bg_top": "#FFF1F5",
        "bg_bottom": "#FBCFE8",
        "primary": "#DB2777",
        "secondary": "#9333EA",
        "is_light": True,
        "spotlight_default": "center",
        "blur_default": 46,
        "recommended_categories": ["beauty", "fashion", "skincare", "accessories"],
        "description": "Airy blush studio gradient with soft diffused editorial lighting.",
    },
    {
        "id": "metallic_silver",
        "index": 8,
        "label": "Metallic Silver",
        "bg_top": "#F1F5F9",
        "bg_bottom": "#CBD5E1",
        "primary": "#334155",
        "secondary": "#0284C7",
        "is_light": True,
        "spotlight_default": "left",
        "blur_default": 28,
        "recommended_categories": ["computers", "smartphones", "electronics", "appliances"],
        "description": "Brushed titanium aluminum studio tones with clean specular reflections.",
    },
    {
        "id": "crimson_red",
        "index": 9,
        "label": "Crimson Red",
        "bg_top": "#1A050A",
        "bg_bottom": "#4A0A1A",
        "primary": "#EF4444",
        "secondary": "#F59E0B",
        "is_light": False,
        "spotlight_default": "center",
        "blur_default": 32,
        "recommended_categories": ["gaming", "sports", "fashion", "electronics"],
        "description": "Dramatic cinema crimson spotlighting ideal for flagship deals and launches.",
    },
    {
        "id": "ocean_gradient",
        "index": 10,
        "label": "Ocean Gradient",
        "bg_top": "#031525",
        "bg_bottom": "#08445E",
        "primary": "#06B6D4",
        "secondary": "#3B82F6",
        "is_light": False,
        "spotlight_default": "bottom",
        "blur_default": 44,
        "recommended_categories": ["travel", "sports", "home_kitchen", "electronics", "other"],
        "description": "Deep marine teal to sapphire depth with upward caustic light bounce.",
    },
    {
        "id": "midnight_neon",
        "index": 11,
        "label": "Midnight Neon",
        "bg_top": "#030612",
        "bg_bottom": "#0C1830",
        "primary": "#22D3EE",
        "secondary": "#A855F7",
        "is_light": False,
        "spotlight_default": "top",
        "blur_default": 30,
        "recommended_categories": ["smartphones", "gaming", "electronics", "computers"],
        "description": "Nocturnal obsidian stage lit by electric cyan and violet neon arcs.",
    },
    {
        "id": "warm_beige_studio",
        "index": 12,
        "label": "Warm Beige Studio",
        "bg_top": "#FAF6F0",
        "bg_bottom": "#E7DDD0",
        "primary": "#92400E",
        "secondary": "#B45309",
        "is_light": True,
        "spotlight_default": "top",
        "blur_default": 42,
        "recommended_categories": ["home_kitchen", "fashion", "beauty", "books", "furniture"],
        "description": "Architectural warm sand & linen cyclorama with soft natural shadows.",
    },
)

BACKGROUND_PRESET_BY_ID: dict[str, dict[str, Any]] = {
    p["id"]: p for p in BACKGROUND_PRESETS
}


def sanitize_hex(val: str | None, fallback: str) -> str:
    if not val:
        return fallback.upper()
    s = str(val).strip()
    if not _HEX_RE.match(s):
        return fallback.upper()
    return f"#{s.lstrip('#').upper()}"


def hex_to_rgb(hex_color: str, fallback: tuple[int, int, int] = (15, 23, 42)) -> tuple[int, int, int]:
    cleaned = str(hex_color or "").strip().lstrip("#")
    if len(cleaned) != 6:
        return fallback
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return fallback


def _blend_hex(hex_a: str, hex_b: str, t: float) -> str:
    a = hex_to_rgb(hex_a)
    b = hex_to_rgb(hex_b)
    c = max(0.0, min(1.0, float(t)))
    return f"#{int(round(a[0] + (b[0] - a[0]) * c)):02X}{int(round(a[1] + (b[1] - a[1]) * c)):02X}{int(round(a[2] + (b[2] - a[2]) * c)):02X}"


def _scale_hex(hex_color: str, factor: float) -> str:
    r, g, b = hex_to_rgb(hex_color)
    return (
        f"#{max(0, min(255, int(round(r * factor)))):02X}"
        f"{max(0, min(255, int(round(g * factor)))):02X}"
        f"{max(0, min(255, int(round(b * factor)))):02X}"
    )


def relative_luminance(hex_color: str) -> float:
    """Compute WCAG 2.1 relative luminance (0.0 = black, 1.0 = white)."""
    r, g, b = hex_to_rgb(hex_color, (15, 23, 42))

    def _chan(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _chan(r) + 0.7152 * _chan(g) + 0.0722 * _chan(b)


def compute_contrast_palette(
    bg_top: str,
    bg_bottom: str,
    primary: str,
    secondary: str,
) -> dict[str, Any]:
    """Automatically choose crisp readable typography & card surfaces for any background."""
    avg_bg = _blend_hex(bg_top, bg_bottom, 0.5)
    lum = relative_luminance(avg_bg)
    is_light = lum >= 0.44

    # Ensure accent stays readable against the backdrop
    accent_lum = relative_luminance(primary)
    if is_light and accent_lum > 0.62:
        effective_accent = _scale_hex(primary, 0.60)
    elif (not is_light) and accent_lum < 0.08:
        effective_accent = _blend_hex(primary, "#FFFFFF", 0.45)
    else:
        effective_accent = sanitize_hex(primary, "#3B82F6")

    return {
        "is_light": is_light,
        "luminance": round(lum, 3),
        "text_primary": "#0F172A" if is_light else "#F8FAFC",
        "text_muted": "#475569" if is_light else "#CBD5E1",
        "disclosure_text": "#1E293B" if is_light else "#E2E8F0",
        "card_fill_rgba": (255, 255, 255, 236) if is_light else (8, 15, 32, 232),
        "disclosure_fill_rgba": (241, 245, 249, 238) if is_light else (5, 10, 22, 234),
        "effective_accent": effective_accent,
        "secondary": sanitize_hex(secondary, "#10B981"),
        "cta_text": "#0F172A" if relative_luminance(effective_accent) > 0.55 else "#FFFFFF",
    }


def list_background_presets() -> list[dict[str, Any]]:
    return [dict(p) for p in BACKGROUND_PRESETS]


def resolve_background_preset(preset_id: str | None) -> dict[str, Any]:
    cleaned = str(preset_id or "").strip().lower()
    if cleaned in BACKGROUND_PRESET_BY_ID:
        return dict(BACKGROUND_PRESET_BY_ID[cleaned])
    return dict(BACKGROUND_PRESET_BY_ID["electric_blue"])


def select_background_preset(
    *,
    category: str | None = None,
    recent_background_ids: Sequence[str] = (),
    seed: str | int | None = None,
    randomize: bool = False,
) -> dict[str, Any]:
    """Pick a coordinated, non-repeating background preset matched to product category."""
    cat = str(category or "other").strip().lower()
    avoid = {str(x).strip().lower() for x in recent_background_ids if x}
    rng = random.Random(seed) if seed is not None else random.SystemRandom()

    cat_matches = [
        p for p in BACKGROUND_PRESETS
        if any(c in cat or cat in c for c in (p.get("recommended_categories") or []))
    ]
    pool = [p for p in (cat_matches or list(BACKGROUND_PRESETS)) if p["id"] not in avoid]
    if not pool:
        pool = [p for p in BACKGROUND_PRESETS if p["id"] not in avoid]
    if not pool:
        pool = list(cat_matches or BACKGROUND_PRESETS)

    if randomize:
        return dict(rng.choice(pool))
    return dict(pool[0])


def normalize_background_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and clamp user-submitted background controls without failing on partial payloads."""
    cfg = dict(raw or {})
    mode = str(cfg.get("mode") or "auto").strip().lower()
    if mode not in BACKGROUND_MODES:
        mode = "auto"

    preset_id = str(cfg.get("preset_id") or "").strip().lower() or None
    if preset_id and preset_id not in BACKGROUND_PRESET_BY_ID:
        preset_id = None

    raw_scene_ids = cfg.get("scene_preset_ids")
    scene_preset_ids: list[str] = []
    if isinstance(raw_scene_ids, (list, tuple)):
        for item in raw_scene_ids[:4]:
            sid = str(item or "").strip().lower()
            if sid in BACKGROUND_PRESET_BY_ID:
                scene_preset_ids.append(sid)

    primary_color = str(cfg.get("primary_color") or "").strip() or None
    if primary_color and not _HEX_RE.match(primary_color):
        primary_color = None
    elif primary_color:
        primary_color = sanitize_hex(primary_color, "#3B82F6")

    secondary_color = str(cfg.get("secondary_color") or "").strip() or None
    if secondary_color and not _HEX_RE.match(secondary_color):
        secondary_color = None
    elif secondary_color:
        secondary_color = sanitize_hex(secondary_color, "#10B981")

    try:
        intensity = float(cfg.get("gradient_intensity", 0.75))
    except (TypeError, ValueError):
        intensity = 0.75
    intensity = round(max(0.0, min(1.0, intensity)), 2)

    spotlight = str(cfg.get("spotlight_position") or "top").strip().lower()
    if spotlight not in SPOTLIGHT_POSITIONS:
        spotlight = "top"

    try:
        blur = int(round(float(cfg.get("bg_blur", 35))))
    except (TypeError, ValueError):
        blur = 35
    blur = max(0, min(100, blur))

    return {
        "mode": mode,
        "preset_id": preset_id,
        "scene_preset_ids": scene_preset_ids,
        "primary_color": primary_color,
        "secondary_color": secondary_color,
        "gradient_intensity": intensity,
        "spotlight_position": spotlight,
        "bg_blur": blur,
    }


def background_config_hash(raw: dict[str, Any] | None) -> str:
    norm = normalize_background_config(raw)
    blob = json.dumps(norm, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:10]


def _template_coordinated_bg(template_spec: dict[str, Any]) -> dict[str, Any]:
    """Build a coordinated base background preset from an active Unified Graphic Template."""
    fallback_id = str(template_spec.get("default_background_preset_id") or "electric_blue")
    fallback_bg = resolve_background_preset(fallback_id)
    bg_top = sanitize_hex(template_spec.get("bg_top"), fallback_bg["bg_top"])
    bg_bottom = sanitize_hex(template_spec.get("bg_bottom"), fallback_bg["bg_bottom"])
    primary = sanitize_hex(template_spec.get("accent"), fallback_bg["primary"])
    secondary = sanitize_hex(template_spec.get("secondary"), fallback_bg["secondary"])
    avg_lum = relative_luminance(_blend_hex(bg_top, bg_bottom, 0.5))
    return {
        "id": str(template_spec.get("id") or fallback_bg["id"]),
        "index": fallback_bg.get("index", 1),
        "label": f"{template_spec.get('label') or fallback_bg['label']} Backdrop",
        "bg_top": bg_top,
        "bg_bottom": bg_bottom,
        "primary": primary,
        "secondary": secondary,
        "is_light": bool(template_spec.get("is_light", avg_lum >= 0.44)),
        "spotlight_default": fallback_bg.get("spotlight_default", "top"),
        "blur_default": fallback_bg.get("blur_default", 34),
        "recommended_categories": list(template_spec.get("recommended_categories") or []),
    }


def resolve_scene_backgrounds(
    *,
    background_config: dict[str, Any] | None = None,
    category: str | None = None,
    recent_background_ids: Sequence[str] = (),
    seed: str | int | None = None,
    scene_count: int = 4,
    template_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve coordinated per-scene background specs & auto-contrast palettes."""
    cfg = normalize_background_config(background_config)
    mode = cfg["mode"]
    n = max(1, int(scene_count))
    rng = random.Random(seed) if seed is not None else random.SystemRandom()

    if mode == "manual" and cfg["preset_id"]:
        base = resolve_background_preset(cfg["preset_id"])
    elif mode == "random":
        base = select_background_preset(
            category=category,
            recent_background_ids=recent_background_ids,
            seed=seed,
            randomize=True,
        )
    elif mode == "per_scene" and cfg["scene_preset_ids"]:
        base = resolve_background_preset(cfg["scene_preset_ids"][0])
    elif template_spec is not None:
        base = _template_coordinated_bg(template_spec)
    else:
        base = select_background_preset(
            category=category,
            recent_background_ids=recent_background_ids,
            seed=seed,
            randomize=False,
        )

    # Pick 4 coordinated per-scene presets when mode == "per_scene"
    scene_presets: list[dict[str, Any]] = []
    if mode == "per_scene":
        provided = cfg["scene_preset_ids"]
        used: list[str] = list(recent_background_ids)
        for i in range(n):
            if i < len(provided):
                sp = resolve_background_preset(provided[i])
            else:
                sp = select_background_preset(
                    category=category,
                    recent_background_ids=used + [p["id"] for p in scene_presets],
                    seed=f"{seed}-{i}" if seed is not None else None,
                    randomize=True,
                )
            scene_presets.append(sp)
    else:
        scene_presets = [dict(base) for _ in range(n)]

    # Harmonize subtle gradient/spotlight shifts across the 4 scenes
    spot_cycle = {
        "top": ("top", "right", "center", "top"),
        "center": ("center", "left", "right", "center"),
        "left": ("left", "top", "right", "center"),
        "right": ("right", "bottom", "left", "center"),
        "bottom": ("bottom", "center", "top", "bottom"),
    }
    spots = spot_cycle.get(cfg["spotlight_position"], ("top", "right", "center", "top"))

    intensity = cfg["gradient_intensity"]
    scene_specs: list[dict[str, Any]] = []
    for idx, sp in enumerate(scene_presets):
        primary = cfg["primary_color"] or sp["primary"]
        secondary = cfg["secondary_color"] or sp["secondary"]
        if sp["is_light"]:
            # Light scenes stay bright & airy while subtly echoing custom primary/secondary
            stops = [
                (_blend_hex(sp["bg_top"], primary, 0.04 * intensity), _blend_hex(sp["bg_bottom"], secondary, 0.10 * intensity)),
                (_blend_hex(sp["bg_top"], secondary, 0.07 * intensity), _blend_hex(sp["bg_bottom"], primary, 0.12 * intensity)),
                (_blend_hex("#FFFFFF", primary, 0.05 * intensity), _blend_hex(sp["bg_bottom"], secondary, 0.09 * intensity)),
                (_blend_hex(sp["bg_top"], primary, 0.06 * intensity), _blend_hex(sp["bg_bottom"], primary, 0.14 * intensity)),
            ]
        else:
            stops = [
                (_scale_hex(sp["bg_top"], 0.88), _blend_hex(sp["bg_bottom"], primary, 0.24 * intensity)),
                (_blend_hex(sp["bg_top"], primary, 0.22 * intensity), _scale_hex(sp["bg_bottom"], 0.90)),
                (_blend_hex(sp["bg_top"], secondary, 0.20 * intensity), _blend_hex(sp["bg_bottom"], "#040812", 0.35)),
                (_blend_hex(sp["bg_top"], primary, 0.16 * intensity), _blend_hex(sp["bg_bottom"], secondary, 0.26 * intensity)),
            ]
        bg_top, bg_bottom = stops[idx % 4]
        contrast = compute_contrast_palette(bg_top, bg_bottom, primary, secondary)
        # Keep spotlight position responsive to user control (shift slightly in non-manual scenes)
        eff_spot = cfg["spotlight_position"] if idx in (0, 3) else spots[idx % 4]
        scene_specs.append(
            {
                "scene_idx": idx,
                "preset_id": sp["id"],
                "preset_label": sp["label"],
                "bg_top": bg_top,
                "bg_bottom": bg_bottom,
                "primary": contrast["effective_accent"],
                "secondary": contrast["secondary"],
                "raw_primary": primary,
                "raw_secondary": secondary,
                "custom_primary_color": cfg["primary_color"],
                "custom_secondary_color": cfg["secondary_color"],
                "is_light": contrast["is_light"],
                "luminance": contrast["luminance"],
                "text_primary": contrast["text_primary"],
                "text_muted": contrast["text_muted"],
                "disclosure_text": contrast["disclosure_text"],
                "card_fill_rgba": contrast["card_fill_rgba"],
                "disclosure_fill_rgba": contrast["disclosure_fill_rgba"],
                "cta_text": contrast["cta_text"],
                "gradient_intensity": intensity,
                "spotlight_position": eff_spot,
                "bg_blur": cfg["bg_blur"],
                "particle_seed": rng.randint(100, 99999),
            }
        )

    lead = scene_specs[0]
    excluded_ids = [str(x).strip().lower() for x in recent_background_ids if x]
    return {
        "mode": mode,
        "preset_id": base["id"],
        "primary_preset_id": base["id"],
        "preset_label": base["label"],
        "primary_color": lead["primary"],
        "secondary_color": lead["secondary"],
        "custom_primary_color": cfg["primary_color"],
        "custom_secondary_color": cfg["secondary_color"],
        "excluded_background_ids": excluded_ids,
        "gradient_intensity": intensity,
        "spotlight_position": cfg["spotlight_position"],
        "bg_blur": cfg["bg_blur"],
        "is_light": lead["is_light"],
        "scene_background_ids": [s["preset_id"] for s in scene_specs],
        "scenes": scene_specs,
    }


def _spotlight_anchor(width: int, height: int, pos: str) -> tuple[int, int]:
    if pos == "center":
        return width // 2, int(height * 0.42)
    if pos == "left":
        return int(width * 0.22), int(height * 0.34)
    if pos == "right":
        return int(width * 0.78), int(height * 0.34)
    if pos == "bottom":
        return width // 2, int(height * 0.80)
    return width // 2, int(height * 0.14)  # top


def render_dynamic_background_plate(
    width: int,
    height: int,
    bg_spec: dict[str, Any],
    *,
    scene_idx: int = 0,
    include_particles: bool = True,
) -> "Image.Image":
    """Render a smooth, high-contrast, cinematic RGBA background plate using Pillow.

    Features multi-stop gradient, directional volumetric spotlight cone/halo, subtle bokeh
    particles, soft cinematic shadows/vignette, and configurable blur — completely independent
    of the product layer so product colors and details are never altered.
    """
    if Image is None or ImageDraw is None or ImageFilter is None:
        raise RuntimeError("Pillow is required to render dynamic background plates.")

    bg_top = bg_spec.get("bg_top", "#04122B")
    bg_bottom = bg_spec.get("bg_bottom", "#0B2E6B")
    primary_hex = bg_spec.get("primary", "#3B82F6")
    secondary_hex = bg_spec.get("secondary", "#22D3EE")
    is_light = bool(bg_spec.get("is_light", False))
    intensity = max(0.0, min(1.0, float(bg_spec.get("gradient_intensity", 0.75))))
    spot_pos = str(bg_spec.get("spotlight_position") or "top")
    bg_blur = max(0, min(100, int(bg_spec.get("bg_blur", 35))))
    seed = int(bg_spec.get("particle_seed", 42 + scene_idx * 17))

    top_rgb = hex_to_rgb(bg_top, (4, 18, 43))
    bot_rgb = hex_to_rgb(bg_bottom, (11, 46, 107))
    pri_rgb = hex_to_rgb(primary_hex, (59, 130, 246))
    sec_rgb = hex_to_rgb(secondary_hex, (34, 211, 238))

    # 1. Smooth diagonal-biased vertical gradient strip resized cleanly
    strip_w, strip_h = 64, 160
    grad_img = Image.new("RGB", (strip_w, strip_h))
    px = grad_img.load()
    for y in range(strip_h):
        ty = y / max(1, strip_h - 1)
        for x in range(strip_w):
            tx = x / max(1, strip_w - 1)
            # Subtle diagonal warmth modulated by scene index & intensity
            diag = (tx * 0.25 if scene_idx % 2 == 0 else (1.0 - tx) * 0.25) * intensity
            t = max(0.0, min(1.0, ty * 0.85 + diag))
            r = int(top_rgb[0] + (bot_rgb[0] - top_rgb[0]) * t)
            g = int(top_rgb[1] + (bot_rgb[1] - top_rgb[1]) * t)
            b = int(top_rgb[2] + (bot_rgb[2] - top_rgb[2]) * t)
            px[x, y] = (r, g, b)
    base = grad_img.resize((width, height), Image.Resampling.BILINEAR).convert("RGBA")

    # 2. Volumetric spotlight glow & opposing ambient wash
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    sx, sy = _spotlight_anchor(width, height, spot_pos)
    rx = int(width * (0.44 + 0.16 * intensity))
    ry = int(height * (0.28 + 0.10 * intensity))
    pri_alpha = int(round((115 if not is_light else 65) * max(0.2, intensity)))
    sec_alpha = int(round((88 if not is_light else 48) * max(0.2, intensity)))

    # Main volumetric spotlight halo
    gd.ellipse([sx - rx, sy - ry, sx + rx, sy + ry], fill=(*pri_rgb, pri_alpha))

    # Spotlight beam cone from top/side edge
    if spot_pos in ("top", "left", "right"):
        beam_top_w = int(width * 0.18)
        beam_bot_w = int(width * 0.72)
        beam_y1 = int(height * 0.74)
        gd.polygon(
            [(sx - beam_top_w, 0), (sx + beam_top_w, 0), (sx + beam_bot_w, beam_y1), (sx - beam_bot_w, beam_y1)],
            fill=(*pri_rgb, int(round(pri_alpha * 0.55))),
        )

    # Secondary complementary ambient lobe positioned opposite the spotlight
    ox = width - sx
    oy = int(height * 0.72) if sy < height * 0.5 else int(height * 0.24)
    gd.ellipse(
        [ox - int(rx * 0.9), oy - int(ry * 0.85), ox + int(rx * 0.9), oy + int(ry * 0.85)],
        fill=(*sec_rgb, sec_alpha),
    )

    # Blur radius scaled cleanly from bg_blur (0..100 -> 18..90px)
    blur_radius = 18 + int(round((bg_blur / 100.0) * 72))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    base = Image.alpha_composite(base, glow)

    # 3. Soft cinematic edge shadow / studio vignette
    vig = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    vd = ImageDraw.Draw(vig)
    shadow_col = (15, 23, 42, 42) if is_light else (2, 6, 16, 115)
    vd.rectangle([0, 0, width, int(height * 0.12)], fill=shadow_col)
    vd.rectangle([0, int(height * 0.84), width, height], fill=shadow_col)
    vig = vig.filter(ImageFilter.GaussianBlur(radius=60))
    base = Image.alpha_composite(base, vig)

    # 4. Subtle drifting bokeh particles (kept soft so they never distract from product)
    if include_particles and intensity > 0.1:
        part_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        pd = ImageDraw.Draw(part_layer)
        prng = random.Random(seed)
        count = 16 + int(round(intensity * 18))
        for _ in range(count):
            px_i = prng.randint(24, width - 24)
            py_i = prng.randint(24, height - 24)
            pr = prng.randint(4, 18)
            use_sec = prng.random() > 0.5
            col = sec_rgb if use_sec else pri_rgb
            alpha = prng.randint(22, 68) if not is_light else prng.randint(16, 44)
            pd.ellipse([px_i - pr, py_i - pr, px_i + pr, py_i + pr], fill=(*col, alpha))
        part_layer = part_layer.filter(ImageFilter.GaussianBlur(radius=max(2, int(round(bg_blur * 0.12)))))
        base = Image.alpha_composite(base, part_layer)

    # 5. Subtle specular sheen ribbon shifted per scene
    sheen = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sw = int(width * 0.18)
    sx_pos = int(width * (0.14 + (scene_idx % 4) * 0.22))
    ImageDraw.Draw(sheen).polygon(
        [(sx_pos, 0), (sx_pos + sw, 0), (sx_pos - int(width * 0.28), height), (sx_pos - int(width * 0.28) - sw, height)],
        fill=(255, 255, 255, int(round((28 if not is_light else 48) * max(0.25, intensity)))),
    )
    sheen = sheen.filter(ImageFilter.GaussianBlur(radius=28))
    base = Image.alpha_composite(base, sheen)

    return base.convert("RGBA")
