"""Premium Product Motion V3 engine for AffiliatePilot AI (12 automatic motion styles).

Pure-Python module (zero paid APIs, zero TTS, zero DB migrations).
Features:
- 12 curated cinematic product animation styles with backward-compatible legacy aliases
- Auto selection by product category with anti-repeat rotation for daily Reels
- Configurable animation speed (0.5..2.0x) and intensity (0.0..1.0)
- Independent FFmpeg motion expressions for background, shadow, product subject, and HUD text/cards
- Strict verified-data-only specification counter extraction (never fabricates unseen specs)
- Safe real multi-angle photo assignment when multiple authorized photographs exist
"""
from __future__ import annotations

import hashlib
import json
import random
import re
from typing import Any, Iterable, Sequence

MOTION_RENDERER_VERSION = "premium_motion_v3"
MOTION_MODES: tuple[str, ...] = ("auto", "manual", "random")

REEL_WIDTH = 1080
REEL_HEIGHT = 1920
REEL_FPS = 30

# Backward-compatible aliases so existing jobs/API callers keep working seamlessly.
LEGACY_STYLE_ALIASES: dict[str, str] = {
    "parallax_drift": "dynamic_parallax",
    "dynamic_slide": "smooth_slide_reveal",
    "minimal_luxury": "minimal_studio_motion",
}

MOTION_STYLES: tuple[dict[str, Any], ...] = (
    {
        "id": "floating_reveal",
        "index": 1,
        "label": "Floating Reveal",
        "description": "Airy vertical levitation rise with breathing shadow separation and silk fade transitions.",
        "transitions": ("fade", "smoothup", "fade", "fade"),
        "default_transition_sec": 0.50,
        "recommended_categories": ["smartphones", "electronics", "audio", "gadgets", "accessories"],
        "composition": "floating_hero",
    },
    {
        "id": "cinematic_zoom",
        "index": 2,
        "label": "Cinematic Zoom",
        "description": "Smooth editorial push-ins and pull-backs synchronized to musical phrasing.",
        "transitions": ("fade", "smoothup", "smoothleft", "fade"),
        "default_transition_sec": 0.48,
        "recommended_categories": ["smartphones", "computers", "electronics", "cameras", "other"],
        "composition": "editorial_hero",
    },
    {
        "id": "luxury_pedestal",
        "index": 3,
        "label": "Luxury Pedestal",
        "description": "Elevated illuminated plinth presentation with regal slow vertical settle.",
        "transitions": ("fade", "smoothup", "fade", "fade"),
        "default_transition_sec": 0.58,
        "recommended_categories": ["jewelry", "watches", "beauty", "fashion", "accessories"],
        "composition": "pedestal_stage",
    },
    {
        "id": "spotlight_reveal",
        "index": 4,
        "label": "Spotlight Reveal",
        "description": "Focused overhead key light sweep emerging from crisp contrast.",
        "transitions": ("fade", "smoothup", "smoothleft", "fade"),
        "default_transition_sec": 0.46,
        "recommended_categories": ["gaming", "audio", "electronics", "fashion", "watches"],
        "composition": "spotlight_stage",
    },
    {
        "id": "macro_detail_zoom",
        "index": 5,
        "label": "Macro Detail Zoom",
        "description": "Intimate detail zoom across verified photography without cropping edges or stretching.",
        "transitions": ("smoothup", "fade", "smoothleft", "fade"),
        "default_transition_sec": 0.44,
        "recommended_categories": ["cameras", "smartphones", "watches", "jewelry", "beauty"],
        "composition": "macro_focus",
    },
    {
        "id": "smooth_slide_reveal",
        "index": 6,
        "label": "Smooth Slide Reveal",
        "description": "Beat-snapped lateral and vertical slide glides built for energetic launches.",
        "transitions": ("slideleft", "slideup", "smoothleft", "fade"),
        "default_transition_sec": 0.38,
        "recommended_categories": ["sports", "fitness", "gadgets", "electronics", "shoes"],
        "composition": "kinetic_slide",
    },
    {
        "id": "dynamic_parallax",
        "index": 7,
        "label": "Dynamic Parallax",
        "description": "Counter-moving background, cast shadow, and hero planes for 3D depth perception.",
        "transitions": ("smoothleft", "smoothup", "smoothright", "fade"),
        "default_transition_sec": 0.52,
        "recommended_categories": ["computers", "gaming", "smartphones", "travel", "electronics"],
        "composition": "parallax_depth",
    },
    {
        "id": "diagonal_product_entry",
        "index": 8,
        "label": "Diagonal Product Entry",
        "description": "Sweeping corner-to-center kinetic path paired with staggered card reveals.",
        "transitions": ("smoothright", "slideup", "smoothleft", "fade"),
        "default_transition_sec": 0.42,
        "recommended_categories": ["sports", "gaming", "fashion", "shoes", "gadgets"],
        "composition": "diagonal_stage",
    },
    {
        "id": "animated_reflection",
        "index": 9,
        "label": "Animated Reflection",
        "description": "Glossy studio floor mirror reflection rendered from the real authorized product photo.",
        "transitions": ("fade", "smoothup", "fade", "fade"),
        "default_transition_sec": 0.54,
        "recommended_categories": ["beauty", "smartphones", "accessories", "watches", "home_kitchen"],
        "composition": "reflection_floor",
    },
    {
        "id": "split_screen_features",
        "index": 10,
        "label": "Split-Screen Features",
        "description": "Balanced split showcase pairing the full product with animated verified feature cards.",
        "transitions": ("smoothleft", "wipeleft", "smoothright", "fade"),
        "default_transition_sec": 0.46,
        "recommended_categories": ["computers", "appliances", "home_kitchen", "electronics", "books"],
        "composition": "split_features",
    },
    {
        "id": "dramatic_shadow_reveal",
        "index": 11,
        "label": "Dramatic Shadow Reveal",
        "description": "Architectural directional cast shadow drifting independently behind the product.",
        "transitions": ("fade", "smoothleft", "fade", "smoothup"),
        "default_transition_sec": 0.50,
        "recommended_categories": ["fashion", "watches", "furniture", "home_kitchen", "fitness"],
        "composition": "shadow_theatre",
    },
    {
        "id": "minimal_studio_motion",
        "index": 12,
        "label": "Minimal Studio Motion",
        "description": "Ultra-calm Swiss gallery breathing motion with silky dissolves and generous margins.",
        "transitions": ("fade", "fade", "fade", "fade"),
        "default_transition_sec": 0.64,
        "recommended_categories": ["books", "health", "home_kitchen", "furniture", "skincare"],
        "composition": "minimal_gallery",
    },
)

MOTION_STYLE_BY_ID: dict[str, dict[str, Any]] = {s["id"]: s for s in MOTION_STYLES}

# Include optional UGC handheld preset alongside the 12 core styles
EXTRA_MOTION_STYLES: dict[str, dict[str, Any]] = {
    "ugc_handheld": {
        "id": "ugc_handheld",
        "index": 13,
        "label": "UGC Handheld Smartphone",
        "description": "Subtle smartphone handheld motion, close-up detail zooms, and smooth beat-synced cuts.",
        "transitions": ("fade", "smoothleft", "smoothright", "fade"),
        "default_transition_sec": 0.42,
        "recommended_categories": ["lifestyle", "beauty", "gadgets", "accessories"],
        "composition": "ugc_handheld",
    }
}

ALL_KNOWN_STYLE_IDS: set[str] = (
    set(MOTION_STYLE_BY_ID.keys())
    | set(EXTRA_MOTION_STYLES.keys())
    | set(LEGACY_STYLE_ALIASES.keys())
)

_METRIC_RE = re.compile(
    r"(?<!\w)(\d{1,5}(?:\.\d{1,2})?\s*(?:mAh|Hz|GHz|MHz|MP|W|Wh|GB|TB|MB|mm|cm|in|\"|inch|hrs?|hours?|min|mins|dB|g|kg|L|ml|°C|K|FPS|fps|nm|nits|V|A|%))"
    r"(?!\w)"
)


def list_motion_styles() -> list[dict[str, Any]]:
    return [dict(s) for s in MOTION_STYLES]


def sanitize_continuity_transitions(
    transitions: Sequence[str],
    *,
    preserve_continuity: bool = True,
) -> tuple[str, ...]:
    """Ensure transition names never introduce dark/blank black frames when preserving product continuity."""
    cleaned = [str(t or "fade").strip().lower() for t in transitions if str(t or "").strip()]
    if not cleaned:
        return ("fade", "smoothup", "smoothleft", "fade")
    if not preserve_continuity:
        return tuple(cleaned)
    black_like = {"fadeblack", "fadewhite"}
    safe = [("smoothup" if t in black_like else t) for t in cleaned]
    return tuple(safe)


def resolve_motion_style(style_id: str | None) -> dict[str, Any]:
    raw = str(style_id or "cinematic_zoom").strip().lower()
    canonical = LEGACY_STYLE_ALIASES.get(raw, raw)
    if canonical in MOTION_STYLE_BY_ID:
        return dict(MOTION_STYLE_BY_ID[canonical])
    if canonical in EXTRA_MOTION_STYLES:
        return dict(EXTRA_MOTION_STYLES[canonical])
    return dict(MOTION_STYLE_BY_ID["cinematic_zoom"])


def select_motion_style(
    *,
    category: str | None = None,
    recent_styles: Sequence[str] = (),
    seed: str | int | None = None,
    randomize: bool = False,
) -> dict[str, Any]:
    """Select an automatic, non-repeating Motion V3 style matched to product category."""
    cat = str(category or "other").strip().lower()
    avoid = {LEGACY_STYLE_ALIASES.get(str(x).strip().lower(), str(x).strip().lower()) for x in recent_styles if x}
    rng = random.Random(seed) if seed is not None else random.SystemRandom()

    cat_matches = [
        s for s in MOTION_STYLES
        if any(c in cat or cat in c for c in (s.get("recommended_categories") or []))
    ]
    pool = [s for s in (cat_matches or list(MOTION_STYLES)) if s["id"] not in avoid]
    if not pool:
        pool = [s for s in MOTION_STYLES if s["id"] not in avoid]
    if not pool:
        pool = list(cat_matches or MOTION_STYLES)

    if randomize:
        return dict(rng.choice(pool))
    return dict(pool[0])


def normalize_motion_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and clamp user-submitted Motion V3 controls safely."""
    cfg = dict(raw or {})
    mode = str(cfg.get("mode") or "auto").strip().lower()
    if mode not in MOTION_MODES:
        mode = "auto"

    raw_style = str(cfg.get("style") or cfg.get("animation_style") or "").strip().lower() or None
    style = None
    if raw_style:
        canonical = LEGACY_STYLE_ALIASES.get(raw_style, raw_style)
        if canonical in MOTION_STYLE_BY_ID or canonical in EXTRA_MOTION_STYLES:
            style = canonical

    try:
        speed = float(cfg.get("speed", 1.0))
    except (TypeError, ValueError):
        speed = 1.0
    speed = round(max(0.5, min(2.0, speed)), 2)

    try:
        intensity = float(cfg.get("intensity", 0.75))
    except (TypeError, ValueError):
        intensity = 0.75
    intensity = round(max(0.0, min(1.0, intensity)), 2)

    return {
        "mode": mode,
        "style": style,
        "speed": speed,
        "intensity": intensity,
    }


def motion_config_hash(raw: dict[str, Any] | None) -> str:
    norm = normalize_motion_config(raw)
    blob = json.dumps(norm, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:10]


def extract_verified_counters(specs: Iterable[str] | None, max_items: int = 3) -> list[dict[str, str]]:
    """Extract ONLY real numeric specs present in verified listing text. Never fabricates values."""
    counters: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_spec in specs or []:
        text = " ".join(str(raw_spec or "").split())
        if not text:
            continue
        match = _METRIC_RE.search(text)
        if not match:
            continue
        value = match.group(1).strip()
        if value.lower() in seen:
            continue
        seen.add(value.lower())
        label = (text[: match.start()] + " " + text[match.end() :]).strip(" :,-|·/")
        label = " ".join(label.split())[:22] or "VERIFIED SPEC"
        counters.append({"value": value, "label": label.upper()})
        if len(counters) >= max_items:
            break
    return counters


def assign_real_multi_angle_paths(
    authorized_paths: Sequence[Any],
    *,
    scene_count: int = 4,
    closeup_fallback: Any = None,
) -> list[Any]:
    """Map real authorized product photographs across scenes without fabricating unseen angles.

    When multiple distinct authorized photos exist, rotate through them across scenes.
    When only one authorized photo exists, use it cleanly (and optional verified crop closeup
    for the detail scene only).
    """
    valid = [p for p in authorized_paths if p]
    if not valid:
        return [None] * scene_count
    if len(valid) == 1:
        primary = valid[0]
        closeup = closeup_fallback or primary
        return [primary if idx != 1 else closeup for idx in range(scene_count)]
    return [valid[idx % len(valid)] for idx in range(scene_count)]


def _clamp_zoom(val: float, low: float = 1.0, high: float = 1.065) -> float:
    return round(max(low, min(high, val)), 4)


def build_layer_motion_expr(
    *,
    layer: str,
    scene_idx: int,
    frames: int,
    style_id: str,
    speed: float = 1.0,
    intensity: float = 0.75,
    output_width: int = REEL_WIDTH,
    output_height: int = REEL_HEIGHT,
    fps: int = REEL_FPS,
) -> str:
    """Build safe, aspect-preserving FFmpeg 4.4+ zoompan expression per independent layer.

    layer: "bg" | "subject" | "shadow"
    Applies speed (frequency/rate scaling) and intensity (amplitude scaling) visibly in real FFmpeg output.
    Subject zoompan stays >= 1.0 and <= 1.065 with bounded upper-middle framing so motion never
    unintentionally shrinks or crops wide/tall/square products or pushes them into HUD cards.
    """
    total_f = max(1, int(frames))
    sp = max(0.5, min(2.0, float(speed)))
    amp = max(0.0, min(1.0, float(intensity)))
    out_w = max(2, int(output_width))
    out_h = max(2, int(output_height))
    out_fps = max(1, int(fps))
    px_scale = max(0.2, float(out_w) / float(REEL_WIDTH))
    # Effective motion progress rate: faster speeds complete motion arcs sooner while holding smoothly
    prog = f"min(on*{sp:.2f}/{total_f},1)"
    osc = f"sin(2*PI*on*{sp:.2f}/{total_f})"
    cos_osc = f"cos(2*PI*on*{sp:.2f}/{total_f})"

    canonical = resolve_motion_style(style_id)["id"]
    variant = scene_idx % 4

    # Base zoompan dimensions match each layer's target canvas to preserve exact aspect ratio
    out_size = f"{out_w}x{out_h}"

    if layer == "bg":
        z_delta = round(0.02 + 0.065 * amp, 4)
        pan_px = round((10 + 28 * amp) * px_scale, 1)
        if canonical in ("minimal_studio_motion", "luxury_pedestal"):
            z_delta = round(0.015 + 0.03 * amp, 4)
            pan_px = round((6 + 14 * amp) * px_scale, 1)
        if variant % 2 == 0:
            z_expr = f"min(1.0+{z_delta}*{prog},{_clamp_zoom(1.0 + z_delta, 1.0, 1.14)})"
            x_expr = f"iw/2-(iw/zoom/2)+{pan_px}*{osc}"
            y_expr = f"ih/2-(ih/zoom/2)-{round(pan_px * 0.7, 1)}*{cos_osc}"
        else:
            z_top = _clamp_zoom(1.0 + z_delta, 1.0, 1.14)
            z_expr = f"max({z_top}-{z_delta}*{prog},1.0)"
            x_expr = f"iw/2-(iw/zoom/2)-{pan_px}*{osc}"
            y_expr = f"ih/2-(ih/zoom/2)+{round(pan_px * 0.65, 1)}*{osc}"
        return f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={total_f}:s={out_size}:fps={out_fps}"

    if layer == "shadow":
        # Shadow breathes subtly opposite to the floating subject for grounded 3D depth
        z_delta = round(0.015 + 0.04 * amp, 4)
        sx = round((6 + 18 * amp) * px_scale, 1)
        sy = round((4 + 12 * amp) * px_scale, 1)
        sign = -1 if canonical in ("dramatic_shadow_reveal", "dynamic_parallax") else 1
        if canonical == "dramatic_shadow_reveal":
            sx = round((14 + 28 * amp) * px_scale, 1)
            sy = round((8 + 18 * amp) * px_scale, 1)
        z_expr = f"min(1.0+{z_delta}*{prog},{_clamp_zoom(1.0 + z_delta, 1.0, 1.07)})"
        x_expr = f"iw/2-(iw/zoom/2)+{sign * sx}*{osc}"
        y_expr = f"(ih-ih/zoom)*0.30-{sy}*{cos_osc}"
        return f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={total_f}:s={out_size}:fps={out_fps}"

    # Subject hero layer: 12 distinct motion signatures (never shrinks < 1.0, never clips product edges)
    if canonical == "floating_reveal":
        z_d = round(0.02 + 0.035 * amp, 4)
        bob = round((6 + 12 * amp) * px_scale, 1)
        z_expr = f"min(1.0+{z_d}*{prog},{_clamp_zoom(1.0 + z_d)})"
        x_expr = f"iw/2-(iw/zoom/2)+{round(bob * 0.45, 1)}*{osc}"
        y_expr = f"(ih-ih/zoom)*0.30+{bob}*{osc}"
    elif canonical == "luxury_pedestal":
        z_d = round(0.018 + 0.03 * amp, 4)
        rise = round((6 + 10 * amp) * px_scale, 1)
        z_expr = f"min(1.0+{z_d}*{prog},{_clamp_zoom(1.0 + z_d)})"
        x_expr = f"iw/2-(iw/zoom/2)+{round((4 + 6 * amp) * px_scale, 1)}*{osc}"
        y_expr = f"(ih-ih/zoom)*0.30+{rise}*(1-{prog})"
    elif canonical == "spotlight_reveal":
        z_d = round(0.025 + 0.035 * amp, 4)
        z_expr = f"min(1.0+{z_d}*{prog},{_clamp_zoom(1.0 + z_d)})"
        x_expr = f"iw/2-(iw/zoom/2)+{round((6 + 12 * amp) * px_scale, 1)}*{cos_osc}"
        y_expr = f"(ih-ih/zoom)*0.30-{round((5 + 10 * amp) * px_scale, 1)}*{osc}"
    elif canonical == "macro_detail_zoom":
        z_d = round(0.03 + 0.035 * amp, 4)
        if variant % 2 == 0:
            z_expr = f"min(1.0+{z_d}*{prog},{_clamp_zoom(1.0 + z_d)})"
            x_expr = f"(iw-iw/zoom)*(0.35+0.30*{prog})"
            y_expr = f"(ih-ih/zoom)*(0.26+0.10*{prog})"
        else:
            z_top = _clamp_zoom(1.0 + z_d)
            z_expr = f"max({z_top}-{z_d}*{prog},1.0)"
            x_expr = f"(iw-iw/zoom)*(0.65-0.30*{prog})"
            y_expr = f"(ih-ih/zoom)*(0.36-0.10*{prog})"
    elif canonical == "smooth_slide_reveal":
        z_d = round(0.025 + 0.035 * amp, 4)
        z_expr = f"min(1.005+{z_d}*{prog},{_clamp_zoom(1.005 + z_d)})"
        if variant % 2 == 0:
            x_expr = f"(iw-iw/zoom)*(0.20+0.60*{prog})"
            y_expr = f"(ih-ih/zoom)*0.30-{round((5 + 8 * amp) * px_scale, 1)}*{osc}"
        else:
            x_expr = f"(iw-iw/zoom)*(0.80-0.60*{prog})"
            y_expr = f"(ih-ih/zoom)*(0.25+0.10*{prog})"
    elif canonical == "dynamic_parallax":
        z_d = round(0.025 + 0.035 * amp, 4)
        drift = round((8 + 12 * amp) * px_scale, 1)
        if variant % 2 == 0:
            z_expr = f"min(1.005+{z_d}*{prog},{_clamp_zoom(1.005 + z_d)})"
            x_expr = f"(iw-iw/zoom)*(0.25+0.50*{prog})+{round(drift * 0.5, 1)}*{osc}"
            y_expr = f"(ih-ih/zoom)*(0.34-0.08*{prog})-{round(drift * 0.4, 1)}*{cos_osc}"
        else:
            z_top = _clamp_zoom(1.01 + z_d)
            z_expr = f"max({z_top}-{z_d}*{prog},1.005)"
            x_expr = f"(iw-iw/zoom)*(0.75-0.50*{prog})-{round(drift * 0.5, 1)}*{osc}"
            y_expr = f"(ih-ih/zoom)*(0.26+0.08*{prog})+{round(drift * 0.4, 1)}*{osc}"
    elif canonical == "diagonal_product_entry":
        z_d = round(0.025 + 0.035 * amp, 4)
        z_expr = f"min(1.008+{z_d}*{prog},{_clamp_zoom(1.008 + z_d)})"
        if variant % 2 == 0:
            x_expr = f"(iw-iw/zoom)*(0.15+0.70*{prog})"
            y_expr = f"(ih-ih/zoom)*(0.42-0.18*{prog})"
        else:
            x_expr = f"(iw-iw/zoom)*(0.85-0.70*{prog})"
            y_expr = f"(ih-ih/zoom)*(0.24+0.18*{prog})"
    elif canonical == "animated_reflection":
        z_d = round(0.018 + 0.03 * amp, 4)
        sway = round((5 + 10 * amp) * px_scale, 1)
        z_expr = f"min(1.0+{z_d}*{prog},{_clamp_zoom(1.0 + z_d)})"
        x_expr = f"iw/2-(iw/zoom/2)+{sway}*{osc}"
        y_expr = f"(ih-ih/zoom)*0.30+{round(sway * 0.45, 1)}*{cos_osc}"
    elif canonical == "split_screen_features":
        z_d = round(0.02 + 0.032 * amp, 4)
        z_expr = f"min(1.0+{z_d}*{prog},{_clamp_zoom(1.0 + z_d)})"
        x_expr = f"iw/2-(iw/zoom/2)-{round((4 + 8 * amp) * px_scale, 1)}*{osc}"
        y_expr = f"(ih-ih/zoom)*0.30-{round((4 + 8 * amp) * px_scale, 1)}*{prog}"
    elif canonical == "dramatic_shadow_reveal":
        z_d = round(0.022 + 0.035 * amp, 4)
        z_expr = f"min(1.0+{z_d}*{prog},{_clamp_zoom(1.0 + z_d)})"
        x_expr = f"iw/2-(iw/zoom/2)+{round((6 + 12 * amp) * px_scale, 1)}*{osc}"
        y_expr = f"(ih-ih/zoom)*0.30-{round((6 + 10 * amp) * px_scale, 1)}*{prog}"
    elif canonical == "minimal_studio_motion":
        z_d = round(0.015 + 0.025 * amp, 4)
        if variant % 2 == 0:
            z_expr = f"min(1.0+{z_d}*{prog},{_clamp_zoom(1.0 + z_d, 1.0, 1.05)})"
        else:
            z_top = _clamp_zoom(1.0 + z_d, 1.0, 1.05)
            z_expr = f"max({z_top}-{z_d}*{prog},1.0)"
        x_expr = f"iw/2-(iw/zoom/2)+{round((3 + 6 * amp) * px_scale, 1)}*{osc}"
        y_expr = f"(ih-ih/zoom)*0.30+{round((3 + 5 * amp) * px_scale, 1)}*{cos_osc}"
    elif canonical == "ugc_handheld":
        z_d = round(0.025 + 0.035 * amp, 4)
        z_expr = f"min(1.005+{z_d}*{prog},{_clamp_zoom(1.005 + z_d)})"
        x_expr = f"(iw-iw/zoom)*(0.50+0.18*{osc})"
        y_expr = f"(ih-ih/zoom)*(0.32-0.06*{prog})+{round((5 + 8 * amp) * px_scale, 1)}*sin(3*PI*on*{sp:.2f}/{total_f})"
    else:
        # cinematic_zoom
        z_d = round(0.022 + 0.038 * amp, 4)
        drift = round((5 + 10 * amp) * px_scale, 1)
        if variant % 2 == 0:
            z_expr = f"min(1.0+{z_d}*{prog},{_clamp_zoom(1.0 + z_d)})"
            x_expr = f"iw/2-(iw/zoom/2)+{drift}*{osc}"
            y_expr = f"(ih-ih/zoom)*0.30-{round(drift * 0.75, 1)}*{cos_osc}"
        else:
            z_top = _clamp_zoom(1.005 + z_d)
            z_expr = f"max({z_top}-{z_d}*{prog},1.0)"
            x_expr = f"(iw-iw/zoom)*(0.30+0.40*{prog})"
            y_expr = f"(ih-ih/zoom)*0.30+{drift}*{osc}"

    return f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={total_f}:s={out_size}:fps={out_fps}"


def hud_entrance_overlay_y(dur: float, speed: float = 1.0, intensity: float = 0.75) -> str:
    """Return FFmpeg overlay y-expression for independent smooth HUD entrance slide-up."""
    sp = max(0.5, min(2.0, float(speed)))
    amp = max(0.0, min(1.0, float(intensity)))
    slide_px = int(round(12 + 34 * amp))
    ease_sec = round(max(0.22, min(0.85, (dur * 0.22) / sp)), 3)
    return f"if(lt(t,{ease_sec}),{slide_px}*(1-t/{ease_sec}),0)"
