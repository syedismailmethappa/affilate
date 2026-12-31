from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.commerce.models import Product, ProductMedia
from apps.content.services.ugc_prompt import build_ugc_video_prompt
from apps.media_pipeline.video_renderer import ANIMATION_STYLES, build_music_showcase_ffmpeg_cmd


def _make_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.mark.django_db
def test_build_ugc_video_prompt_substitutes_variables_and_preserves_reference_rights(
    workspace_a, amazon_network
):
    product = Product.objects.create(
        workspace=workspace_a,
        network=amazon_network,
        title="Anker Soundcore Liberty 4 NC",
        merchant="Amazon India",
        category="electronics",
        description="Wireless earbuds with charging case and USB-C port.",
        current_price=Decimal("0.00"),
        source_url="https://www.amazon.in/dp/B0TESTUGC01",
        affiliate_url="https://www.amazon.in/dp/B0TESTUGC01?tag=demo-21",
        status=Product.Status.APPROVED,
        verified_at=timezone.now(),
    )
    ProductMedia.objects.create(
        product=product,
        image_url="https://cdn.example.com/liberty4nc.jpg",
        rights_status=ProductMedia.RightsStatus.AUTHORIZED,
        rights_source="brand_kit",
        allow_modification=True,
        is_primary=True,
    )

    compiled = build_ugc_video_prompt(
        product,
        outfit_style="minimal beige cotton kurti",
        room_setting="warm desk room with indoor plants",
        product_name="Soundcore Liberty 4 NC",
        product_action="opening the matte charging case cleanly",
    )

    prompt = compiled["prompt"]
    assert "minimal beige cotton kurti" in prompt
    assert "warm desk room with indoor plants" in prompt
    assert "Soundcore Liberty 4 NC" in prompt
    assert "opening the matte charging case cleanly" in prompt
    assert "No speaking, no lip-sync, no voice narration." in prompt
    assert "Original upbeat instrumental technology theme music." in prompt
    assert "No fabricated testimonials, unverified product claims, fake discounts" in prompt
    assert "1080x1920, 30 FPS, 20 seconds." in prompt
    assert compiled["reference_media"]["has_authorized_reference"] is True
    assert compiled["reference_media"]["image_url"] == "https://cdn.example.com/liberty4nc.jpg"
    assert len(compiled["scenes"]) == 4


def test_ugc_handheld_animation_style_builds_valid_1080x1920_30fps_ffmpeg_cmd(tmp_path):
    assert "ugc_handheld" in ANIMATION_STYLES
    scenes = []
    for i in range(4):
        p = tmp_path / f"s{i}.png"
        p.write_bytes(b"png")
        scenes.append(p)
    audio = tmp_path / "bg.wav"
    audio.write_bytes(b"wav")
    out = tmp_path / "out.mp4"

    cmd = build_music_showcase_ffmpeg_cmd(
        ffmpeg_bin="ffmpeg",
        scene_paths=scenes,
        music_audio_path=audio,
        output_mp4_path=out,
        total_duration=20.0,
        bpm=120,
        animation_style="ugc_handheld",
        music_volume=0.75,
    )
    joined = " ".join(cmd)
    assert "1080x1920" in joined
    assert "fps=30" in joined
    assert "xfade=" in joined
    assert "-t 20.000" in joined


@pytest.mark.django_db
def test_studio_ugc_prompt_endpoint_enforces_workspace_isolation(
    workspace_a, workspace_b, user_a, user_b, amazon_network
):
    product = Product.objects.create(
        workspace=workspace_a,
        network=amazon_network,
        title="Keychron K2 Wireless Keyboard",
        merchant="Flipkart",
        category="computers",
        description="Compact 75% wireless mechanical keyboard.",
        current_price=Decimal("7999.00"),
        source_url="https://example.com/keychron-k2",
        affiliate_url="https://example.com/keychron-k2?tag=x",
        status=Product.Status.APPROVED,
        verified_at=timezone.now(),
    )

    resp_ok = _make_client(user_a).post(
        "/api/v1/content/studio/ugc-prompt/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "outfit_style": "pastel overshirt",
        },
        format="json",
    )
    assert resp_ok.status_code == 200
    assert "pastel overshirt" in resp_ok.data["prompt"]
    assert resp_ok.data["specs"]["duration_seconds"] == 20

    resp_denied = _make_client(user_b).post(
        "/api/v1/content/studio/ugc-prompt/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
        },
        format="json",
    )
    assert resp_denied.status_code == 403
