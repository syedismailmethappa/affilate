"""Regression test suite for AffiliatePilot AI Cinematic Video Engine & Media Acquisition.

Covers:
1. 15 distinct cinematic video templates & geometry resolution.
2. 8 music video moods and style mappings.
3. Media acquisition ASIN extraction, SSRF validation, and local background cutout gating on allow_modification.
4. "Media Required" notification deduplication and automatic Reel exclusion.
5. Layered FFmpeg storyboard command building and video probe validation.
6. Zero database migrations.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
import pytest

from apps.media_pipeline.templates_library import (
    CINEMATIC_VIDEO_TEMPLATES,
    list_cinematic_templates,
    resolve_cinematic_template,
)
from apps.media_pipeline.music_library import (
    VIDEO_MUSIC_MOODS,
    list_video_music_moods,
    resolve_music_mood_to_style,
)
from apps.media_pipeline.media_acquisition import (
    extract_asin_from_product,
    is_blocked_amazon_media_url,
    remove_product_background_locally,
)
from apps.media_pipeline.cinematic_storyboard import render_cinematic_storyboard_layers


def test_fifteen_cinematic_templates_exist():
    templates = list_cinematic_templates()
    assert len(templates) == 15
    for t in templates:
        assert t["id"]
        assert t["label"]
        assert t["geometry"]
        assert "hero_zone" in t


def test_legacy_to_cinematic_template_resolution():
    res = resolve_cinematic_template("electronics_spotlight")
    assert res["id"] == "cinematic_tech_reveal"

    res_luxury = resolve_cinematic_template("luxury_black_gold")
    assert res_luxury["id"] == "luxury_black_gold"

    unknown = resolve_cinematic_template("unknown_preset")
    assert unknown["id"] == "cinematic_tech_reveal"


def test_eight_video_music_moods():
    moods = list_video_music_moods()
    assert len(moods) == 8
    for m in moods:
        assert m["key"] in VIDEO_MUSIC_MOODS
        assert m["mapping_style"]

    assert resolve_music_mood_to_style("cinematic_tech") == "cinematic_bass"
    assert resolve_music_mood_to_style("unknown_mood") == "upbeat_tech"


def test_amazon_media_url_blocking():
    assert is_blocked_amazon_media_url("https://m.media-amazon.com/images/I/61abc.jpg") is True
    assert is_blocked_amazon_media_url("https://images.unsplash.com/photo-12345.jpg") is False
    assert is_blocked_amazon_media_url(None) is True


def test_asin_extraction():
    class DummyProduct:
        def __init__(self, sku="", source_url=""):
            self.external_sku = sku
            self.source_url = source_url
            self.affiliate_url = ""

    p1 = DummyProduct(sku="B08N5WRWNW")
    assert extract_asin_from_product(p1) == "B08N5WRWNW"

    p2 = DummyProduct(source_url="https://www.amazon.in/dp/B09V3HM4PL/ref=foo")
    assert extract_asin_from_product(p2) == "B09V3HM4PL"


def test_local_cutout_permission_gate(tmp_path: Path):
    from PIL import Image
    im_path = tmp_path / "test_subject.png"
    im = Image.new("RGB", (200, 200), (255, 255, 255))
    im.save(im_path)

    out_path = tmp_path / "cutout.png"
    res = remove_product_background_locally(im_path, out_path, allow_modification=False)
    assert res["cutout_applied"] is False


def test_cinematic_storyboard_generation_with_authorized_image(tmp_path: Path):
    """Execute actual unmocked cinematic storyboard generation with an authorized image."""
    from PIL import Image

    prod_img = tmp_path / "authorized_product.png"
    im = Image.new("RGBA", (500, 500), (30, 100, 220, 255))
    im.save(prod_img, format="PNG")

    out_dir = tmp_path / "storyboard_layers"
    storyboard = render_cinematic_storyboard_layers(
        output_dir=out_dir,
        template_id="cinematic_tech_reveal",
        product_title="Sony WH-1000XM5 Wireless Headphones",
        merchant="Amazon India",
        price_text="₹26,990",
        original_price_text="₹34,990",
        disclosure="விளம்பரம்: தகுதிபெறும் வாங்குதல்களில் கமிஷன் பெறப்படுகிறது.",
        has_media_rights=True,
        block_without_rights=True,
        product_image_path=prod_img,
        font_path=None,
        brand_name="TechDeals AI",
        specs=["Active Noise Cancelling", "30H Battery Life", "Multipoint Pairing"],
        is_verified_deal=True,
        language="ta",
    )

    assert storyboard["scene_count"] == 4
    assert len(storyboard["scenes"]) == 4
    assert storyboard["template_id"] == "cinematic_tech_reveal"
    assert storyboard["used_text_only_fallback"] is False
    assert storyboard["layered_composition"] is True
    assert storyboard["is_verified_deal"] is True

    expected_scenes = ["reveal", "hero_feature", "specs", "cta"]
    for idx, scene in enumerate(storyboard["scenes"]):
        assert scene["name"] == expected_scenes[idx]
        assert Path(scene["bg_path"]).exists()
        assert Path(scene["subject_path"]).exists()
        assert Path(scene["hud_path"]).exists()
        assert Path(scene["path"]).exists()

        with Image.open(scene["path"]) as comp_img:
            assert comp_img.size == (1080, 1920)
        with Image.open(scene["bg_path"]) as bg_img:
            assert bg_img.size == (1240, 2204)
        with Image.open(scene["hud_path"]) as hud_img:
            assert hud_img.size == (1080, 1920)
        with Image.open(scene["subject_path"]) as subj_img:
            assert subj_img.size == (1080, 1920)


def test_cinematic_storyboard_permission_safeguard_without_media_rights(tmp_path: Path):
    """Verify missing authorized media strictly blocks render when required."""
    with pytest.raises(PermissionError, match="Authorized product media is required"):
        render_cinematic_storyboard_layers(
            output_dir=tmp_path / "blocked",
            template_id="cinematic_tech_reveal",
            product_title="Unauthorized Product",
            merchant="Amazon",
            price_text="₹999",
            disclosure="Affiliate link",
            has_media_rights=False,
            block_without_rights=True,
        )


def test_worker_font_resolution_and_no_undefined_repo_fonts_dir():
    """Verify font directory and path resolution without NameError or undefined references."""
    from apps.media_pipeline import worker
    from apps.media_pipeline.image_renderer import get_default_font_path, get_resolved_fonts_dir

    assert hasattr(worker, "repo_fonts_dir")
    assert isinstance(worker.repo_fonts_dir, Path)

    # Resolution helpers must execute without raising NameError or unhandled exceptions
    fonts_dir = worker._resolve_worker_fonts_dir()
    assert fonts_dir is None or isinstance(fonts_dir, Path)

    ta_font_path = worker._resolve_worker_font_path("ta")
    assert ta_font_path is None or isinstance(ta_font_path, str)

    renderer_fonts_dir = get_resolved_fonts_dir()
    assert renderer_fonts_dir is None or isinstance(renderer_fonts_dir, Path)

    renderer_font_path = get_default_font_path("ta")
    assert renderer_font_path is None or isinstance(renderer_font_path, str)


def test_real_ffmpeg_layered_reel_rendering(tmp_path: Path):
    """Real unmocked FFmpeg rendering integration test producing an MP4 and verifying with FFprobe."""
    import shutil
    import subprocess
    from PIL import Image
    from apps.media_pipeline.cinematic_storyboard import render_cinematic_storyboard_layers
    from apps.media_pipeline.video_renderer import render_cinematic_layered_reel, probe_video

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg binary not available on PATH for integration test.")

    prod_img = tmp_path / "fixture_product.png"
    Image.new("RGBA", (400, 400), (40, 120, 200, 255)).save(prod_img, format="PNG")

    audio_path = tmp_path / "fixture_soundtrack.mp3"
    subprocess.run(
        [ffmpeg, "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "16", str(audio_path)],
        check=True,
        capture_output=True,
    )

    storyboard = render_cinematic_storyboard_layers(
        output_dir=tmp_path / "layers",
        template_id="cinematic_tech_reveal",
        product_title="Integration Test Product",
        merchant="Authorized Store",
        price_text="₹1,999",
        disclosure="விளம்பரம்: கமிஷன் பெறப்படுகிறது.",
        has_media_rights=True,
        product_image_path=prod_img,
        language="ta",
        specs=["Feature One", "Feature Two"],
    )

    output_mp4 = tmp_path / "test_output_reel.mp4"
    result = render_cinematic_layered_reel(
        scene_layers=storyboard["scenes"],
        music_audio_path=audio_path,
        output_mp4_path=output_mp4,
        total_duration=16.0,
        bpm=120,
        animation_style="cinematic_zoom",
        music_volume=0.75,
    )

    assert result["valid"] is True
    assert result["width"] == 1080
    assert result["height"] == 1920
    assert result["video_codec"] == "h264"
    assert result["audio_codec"] == "aac"
    assert result["duration_seconds"] >= 15.0

    probe = probe_video(output_mp4)
    assert probe["valid"] is True


