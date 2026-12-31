"""Structured 9:16 UGC Showcase Prompt builder grounded in authorized product media."""
from __future__ import annotations

import re
from typing import Any

DEFAULT_OUTFIT_STYLE = "a smart-casual neutral linen top"
DEFAULT_ROOM_SETTING = "modern sunlit minimalist desk corner with soft window daylight"

CATEGORY_ACTION_DEFAULTS: dict[str, str] = {
    "smartphones": "turning the phone gently in hand to highlight the display bezels, camera module, and frame finish",
    "computers": "tilting the device slightly to show the slim chassis, keyboard deck, and connectivity ports",
    "electronics": "rotating the device smoothly in hand to highlight its build texture, controls, and compact profile",
    "accessories": "holding the accessory closer to the lens and demonstrating its clasp, ports, and everyday ergonomic size",
    "home_kitchen": "presenting the item upright on the palm and rotating it smoothly to reveal surface finish and contours",
    "fashion": "holding the piece in clear daylight to show stitching details, fabric drape, and true color tone",
    "beauty": "holding the bottle steadily toward natural window light while rotating the label cleanly toward the camera",
    "books": "holding the book cover upright and gently fanning the spine and printed pages toward the lens",
    "other": "holding the product steadily in hand and rotating it smoothly to show its primary features and finish",
}


def _clean_var(value: str | None, fallback: str, max_len: int = 160) -> str:
    cleaned = re.sub(r"[\r\n\t]+", " ", str(value or "")).strip()
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return (cleaned or fallback)[:max_len]


def get_default_ugc_fields(product, *, overrides: dict[str, Any] | None = None) -> dict[str, str]:
    """Return safe, non-fabricated defaults for UGC scene variables."""
    ovr = overrides or {}
    category = getattr(product, "category", "other") or "other"
    default_action = CATEGORY_ACTION_DEFAULTS.get(category, CATEGORY_ACTION_DEFAULTS["other"])
    return {
        "outfit_style": _clean_var(ovr.get("outfit_style"), DEFAULT_OUTFIT_STYLE, 120),
        "room_setting": _clean_var(ovr.get("room_setting"), DEFAULT_ROOM_SETTING, 140),
        "product_name": _clean_var(ovr.get("product_name"), getattr(product, "title", "Featured Product"), 160),
        "product_action": _clean_var(ovr.get("product_action"), default_action, 200),
    }


def resolve_authorized_reference_media(product) -> dict[str, Any]:
    """Inspect product media and return only authorized/licensed/user-owned reference image info."""
    media_items = list(product.media_items.all()) if hasattr(product, "media_items") else []
    usable = [m for m in media_items if getattr(m, "can_use_in_render", False) and getattr(m, "image_url", "")]
    usable.sort(key=lambda m: (0 if getattr(m, "is_primary", False) else 1))
    primary = usable[0] if usable else None
    return {
        "has_authorized_reference": primary is not None,
        "image_url": primary.image_url if primary else None,
        "rights_status": primary.rights_status if primary else None,
        "rights_source": primary.rights_source if primary else "",
        "allow_modification": bool(primary.allow_modification) if primary else False,
    }


def build_ugc_video_prompt(
    product,
    *,
    outfit_style: str | None = None,
    room_setting: str | None = None,
    product_name: str | None = None,
    product_action: str | None = None,
) -> dict[str, Any]:
    """Compile the vertical 9:16 20s 30 FPS UGC prompt from verified product & scene fields."""
    fields = get_default_ugc_fields(
        product,
        overrides={
            "outfit_style": outfit_style,
            "room_setting": room_setting,
            "product_name": product_name,
            "product_action": product_action,
        },
    )
    ref = resolve_authorized_reference_media(product)

    prompt_text = (
        "Vertical 9:16 realistic UGC-style smartphone video with an iPhone 15 Pro front-camera aesthetic.\n\n"
        f"A fictional young Indian woman in her mid-20s wearing {fields['outfit_style']} sits in a bright, "
        f"naturally lit {fields['room_setting']}.\n\n"
        f"She smiles naturally and holds {fields['product_name']} clearly in the foreground, "
        f"demonstrating the product through {fields['product_action']}.\n\n"
        "Use the supplied authorized product reference image. Preserve the product's actual appearance, "
        "colors, branding and physical dimensions.\n\n"
        "Scene 1 (0-3 seconds):\nNatural product reveal with an engaging visual hook.\n\n"
        "Scene 2 (3-8 seconds):\nClose-up product demonstration.\n\n"
        "Scene 3 (8-14 seconds):\nDetailed product views with smooth camera movements.\n\n"
        "Scene 4 (14-20 seconds):\nFinal product showcase with space for a call to action.\n\n"
        "Soft natural daylight, realistic skin texture, subtle handheld camera motion, natural expressions, "
        "shallow depth of field and authentic home-recorded atmosphere.\n\n"
        "No speaking, no lip-sync, no voice narration.\n"
        "Original upbeat instrumental technology theme music.\n"
        "Smooth beat-synchronized transitions.\n\n"
        "No fabricated testimonials, unverified product claims, fake discounts, distorted products or artificial logos.\n\n"
        "1080x1920, 30 FPS, 20 seconds."
    )

    return {
        "prompt": prompt_text,
        "variables": fields,
        "reference_media": ref,
        "specs": {
            "aspect_ratio": "9:16",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "duration_seconds": 20,
            "audio_mode": "music_only",
            "music_style": "upbeat_tech",
            "speaking": False,
            "lip_sync": False,
            "voice_narration": False,
        },
        "scenes": [
            {"scene": 1, "window": "0-3s", "title": "Natural product reveal with an engaging visual hook"},
            {"scene": 2, "window": "3-8s", "title": "Close-up product demonstration"},
            {"scene": 3, "window": "8-14s", "title": "Detailed product views with smooth camera movements"},
            {"scene": 4, "window": "14-20s", "title": "Final product showcase with space for a call to action"},
        ],
    }
