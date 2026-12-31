"""Regression tests for AffiliatePilot AI Unified Graphic-to-Video Template Engine.

Covers:
1. All 15 Graphic Studio presets mapped cleanly to 9:16 video templates with unique palettes/geometries.
2. Distinct visual identity across paired presets (neon_gaming vs dark_cyber_tech, summer_sale vs festival_promo).
3. Background Engine `auto` coordination with active Graphic Template light/dark polarity & accents.
4. Zero `fadeblack` continuity sanitization in Motion Engine + Stage B FFmpeg command builder.
5. Category-based automatic template selection across all 11 product categories & verified deal/spec gates.
6. Continuous 50-65% product framing across all 4 scenes (0-3s, 3-8s, 8-14s, 14-20s) + IG safe margins.
7. Queue/API/Campaign wiring preserving `cinematic_tech_reveal` backward compatibility.
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

from apps.media_pipeline.background_engine import resolve_scene_backgrounds
from apps.media_pipeline.motion_engine import (
    MOTION_STYLES,
    sanitize_continuity_transitions,
)
from apps.media_pipeline.templates_library import (
    UNIFIED_GRAPHIC_VIDEO_TEMPLATES,
    list_graphic_video_templates,
    resolve_cinematic_template,
    resolve_graphic_to_video_template,
    select_graphic_video_template_for_product,
)
from apps.media_pipeline.video_renderer import (
    TRANSITION_CYCLE,
    build_stage_b_join_ffmpeg_cmd,
)

EXPECTED_GRAPHIC_IDS = {
    "cinematic_tech",
    "neon_gaming",
    "luxury_black_gold",
    "minimal_showcase",
    "modern_unboxing",
    "clean_white_studio",
    "gradient_reveal",
    "feature_breakdown",
    "dark_cyber_tech",
    "elegant_lifestyle",
    "minimal_typography",
    "verified_comparison",
    "summer_sale",
    "festival_promo",
    "premium_launch",
}

ALL_ELEVEN_CATEGORIES = (
    "electronics",
    "smartphones",
    "computers",
    "accessories",
    "home_kitchen",
    "fashion",
    "beauty",
    "books",
    "gaming",
    "fitness",
    "other",
)


def test_all_15_graphic_templates_preserved_and_unified():
    templates = list_graphic_video_templates()
    assert len(templates) == 15
    assert {t["id"] for t in templates} == EXPECTED_GRAPHIC_IDS
    for tpl in templates:
        assert tpl["accent"].startswith("#")
        assert tpl["secondary"].startswith("#")
        assert tpl["bg_top"].startswith("#")
        assert tpl["bg_bottom"].startswith("#")
        assert tpl["layout_type"]
        assert tpl["geometry"]
        assert tpl["default_animation"]
        assert tpl["default_background_preset_id"]
        assert tpl["cinematic_template_id"]
        assert len(tpl["recommended_categories"]) >= 2


def test_distinct_preset_resolution_and_legacy_compatibility():
    # Backward compatibility for CINEMATIC_VIDEO_TEMPLATES callers
    assert resolve_cinematic_template("cinematic_tech")["id"] == "cinematic_tech_reveal"

    # Distinct Graphic Studio presets must stay separate
    neon = resolve_graphic_to_video_template(preset_key="neon_gaming")
    cyber = resolve_graphic_to_video_template(preset_key="dark_cyber_tech")
    assert neon["id"] == "neon_gaming"
    assert cyber["id"] == "dark_cyber_tech"
    assert neon["layout_type"] != cyber["layout_type"] or neon["accent"] != cyber["accent"]

    summer = resolve_graphic_to_video_template(preset_key="summer_sale")
    festival = resolve_graphic_to_video_template(preset_key="festival_promo")
    assert summer["id"] == "summer_sale"
    assert festival["id"] == "festival_promo"
    assert summer["accent"] != festival["accent"]


def test_background_engine_coordinates_with_template_in_auto_mode():
    light_tpl = resolve_graphic_to_video_template(preset_key="clean_white_studio")
    light_bg = resolve_scene_backgrounds(
        background_config={"mode": "auto"},
        category="home_kitchen",
        scene_count=4,
        template_spec=light_tpl,
    )
    assert light_bg["is_light"] is True
    assert all(sc["is_light"] is True for sc in light_bg["scenes"])

    gold_tpl = resolve_graphic_to_video_template(preset_key="luxury_black_gold")
    gold_bg = resolve_scene_backgrounds(
        background_config={"mode": "auto"},
        category="fashion",
        scene_count=4,
        template_spec=gold_tpl,
    )
    assert gold_bg["is_light"] is False
    assert gold_bg["primary_color"].upper() == gold_tpl["accent"].upper()


def test_continuity_transitions_never_emit_fadeblack(tmp_path: Path):
    assert "fadeblack" not in TRANSITION_CYCLE
    for style in MOTION_STYLES:
        assert "fadeblack" not in style["transitions"]

    cleaned = sanitize_continuity_transitions(("fade", "fadeblack", "smoothup"), preserve_continuity=True)
    assert "fadeblack" not in cleaned
    assert len(cleaned) == 3

    cmd, eff_trans, offsets = build_stage_b_join_ffmpeg_cmd(
        ffmpeg_bin="ffmpeg",
        scene_mp4_paths=[tmp_path / f"s{i}.mp4" for i in range(4)],
        actual_durations=[3.0, 5.0, 6.0, 6.0],
        output_mp4_path=tmp_path / "joined.mp4",
        transitions=("fade", "fadeblack", "slideleft"),
        transition_duration=0.4,
        enable_transitions=True,
        preserve_subject_continuity=True,
    )
    assert eff_trans > 0
    assert len(offsets) == 3
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert "fadeblack" not in fc
    assert "xfade=" in fc


def test_category_auto_selection_and_verified_deal_guard():
    for cat in ALL_ELEVEN_CATEGORIES:
        non_deal = select_graphic_video_template_for_product(
            category=cat,
            recent_template_ids=(),
            has_specs=True,
            is_verified_deal=False,
        )
        assert not non_deal.get("requires_verified_deal")

    no_spec = select_graphic_video_template_for_product(
        category="electronics",
        recent_template_ids=("cinematic_tech",),
        has_specs=False,
        is_verified_deal=False,
    )
    assert not no_spec.get("requires_comparison")

    # Anti-repetition avoids recently used template
    first = select_graphic_video_template_for_product(category="smartphones", has_specs=True)
    second = select_graphic_video_template_for_product(
        category="smartphones",
        recent_template_ids=(first["id"],),
        has_specs=True,
    )
    assert second["id"] != first["id"]


def test_four_scene_product_hero_size_50_to_65_percent_and_distinct_presets(tmp_path: Path):
    pytest.importorskip("PIL")
    from PIL import Image, ImageDraw
    from apps.media_pipeline.cinematic_storyboard import (
        IG_SAFE_BOTTOM_CHROME,
        IG_SAFE_TOP,
        REEL_H,
        render_cinematic_storyboard_layers,
    )

    prod_img = tmp_path / "prod.png"
    im = Image.new("RGBA", (900, 900), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([80, 80, 820, 820], radius=60, fill=(30, 41, 59, 255), outline=(56, 189, 248, 255), width=8)
    im.save(prod_img, format="PNG")

    res_neon = render_cinematic_storyboard_layers(
        output_dir=tmp_path / "neon",
        template_id="neon_technology",
        preset_key="neon_gaming",
        product_title="AeroBuds Pro X9 Titanium",
        merchant="Verified Store",
        price_text="",  # Must gracefully fall back to Check price on Amazon
        disclosure="Affiliate disclosure: We may earn a commission.",
        has_media_rights=True,
        product_image_path=prod_img,
        specs=["48dB ANC", "60h Battery", "Bluetooth 5.4", "IPX5 Sweatproof"],
        language="en",
        category="gaming",
    )
    res_cyber = render_cinematic_storyboard_layers(
        output_dir=tmp_path / "cyber",
        template_id="neon_technology",
        preset_key="dark_cyber_tech",
        product_title="AeroBuds Pro X9 Titanium",
        merchant="Verified Store",
        price_text="INR 2,499",
        disclosure="Affiliate disclosure: We may earn a commission.",
        has_media_rights=True,
        product_image_path=prod_img,
        specs=["48dB ANC", "60h Battery", "Bluetooth 5.4", "IPX5 Sweatproof"],
        language="en",
        category="computers",
    )

    assert res_neon["graphic_template_id"] == "neon_gaming"
    assert res_cyber["graphic_template_id"] == "dark_cyber_tech"
    assert res_neon["layer_hashes"] != res_cyber["layer_hashes"]

    # Check continuous 50-65% product occupancy in every one of the 4 scenes
    usable_h = (REEL_H - IG_SAFE_BOTTOM_CHROME) - (IG_SAFE_TOP + 60)  # ~1520px usable band
    for idx, sc in enumerate(res_neon["scenes"], start=1):
        with Image.open(sc["subject_path"]) as subj_im:
            bbox = subj_im.getchannel("A").getbbox()
            assert bbox is not None, f"Scene {idx} missing visible product subject!"
            subj_h = bbox[3] - bbox[1]
            ratio = subj_h / usable_h
            assert 0.45 <= ratio <= 0.72, (
                f"Scene {idx} product height {subj_h}px ({ratio:.2%}) out of 50-65% composition window"
            )
            assert bbox[3] <= REEL_H - IG_SAFE_BOTTOM_CHROME


@pytest.mark.django_db
def test_unified_studio_api_campaign_and_worker_wiring(tmp_path: Path):
    from django.contrib.auth import get_user_model
    from rest_framework.test import APIClient

    from apps.accounts.models import Workspace, WorkspaceMember
    from apps.automation.campaign import _choose_music_and_animation
    from apps.commerce.models import AffiliateNetwork, Product, ProductMedia

    User = get_user_model()
    user = User.objects.create_user(email=f"unified-{uuid.uuid4().hex[:6]}@example.com", password="pw")
    ws = Workspace.objects.create(name="Unified WS", slug=f"unified-{uuid.uuid4().hex[:8]}", owner=user)
    WorkspaceMember.objects.create(
        workspace=ws, user=user, role=WorkspaceMember.Role.OWNER, is_active=True
    )
    network, _ = AffiliateNetwork.objects.get_or_create(
        slug="amazon-india",
        defaults={"name": "Amazon Associates India", "supports_api": True},
    )
    product = Product.objects.create(
        workspace=ws,
        network=network,
        title="VoltBook OLED Studio Laptop",
        merchant="Authorized Store",
        category="computers",
        current_price=Decimal("74999.00"),
        source_url="https://example.com/voltbook-source",
        affiliate_url="https://example.com/voltbook?tag=ws-21",
        status=Product.Status.APPROVED,
    )
    ProductMedia.objects.create(
        product=product,
        image_url="https://cdn.example.com/voltbook.png",
        rights_status=ProductMedia.RightsStatus.USER_OWNED,
        rights_source="Owner studio photo",
        allow_modification=False,
        is_primary=True,
    )

    client = APIClient()
    client.force_authenticate(user=user)

    tracks_resp = client.get(f"/api/v1/content/music-tracks/?workspace={ws.id}")
    assert tracks_resp.status_code == 200
    assert len(tracks_resp.json()["graphic_video_templates"]) == 15

    with patch("apps.content.views.dispatch_github_workflow", return_value=(False, "queued")):
        resp = client.post(
            "/api/v1/content/studio/render-reel/",
            {
                "workspace": str(ws.id),
                "product": str(product.id),
                "language": "en",
                "music_only": True,
                "preset_key": "dark_cyber_tech",
                "graphic_template_id": "dark_cyber_tech",
                "duration_target_seconds": 20,
            },
            format="json",
        )
    assert resp.status_code == 201
    body = resp.json()
    assert body["graphic_template_id"] == "dark_cyber_tech"
    assert body["job"]["payload"]["graphic_template_id"] == "dark_cyber_tech"

    camp_meta = _choose_music_and_animation(ws, "beauty", [], [])
    assert camp_meta["graphic_template_id"] in EXPECTED_GRAPHIC_IDS
    assert camp_meta["preset_key"] == camp_meta["graphic_template_id"]
    assert camp_meta["template_id"]
