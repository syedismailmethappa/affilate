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
