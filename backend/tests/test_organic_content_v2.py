"""Regression tests for Organic Content V2:
- Official free-tier stock media sourcing (Pexels/Pixabay), relevance, SSRF, workspace priority, fallback
- Voiceover TTS resolution, Tamil validation, silent audio rejection, espeak-ng fallback, sidechain ducking
- Real FFmpeg/ffprobe quality validation (codec, silent audio, static frames, Tamil RAQM shaping, U+FFFD, duplicates)
- Planner V2 design styles, layout variety, conversational voiceover, pre-render score < 100
- Non-destructive /regenerate endpoint & Telegram command, media_history archiving, downloadable previews, dedupe safety
"""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import User, Workspace, WorkspaceMember
from apps.analytics.models import NotificationChannel
from apps.automation.models import AutomationJob, OrganicContentPost, OrganicNotificationDelivery
from apps.automation.organic_planner import (
    DESIGN_STYLES,
    ORGANIC_TOPIC_LIBRARY,
    TOPIC_VISUAL_METADATA,
    build_organic_post_draft,
    evaluate_organic_quality_gate,
)
from apps.automation.organic_service import (
    _send_combined_preview_notification,
    generate_organic_post,
    regenerate_organic_post,
)
from apps.commerce.intake_v4 import handle_telegram_v4_command
from apps.media_pipeline.organic_audio import (
    analyze_audio_loudness,
    build_ducked_audio_mix_cmd,
    resolve_organic_voice,
    synthesize_organic_narration,
)
from apps.media_pipeline.quality_validator import (
    detect_static_frames,
    validate_rendered_carousel_quality,
    validate_rendered_reel_quality,
)
from apps.media_pipeline.stock_media import (
    _check_resolution_and_aspect,
    _parse_retry_after,
    _safe_validate_url,
    build_scene_search_queries,
    classify_commercial_license,
    download_stock_asset,
    get_stock_provider_status,
    has_watermark_or_nonphoto_markers,
    is_cta_scene,
    license_allows_modification,
    reset_provider_runtime_state,
    resolve_scene_visuals,
    score_visual_relevance,
    summarize_provider_diagnostics,
)


def _make_workspace_with_owner(slug: str) -> tuple[Workspace, User]:
    owner = User.objects.create_user(email=f"{slug}@example.com", password="pw")
    ws = Workspace.objects.create(name=f"WS {slug}", slug=slug, owner=owner)
    WorkspaceMember.objects.create(workspace=ws, user=owner, role=WorkspaceMember.Role.OWNER)
    NotificationChannel.objects.create(
        workspace=ws,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="123456789",
        is_enabled=True,
    )
    return ws, owner


# ---------------------------------------------------------------------------
# 1. Stock Media Sourcing Tests
# ---------------------------------------------------------------------------

def test_stock_media_relevance_and_ssrf_checks():
    assert score_visual_relevance("smartphone battery charging", "Smartphone battery charging cable on desk") >= 0.5
    assert score_visual_relevance("smartphone battery charging", "Mountain snow sunset forest landscape") == 0.0
    assert _safe_validate_url("https://images.pexels.com/photos/1/photo.jpg")
    for bad_url in (
        "http://images.pexels.com/photos/1/photo.jpg",
        "https://localhost/internal.jpg",
        "https://169.254.169.254/latest/meta-data/",
        "https://www.shutterstock.com/image-photo/example.jpg",
    ):
        with pytest.raises(ValueError):
            _safe_validate_url(bad_url)


def test_stock_media_workspace_priority_and_fallback(tmp_path: Path):
    reset_provider_runtime_state()
    scenes = [
        {"heading": "Tip 1", "body": "Charge phone safely", "scene_keywords": ["smartphone", "charging"]},
        {"heading": "Tip 2", "body": "Check adapter wattage", "scene_keywords": ["usb", "charger"]},
    ]
    ws_assets = [
        {
            "asset_id": "workspace:unrelated",
            "kind": "image",
            "url": "https://example.org/sunset_mountain.jpg",
            "width": 1080,
            "height": 1920,
            "title": "mountain snow sunset",
            "tags": ["mountain", "sunset"],
            "source": "workspace_authorized",
            "license": "workspace_authorized",
            "commercial_use_allowed": True,
            "attribution": "ISMAA",
        },
        {
            "asset_id": "workspace:abc",
            "kind": "image",
            "url": "https://res.cloudinary.com/demo/image/upload/phone.jpg",
            "width": 1080,
            "height": 1920,
            "title": "smartphone charging setup",
            "tags": ["smartphone", "charging"],
            "source": "workspace_authorized",
            "license": "workspace_authorized",
            "commercial_use_allowed": True,
            "attribution": "ISMAA",
        },
    ]
    with patch("apps.media_pipeline.stock_media.download_stock_asset", return_value=tmp_path / "ws.jpg"), \
         patch.dict(
             "os.environ",
             {
                 "PEXELS_API_KEY": "",
                 "PIXABAY_API_KEY": "",
                 "WIKIMEDIA_ENABLED": "false",
                 "OPENVERSE_ENABLED": "false",
             },
             clear=False,
         ):
        res = resolve_scene_visuals(
            scenes=scenes,
            category="smartphone_tips",
            topic_key="phone_charging_habits",
            prefer_video=False,
            dest_dir=tmp_path,
            workspace_authorized_assets=ws_assets,
            download=True,
        )
    assert res["scenes"][0]["asset_id"] == "workspace:abc"
    assert res["scenes"][0]["source"] == "workspace_authorized"
    assert res["scenes"][1]["source"] == "original_illustration"
    assert res["counts"]["workspace"] == 1
    assert res["counts"]["illustration"] == 1
    assert res["provider_diagnostics"]["workspace_authorized"]["rejected_relevance"] >= 1


def test_stock_media_rejects_single_unrelated_workspace_asset(tmp_path: Path):
    reset_provider_runtime_state()
    ws_assets = [
        {
            "asset_id": "workspace:only_one",
            "kind": "image",
            "url": "https://res.cloudinary.com/demo/image/upload/cooking_soup.jpg",
            "width": 1080,
            "height": 1920,
            "title": "tomato soup bowl",
            "tags": ["soup", "food"],
            "commercial_use_allowed": True,
        }
    ]
    with patch.dict(
        "os.environ",
        {"PEXELS_API_KEY": "", "PIXABAY_API_KEY": "", "WIKIMEDIA_ENABLED": "false", "OPENVERSE_ENABLED": "false"},
        clear=False,
    ):
        res = resolve_scene_visuals(
            scenes=[{"heading": "Battery care", "scene_keywords": ["smartphone", "battery", "charging"]}],
            category="smartphone_tips",
            topic_key="phone_charging_habits",
            prefer_video=False,
            dest_dir=tmp_path,
            workspace_authorized_assets=ws_assets,
            download=False,
        )
    assert res["scenes"][0]["source"] == "original_illustration"
    assert res["counts"]["workspace"] == 0


def test_stock_media_pexels_avoids_duplicates(tmp_path: Path):
    reset_provider_runtime_state()
    pexels_payload = {
        "videos": [
            {
                "id": 101,
                "url": "https://www.pexels.com/video/101/",
                "duration": 10,
                "user": {"name": "Alice"},
                "video_files": [
                    {"width": 1080, "height": 1920, "link": "https://videos.pexels.com/v/101.mp4", "file_type": "video/mp4"}
                ],
                "tags": ["smartphone", "battery", "charging"],
            },
            {
                "id": 102,
                "url": "https://www.pexels.com/video/102/",
                "duration": 12,
                "user": {"name": "Bob"},
                "video_files": [
                    {"width": 1080, "height": 1920, "link": "https://videos.pexels.com/v/102.mp4", "file_type": "video/mp4"}
                ],
                "tags": ["smartphone", "charger", "desk"],
            },
        ]
    }
    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = pexels_payload
    with patch("apps.media_pipeline.stock_media._get_env_setting", side_effect=lambda k, d="": "free-key" if k == "PEXELS_API_KEY" else ""), \
         patch("apps.media_pipeline.stock_media.requests.get", return_value=mock_resp), \
         patch("apps.media_pipeline.stock_media.download_stock_asset", side_effect=lambda a, d, s: tmp_path / f"{s}.mp4"):
        res = resolve_scene_visuals(
            scenes=[
                {"heading": "S1", "scene_keywords": ["smartphone", "battery", "charging"]},
                {"heading": "S2", "scene_keywords": ["smartphone", "charger", "desk"]},
            ],
            category="smartphone_tips",
            topic_key="phone_charging_habits",
            prefer_video=True,
            dest_dir=tmp_path,
            used_asset_ids={"pexels_video:101"},
            download=True,
        )
    assert res["scenes"][0]["asset_id"] == "pexels_video:102"
    assert "Bob" in res["scenes"][0]["attribution"]
    assert "pexels_video:102" in res["used_asset_ids"]


def test_license_watermark_resolution_and_tamil_keyword_translation():
    ok_cc0, rank_cc0, _ = classify_commercial_license("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/")
    ok_pd, rank_pd, _ = classify_commercial_license("Public domain", "")
    ok_by, rank_by, _ = classify_commercial_license("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/")
    ok_bysa, rank_bysa, _ = classify_commercial_license("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/")
    ok_nc, _, _ = classify_commercial_license("CC BY-NC 4.0", "")
    ok_nd, _, _ = classify_commercial_license("CC BY-ND 4.0", "")
    ok_fair, _, _ = classify_commercial_license("Fair use", "")
    assert ok_cc0 and ok_pd and ok_by and ok_bysa
    assert rank_cc0 == rank_pd > rank_by > rank_bysa
    assert not ok_nc and not ok_nd and not ok_fair

    assert has_watermark_or_nonphoto_markers("Shutterstock smartphone preview") is True
    assert has_watermark_or_nonphoto_markers("Company logo vector icon") is True
    assert has_watermark_or_nonphoto_markers("Smartphone charging on wooden desk") is False

    assert _check_resolution_and_aspect(1080, 1350) == (True, "")
    assert _check_resolution_and_aspect(500, 400) == (False, "low_res")
    assert _check_resolution_and_aspect(3000, 600) == (False, "aspect")

    ta_queries = build_scene_search_queries(
        category="smartphone_tips",
        topic_key="phone_charging_habits",
        scene_heading="மொபைல் பேட்டரி சார்ஜிங்",
        scene_body="சமையலறை மற்றும் பணம் சேமிப்பு குறிப்புகள்",
    )
    joined_q = " ".join(ta_queries).lower()
    assert "smartphone" in joined_q or "battery" in joined_q
    assert not any("\u0b80" <= ch <= "\u0bff" for ch in ta_queries[0])


def test_wikimedia_commons_preference_filtering_and_openverse_fallback(tmp_path: Path):
    reset_provider_runtime_state()
    wikimedia_payload = {
        "query": {
            "pages": {
                "1": {
                    "pageid": 1,
                    "title": "File:Smartphone battery charging desk NC.jpg",
                    "imageinfo": [{
                        "url": "https://upload.wikimedia.org/nc.jpg",
                        "thumburl": "https://upload.wikimedia.org/thumb_nc.jpg",
                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:NC.jpg",
                        "width": 1600, "height": 1200, "thumbwidth": 1600, "thumbheight": 1200,
                        "mime": "image/jpeg",
                        "extmetadata": {
                            "LicenseShortName": {"value": "CC BY-NC 4.0"},
                            "Artist": {"value": "NoComm"},
                            "ImageDescription": {"value": "Smartphone battery charging desk"},
                        },
                    }],
                },
                "2": {
                    "pageid": 2,
                    "title": "File:Smartphone charging logo watermark.jpg",
                    "imageinfo": [{
                        "url": "https://upload.wikimedia.org/wm.jpg",
                        "width": 1600, "height": 1200, "mime": "image/jpeg",
                        "extmetadata": {
                            "LicenseShortName": {"value": "CC0"},
                            "Artist": {"value": "WM"},
                            "ImageDescription": {"value": "Smartphone charging watermark preview"},
                        },
                    }],
                },
                "3": {
                    "pageid": 3,
                    "title": "File:Smartphone charging lowres.jpg",
                    "imageinfo": [{
                        "url": "https://upload.wikimedia.org/small.jpg",
                        "width": 400, "height": 300, "mime": "image/jpeg",
                        "extmetadata": {
                            "LicenseShortName": {"value": "CC0"},
                            "Artist": {"value": "Small"},
                            "ImageDescription": {"value": "Smartphone battery charging"},
                        },
                    }],
                },
                "4": {
                    "pageid": 4,
                    "title": "File:Smartphone battery charging desk BY-SA.jpg",
                    "imageinfo": [{
                        "url": "https://upload.wikimedia.org/bysa.jpg",
                        "thumburl": "https://upload.wikimedia.org/thumb_bysa.jpg",
                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:BYSA.jpg",
                        "width": 1800, "height": 2400, "thumbwidth": 1600, "thumbheight": 2133,
                        "mime": "image/jpeg",
                        "extmetadata": {
                            "LicenseShortName": {"value": "CC BY-SA 4.0"},
                            "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0/"},
                            "Artist": {"value": "<b>Alice</b>"},
                            "ImageDescription": {"value": "Smartphone battery charging cable on desk"},
                        },
                    }],
                },
                "5": {
                    "pageid": 5,
                    "title": "File:Smartphone battery charging desk CC0.jpg",
                    "imageinfo": [{
                        "url": "https://upload.wikimedia.org/cc0.jpg",
                        "thumburl": "https://upload.wikimedia.org/thumb_cc0.jpg",
                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:CC0.jpg",
                        "width": 1800, "height": 2400, "thumbwidth": 1600, "thumbheight": 2133,
                        "mime": "image/jpeg",
                        "extmetadata": {
                            "LicenseShortName": {"value": "CC0 1.0"},
                            "LicenseUrl": {"value": "https://creativecommons.org/publicdomain/zero/1.0/"},
                            "Artist": {"value": "Public Creator"},
                            "ImageDescription": {"value": "Smartphone battery charging on wooden desk"},
                        },
                    }],
                },
            }
        }
    }
    openverse_payload = {
        "results": [
            {
                "id": "ov-nc",
                "title": "Kitchen blender counter",
                "url": "https://example.org/ov_nc.jpg",
                "foreign_landing_url": "https://example.org/page/ov_nc",
                "width": 1600, "height": 1200,
                "license": "by-nc", "license_version": "4.0",
                "creator": "SkipNC", "source": "flickr",
            },
            {
                "id": "ov-pd",
                "title": "Modern kitchen counter appliance",
                "url": "https://images.example.org/kitchen_counter.jpg",
                "foreign_landing_url": "https://example.org/page/ov_pd",
                "width": 1200, "height": 1600,
                "license": "pdm", "license_version": "1.0",
                "creator": "Open Creator", "source": "wikimedia",
                "attribution": "Modern kitchen counter by Open Creator (PDM)",
            },
        ]
    }

    def _fake_get(url, params=None, headers=None, timeout=15, stream=False):
        resp = MagicMock()
        resp.headers = {}
        if "api.pexels.com" in url:
            resp.status_code = 403
            resp.json.return_value = {}
            return resp
        if "pixabay.com" in url:
            resp.status_code = 429
            resp.headers = {"Retry-After": "120"}
            resp.json.return_value = {}
            return resp
        if "commons.wikimedia.org" in url:
            q = str((params or {}).get("gsrsearch") or "").lower()
            resp.status_code = 200
            if "smartphone" in q or "battery" in q:
                resp.json.return_value = wikimedia_payload
            else:
                resp.json.return_value = {"query": {"pages": {}}}
            return resp
        if "api.openverse.org" in url:
            resp.status_code = 200
            resp.json.return_value = openverse_payload
            return resp
        resp.status_code = 404
        resp.json.return_value = {}
        return resp

    with patch("apps.media_pipeline.stock_media.requests.get", side_effect=_fake_get), \
         patch.dict(
             "os.environ",
             {
                 "PEXELS_API_KEY": "paused-key",
                 "PIXABAY_API_KEY": "ratelimited-key",
                 "WIKIMEDIA_ENABLED": "true",
                 "OPENVERSE_ENABLED": "true",
                 "MEDIA_SEARCH_CACHE_DIR": str(tmp_path / "cache"),
             },
             clear=False,
         ):
        res = resolve_scene_visuals(
            scenes=[
                {"heading": "Tip 1", "scene_keywords": ["smartphone", "battery", "charging"]},
                {"heading": "Tip 2", "scene_keywords": ["modern", "kitchen", "counter"]},
            ],
            category="smartphone_tips",
            topic_key="phone_charging_habits",
            prefer_video=False,
            dest_dir=tmp_path,
            download=False,
        )
    # Scene 1 picks CC0 over CC BY-SA from Wikimedia Commons after Pexels 403 & Pixabay 429
    assert res["scenes"][0]["source"] == "wikimedia_commons"
    assert res["scenes"][0]["asset_id"] == "wikimedia:5"
    assert "CC0" in res["scenes"][0]["license"]
    assert res["scenes"][0]["source_page_url"].startswith("https://commons.wikimedia.org/")
    # Scene 2 falls back seamlessly to Openverse PDM when Wikimedia returns empty
    assert res["scenes"][1]["source"] == "openverse"
    assert res["scenes"][1]["asset_id"] == "openverse:ov-pd"
    assert res["scenes"][1]["creator"] == "Open Creator"
    diag = res["provider_diagnostics"]
    assert diag["pexels"]["last_status"] == 403
    assert diag["pixabay"]["rate_limited"] is True
    assert diag["wikimedia_commons"]["rejected_license"] >= 1
    assert diag["wikimedia_commons"]["rejected_watermark"] >= 1
    assert diag["wikimedia_commons"]["rejected_low_res"] >= 1
    assert diag["openverse"]["rejected_license"] >= 1

    # Second identical lookup must hit cache for Wikimedia Commons
    with patch("apps.media_pipeline.stock_media.requests.get", side_effect=_fake_get), \
         patch.dict(
             "os.environ",
             {
                 "PEXELS_API_KEY": "",
                 "PIXABAY_API_KEY": "",
                 "WIKIMEDIA_ENABLED": "true",
                 "OPENVERSE_ENABLED": "true",
                 "MEDIA_SEARCH_CACHE_DIR": str(tmp_path / "cache"),
             },
             clear=False,
         ):
        res_cached = resolve_scene_visuals(
            scenes=[{"heading": "Tip 1", "scene_keywords": ["smartphone", "battery", "charging"]}],
            category="smartphone_tips",
            topic_key="phone_charging_habits",
            prefer_video=False,
            dest_dir=tmp_path,
            download=False,
        )
    assert res_cached["provider_diagnostics"]["wikimedia_commons"]["cache_hits"] >= 1


# ---------------------------------------------------------------------------
# 2. Voiceover, Audio Ducking & Loudness Tests
# ---------------------------------------------------------------------------

def test_organic_audio_voice_and_ducking_cmd(tmp_path: Path):
    assert resolve_organic_voice("ta") == "ta-IN-PallaviNeural"
    assert resolve_organic_voice("en") == "en-IN-NeerjaNeural"
    cmd = build_ducked_audio_mix_cmd(
        ffmpeg_bin="ffmpeg",
        narration_path=tmp_path / "narr.mp3",
        music_path=tmp_path / "bgm.wav",
        output_path=tmp_path / "out.m4a",
        total_duration=20.0,
    )
    joined = " ".join(cmd)
    assert "sidechaincompress" in joined
    assert "alimiter" in joined
    assert "-c:a aac" in joined


def test_organic_audio_espeak_fallback(tmp_path: Path):
    out_file = tmp_path / "narr.wav"
    with patch("apps.media_pipeline.organic_audio.ensure_voice_matches_language", return_value="en-IN-NeerjaNeural"), \
         patch("apps.media_pipeline.organic_audio._run_edge_tts", new=AsyncMock(side_effect=RuntimeError("network blocked"))), \
         patch("apps.media_pipeline.organic_audio._run_espeak_fallback", side_effect=lambda t, l, p: p.write_bytes(b"WAV")), \
         patch("apps.media_pipeline.organic_audio.analyze_audio_loudness", return_value={"ok": True, "is_silent": False, "duration_seconds": 16.5, "mean_volume_db": -18.0, "max_volume_db": -3.0}):
        res = synthesize_organic_narration(
            script="Here are three quick tips to extend your smartphone battery life.",
            language="en",
            output_path=out_file,
            provider="auto",
        )
    assert res["provider"] == "espeak-ng"
    assert res["mean_volume_db"] == -18.0


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg not installed")
def test_ffmpeg_real_loudness_and_static_frame_detection(tmp_path: Path):
    silent_mp4 = tmp_path / "silent.mp4"
    audible_mp4 = tmp_path / "audible.mp4"
    moving_mp4 = tmp_path / "moving.mp4"

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=320x568:d=2:r=10",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(silent_mp4),
        ],
        check=True, capture_output=True,
    )
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=size=320x568:rate=10:duration=2",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(audible_mp4),
        ],
        check=True, capture_output=True,
    )
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=size=320x568:rate=10:duration=2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            str(moving_mp4),
        ],
        check=True, capture_output=True,
    )

    silent_stats = analyze_audio_loudness(silent_mp4)
    assert silent_stats["ok"] is False
    assert silent_stats["is_silent"] is True

    audible_stats = analyze_audio_loudness(audible_mp4)
    assert audible_stats["ok"] is True
    assert audible_stats["is_silent"] is False

    static_stats = detect_static_frames(silent_mp4, sample_fps=4.0)
    assert static_stats["static_ratio"] >= 0.8

    moving_stats = detect_static_frames(moving_mp4, sample_fps=4.0)
    assert moving_stats["static_ratio"] < 0.5


# ---------------------------------------------------------------------------
# 3. Real Quality Validator Tests
# ---------------------------------------------------------------------------

def test_quality_validator_rejects_bad_tamil_shaping_and_never_auto_100(tmp_path: Path):
    from PIL import Image, ImageDraw

    slide_path = tmp_path / "slide_01.jpg"
    img = Image.new("RGB", (1080, 1350), (30, 60, 110))
    draw = ImageDraw.Draw(img)
    for y in range(0, 1350, 90):
        for x in range(0, 1080, 90):
            if ((x // 90) + (y // 90)) % 2 == 0:
                draw.rectangle((x, y, x + 89, y + 89), fill=(235, 175, 75))
            else:
                draw.rectangle((x, y, x + 89, y + 89), fill=(25, 45, 95))
    img.save(slide_path, format="JPEG", quality=92)
    slides = [{"path": str(slide_path), "width": 1080, "height": 1350, "bytes": slide_path.stat().st_size, "layout": "cover_hero_photo", "clipping_warnings": []}]
    visuals_fb = {
        "counts": {"total": 1, "stock": 1, "workspace": 0, "illustration": 0},
        "used_asset_ids": ["pexels:photo:1"],
        "attributions": [{"asset_id": "pexels:photo:1", "commercial_use_allowed": True, "license": "Pexels License", "relevance_score": 0.85}],
        "scenes": [{"source": "pexels", "commercial_use_allowed": True}],
    }
    res_ta = validate_rendered_carousel_quality(
        slides,
        language="ta",
        visual_meta=visuals_fb,
        raqm_enabled=False,
        combined_text="மொபைல் பேட்டரி டிப்ஸ்",
        require_full_bleed=True,
    )
    assert res_ta["passed"] is False
    assert any("raqm" in e.lower() for e in res_ta["errors"])

    visuals_illust = {
        "counts": {"total": 1, "stock": 0, "workspace": 0, "illustration": 1},
        "used_asset_ids": [],
        "attributions": [],
        "scenes": [{"source": "original_illustration", "commercial_use_allowed": True}],
    }
    res_missing_real = validate_rendered_carousel_quality(
        slides,
        language="en",
        visual_meta=visuals_illust,
        raqm_enabled=True,
        combined_text="Smartphone battery tips",
        require_full_bleed=True,
    )
    assert res_missing_real["passed"] is False
    assert any("missing authorized real photography" in e.lower() for e in res_missing_real["errors"])

    # Reject text-only slide, duplicate photos, unrelated photos, and stretched images
    dup_slides = [
        {"path": str(slide_path), "width": 1080, "height": 1350, "layout": "magazine_cover_bleed", "has_photo": False, "headline": "Too many words in this very long slide headline right now", "headline_word_count": 11, "crop_meta": {"stretched": True, "ar_drift": 0.12}, "bytes": 25000},
        {"path": str(slide_path), "width": 1080, "height": 1350, "layout": "magazine_bottom_editorial", "has_photo": True, "headline": "Keep phone cool daily", "headline_word_count": 4, "bytes": 25000},
    ]
    dup_visuals = {
        "counts": {"total": 2, "stock": 2, "workspace": 0, "illustration": 0},
        "attributions": [
            {"asset_id": "pexels:photo:9", "commercial_use_allowed": True, "license": "Pexels License", "relevance_score": 0.1},
            {"asset_id": "pexels:photo:9", "commercial_use_allowed": True, "license": "Pexels License", "relevance_score": 0.8},
        ],
    }
    res_strict = validate_rendered_carousel_quality(
        dup_slides,
        language="en",
        visual_meta=dup_visuals,
        raqm_enabled=True,
        combined_text="Short slide test",
        require_full_bleed=True,
    )
    assert res_strict["passed"] is False
    joined_err = " ".join(res_strict["errors"]).lower()
    assert "text-only" in joined_err
    assert "stretched" in joined_err
    assert "unrelated" in joined_err
    assert "duplicate" in joined_err
    assert any("exceeds 8 words" in w for w in res_strict["warnings"])


def test_quality_validator_rejects_silent_static_or_stretched_reel(tmp_path: Path):
    fake_mp4 = tmp_path / "reel.mp4"
    fake_mp4.write_bytes(b"mp4")
    with patch("apps.media_pipeline.quality_validator.probe_video_streams", return_value={
        "ok": True, "width": 1080, "height": 1920, "video_codec": "h264", "pix_fmt": "yuv420p",
        "sar": "2:1", "sar_ratio": 2.0, "fps": 30.0, "duration_seconds": 20.0,
        "audio_codec": "aac", "has_audio": True,
    }), patch("apps.media_pipeline.quality_validator.analyze_audio_loudness", return_value={
        "ok": False, "is_silent": True, "mean_volume_db": -91.0, "max_volume_db": -91.0,
    }), patch("apps.media_pipeline.quality_validator.detect_static_frames", return_value={
        "ok": False, "samples": 20, "static_frames": 19, "static_ratio": 0.95, "avg_motion": 0.02,
        "error": "Excessive static frames detected (95% static, avg_motion=0.02).",
    }), patch("apps.media_pipeline.quality_validator.detect_borders_and_blank_frames", return_value={
        "ok": False, "has_borders": True, "is_blank": True,
        "error": "Empty borders or letterboxing detected (horizontal_loss=0%, vertical_loss=24%).",
    }):
        q = validate_rendered_reel_quality(
            fake_mp4,
            language="en",
            visual_meta={"counts": {"total": 4, "stock": 0, "workspace": 0, "illustration": 4}, "used_asset_ids": [], "scenes": []},
            raqm_enabled=True,
            script_text="Sample reel narration text here.",
            require_full_bleed=True,
        )
    assert q["passed"] is False
    joined_err = " ".join(q["errors"]).lower()
    assert "stretched" in joined_err
    assert "silent" in joined_err
    assert "static" in joined_err
    assert "letterboxing" in joined_err
    assert "missing authorized real-world footage" in joined_err


# ---------------------------------------------------------------------------
# 4. Planner V2 Metadata & Style Rotation Tests
# ---------------------------------------------------------------------------

def test_planner_v2_covers_all_topics_and_rotates_styles():
    assert len(DESIGN_STYLES) >= 6
    for topic in ORGANIC_TOPIC_LIBRARY:
        meta = TOPIC_VISUAL_METADATA.get(topic["topic_key"])
        assert meta is not None, f"Missing visual metadata for {topic['topic_key']}"
        assert meta.get("diagram_type")
        assert len(meta.get("scene_keywords") or []) >= 2
        assert len(meta.get("comparison_pair") or ()) == 2

    d1 = build_organic_post_draft(topic=ORGANIC_TOPIC_LIBRARY[0], language="en", content_format="carousel", variation_index=0)
    d2 = build_organic_post_draft(topic=ORGANIC_TOPIC_LIBRARY[0], language="en", content_format="carousel", variation_index=1)
    assert d1["design_style"] != d2["design_style"]
    assert len({s["layout"] for s in d1["script_slides"]}) >= 3
    assert all(s.get("voiceover_text") for s in d1["script_slides"])
    assert all(len(s["heading"].split()) <= 8 for s in d1["script_slides"])
    assert all("magazine_" in s["layout"] for s in d1["script_slides"])
    assert d1["quality_score"] < 100

    gate = evaluate_organic_quality_gate(d1, require_media=False)
    assert gate["score"] < 100


# ---------------------------------------------------------------------------
# 5. /regenerate, Media History, Downloadable Previews & Dedupe Safety Tests
# ---------------------------------------------------------------------------

@pytest.mark.django_db
@override_settings(DRY_RUN=True, ALLOW_LIVE_PUBLISHING=False, STRICT_FREE_MODE=True, MONTHLY_PAID_API_BUDGET_INR=0)
def test_regenerate_archives_media_preserves_notifications_and_sends_new_preview():
    ws, owner = _make_workspace_with_owner("regen-v2")
    created = generate_organic_post(ws, content_format="reel", language="en", enqueue_render=False)
    post: OrganicContentPost = created["post"]
    old_url = "https://res.cloudinary.com/demo/video/upload/old_v1.mp4"
    post.media_urls = [old_url]
    post.media_format = "mp4"
    post.media_width = 1080
    post.media_height = 1920
    post.duration_seconds = 18.0
    post.status = OrganicContentPost.Status.READY
    post.diagnostics = {"notifications": {"render_started": "2027-01-01T00:00:00+00:00"}}
    post.save()

    with patch("apps.automation.organic_service.send_workspace_telegram_video", return_value=True) as mock_vid:
        first_alert = _send_combined_preview_notification(ws, post)
        dup_alert = _send_combined_preview_notification(ws, post)
        assert first_alert["delivered"] is True
        assert dup_alert["suppressed"] is True
        assert mock_vid.call_count == 1

    # Viewer cannot regenerate
    viewer = User.objects.create_user(email="viewer-regen@example.com", password="pw")
    WorkspaceMember.objects.create(workspace=ws, user=viewer, role=WorkspaceMember.Role.VIEWER)
    res_denied = handle_telegram_v4_command("123456789", f"/regenerate {str(post.id)[:8]}", actor_user=viewer)
    assert res_denied["ok"] is False
    assert "Insufficient role" in res_denied["reply"]

    # Editor/owner regenerates via Telegram command
    res_regen = handle_telegram_v4_command("123456789", f"/regenerate {str(post.id)[:8]}", actor_user=owner)
    assert res_regen["ok"] is True
    job = AutomationJob.objects.get(id=res_regen["render_job_id"])
    assert job.payload["renderer_version"] == "organic-v2"
    assert job.payload["regenerate"] is True

    post.refresh_from_db()
    assert post.diagnostics["notifications"]["render_started"]
    assert post.diagnostics["notifications"]["render_completed_preview"]
    assert post.diagnostics["media_history"][0]["media_urls"] == [old_url]

    # When new media renders, dedupe ledger allows exactly ONE fresh preview for the new generation.
    new_url = "https://res.cloudinary.com/demo/video/upload/new_v2.mp4"
    post.media_urls = [new_url]
    post.status = OrganicContentPost.Status.READY
    post.save()

    with patch("apps.automation.organic_service.send_workspace_telegram_video", return_value=True) as mock_vid2:
        alert_new = _send_combined_preview_notification(ws, post)
        alert_new_dup = _send_combined_preview_notification(ws, post)
        assert alert_new["delivered"] is True
        assert alert_new_dup["suppressed"] is True
        assert mock_vid2.call_count == 1
        assert OrganicNotificationDelivery.objects.filter(organic_post=post, event_type="render_completed_preview").count() == 2


@pytest.mark.django_db
@override_settings(DRY_RUN=True, ALLOW_LIVE_PUBLISHING=False)
def test_regenerate_api_endpoint_and_live_guard():
    ws, owner = _make_workspace_with_owner("regen-api")
    created = generate_organic_post(ws, content_format="carousel", language="en", enqueue_render=False)
    post: OrganicContentPost = created["post"]
    post.media_urls = ["https://res.cloudinary.com/demo/image/upload/s1.jpg"]
    post.media_format = "jpeg"
    post.status = OrganicContentPost.Status.READY
    post.save()

    client = APIClient()
    client.force_authenticate(user=owner)
    resp = client.post(f"/api/v1/automation/organic/posts/{post.id}/regenerate/?workspace={ws.id}")
    assert resp.status_code == 202
    assert resp.data["archived_versions"] == 1

    # Already live-published post must be rejected.
    post.status = OrganicContentPost.Status.PUBLISHED
    post.platform_post_id = "ig_12345"
    post.save()
    blocked = regenerate_organic_post(ws, str(post.id))
    assert blocked["ok"] is False


@pytest.mark.django_db
@override_settings(DRY_RUN=True, ALLOW_LIVE_PUBLISHING=False, STRICT_FREE_MODE=True, MONTHLY_PAID_API_BUDGET_INR=0)
def test_regenerate_failed_job_and_preview_attribution_line():
    ws, owner = _make_workspace_with_owner("regen-failed")
    created = generate_organic_post(ws, content_format="reel", language="ta", enqueue_render=False)
    post: OrganicContentPost = created["post"]
    post.status = OrganicContentPost.Status.FAILED
    post.media_urls = []
    post.last_error = "Missing authorized real visual assets"
    post.retry_count = 3
    post.diagnostics = {"notifications": {"render_started": "2027-01-01T00:00:00+00:00"}}
    post.save()

    res = handle_telegram_v4_command("123456789", f"/regenerate {str(post.id)[:8]}", actor_user=owner)
    assert res["ok"] is True
    job = AutomationJob.objects.get(id=res["render_job_id"])
    assert job.payload["renderer_version"] == "organic-v2"
    assert job.payload["regenerate"] is True

    post.refresh_from_db()
    assert post.status == OrganicContentPost.Status.PREVIEW
    assert post.last_error == ""
    assert post.retry_count == 0
    assert post.diagnostics["notifications"]["render_started"]

    post.media_urls = ["https://res.cloudinary.com/demo/video/upload/ta_v2.mp4"]
    post.media_format = "mp4"
    post.status = OrganicContentPost.Status.READY
    post.diagnostics["v2_media"] = {
        "counts": {"stock": 2, "workspace": 0, "illustration": 0},
        "attributions": [
            {"source": "wikimedia_commons", "creator": "Public Creator", "license": "CC0 1.0"},
            {"source": "openverse", "creator": "Open Creator", "license": "CC BY 4.0"},
        ],
    }
    post.save()

    with patch("apps.automation.organic_service.send_workspace_telegram_video", return_value=True) as mock_vid:
        sent = _send_combined_preview_notification(ws, post)
        assert sent["delivered"] is True
        caption = mock_vid.call_args.kwargs.get("caption")
        if caption is None and len(mock_vid.call_args.args) >= 3:
            caption = mock_vid.call_args.args[2]
        caption = caption or ""
        assert "Credit:" in caption
        assert "Wikimedia Commons" in caption
        assert "Openverse" in caption


def test_pexels_download_failure_falls_through_to_wikimedia_commons(tmp_path: Path):
    reset_provider_runtime_state()
    pexels_payload = {
        "videos": [
            {
                "id": 999,
                "url": "https://www.pexels.com/video/999/",
                "duration": 10,
                "user": {"name": "DeadLink"},
                "video_files": [
                    {"width": 1080, "height": 1920, "link": "https://videos.pexels.com/v/999.mp4", "file_type": "video/mp4"}
                ],
                "tags": ["smartphone", "battery", "charging"],
            }
        ]
    }
    wiki_payload = {
        "query": {
            "pages": {
                "42": {
                    "pageid": 42,
                    "title": "File:Smartphone charging cable desk.jpg",
                    "imageinfo": [
                        {
                            "url": "https://upload.wikimedia.org/wikipedia/commons/a/ab/Phone_charge.jpg",
                            "thumburl": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Phone_charge.jpg/1600px-Phone_charge.jpg",
                            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Smartphone_charging_cable_desk.jpg",
                            "width": 1600,
                            "height": 2000,
                            "thumbwidth": 1600,
                            "thumbheight": 2000,
                            "mime": "image/jpeg",
                            "extmetadata": {
                                "LicenseShortName": {"value": "CC0"},
                                "LicenseUrl": {"value": "https://creativecommons.org/publicdomain/zero/1.0/"},
                                "Artist": {"value": "Public Photographer"},
                                "ImageDescription": {"value": "Smartphone battery charging cable on desk"},
                            },
                        }
                    ],
                }
            }
        }
    }

    def _fake_get(url, **kwargs):
        resp = MagicMock(status_code=200)
        if "api.pexels.com" in url:
            resp.json.return_value = pexels_payload
        elif "commons.wikimedia.org" in url:
            resp.json.return_value = wiki_payload
        else:
            resp.json.return_value = {"results": []}
        return resp

    def _fake_download(cand, dest_dir, stem):
        if cand.get("source") == "pexels":
            return None
        p = dest_dir / f"{stem}.jpg"
        p.write_bytes(b"fakejpeg")
        return p

    with patch("apps.media_pipeline.stock_media._get_env_setting", side_effect=lambda k, d="": (
        "super-secret-key" if k == "PEXELS_API_KEY"
        else str(tmp_path / "cache") if k == "MEDIA_SEARCH_CACHE_DIR"
        else d
    )), \
         patch("apps.media_pipeline.stock_media.requests.get", side_effect=_fake_get), \
         patch("apps.media_pipeline.stock_media.download_stock_asset", side_effect=_fake_download):
        res = resolve_scene_visuals(
            scenes=[{"heading": "Tip", "scene_keywords": ["smartphone", "battery", "charging"]}],
            category="smartphone_tips",
            topic_key="phone_charging_fallthrough",
            prefer_video=True,
            dest_dir=tmp_path,
            download=True,
        )

    assert res["scenes"][0]["source"] == "wikimedia_commons"
    assert res["counts"]["wikimedia_commons"] == 1
    assert res["provider_diagnostics"]["pexels"]["download_failed"] >= 1
    summary = summarize_provider_diagnostics(res["provider_diagnostics"])
    assert "wikimedia_commons:" in summary
    assert "dl_fail=" in summary
    assert "super-secret-key" not in summary


def test_cta_uses_topic_keywords_and_prefers_unused_photo(tmp_path: Path):
    reset_provider_runtime_state()
    scenes = [
        {"kind": "cover", "heading": "Smartphone Battery Care", "scene_keywords": ["smartphone charging desk"]},
        {"kind": "cta", "heading": "Follow ISMAA", "body": "Save & follow @ismaa_products24l7 for daily tips.", "scene_keywords": ["Follow ISMAA"]},
    ]
    assert is_cta_scene(scenes[0]) is False
    assert is_cta_scene(scenes[1]) is True

    cta_queries = build_scene_search_queries(
        category="smartphone_tips",
        topic_key="phone_battery_care_basics",
        scene_heading="Follow ISMAA",
        scene_body="Save & follow @ismaa_products24l7",
        scene_keywords=["Follow ISMAA"],
        is_cta=True,
        topic_keywords=["smartphone charging desk"],
    )
    assert cta_queries[0] == "smartphone charging desk"
    assert all("follow ismaa" not in q.lower() for q in cta_queries)

    ws_assets = [
        {
            "asset_id": "ws:phone_1",
            "kind": "image",
            "url": "https://res.cloudinary.com/demo/image/upload/phone_1.jpg",
            "width": 1200,
            "height": 1500,
            "title": "smartphone charging desk setup",
            "tags": ["smartphone", "charging", "desk"],
            "commercial_use_allowed": True,
            "license": "Workspace Authorized Commercial Media",
        },
        {
            "asset_id": "ws:phone_2",
            "kind": "image",
            "url": "https://res.cloudinary.com/demo/image/upload/phone_2.jpg",
            "width": 1200,
            "height": 1500,
            "title": "smartphone battery charging cable",
            "tags": ["smartphone", "battery", "charging", "desk"],
            "commercial_use_allowed": True,
            "license": "Workspace Authorized Commercial Media",
        },
    ]

    def _dl(cand, dest, stem):
        p = dest / f"{stem}.jpg"
        p.write_bytes(b"img")
        return p

    with patch.dict(
        "os.environ",
        {"PEXELS_API_KEY": "", "PIXABAY_API_KEY": "", "WIKIMEDIA_ENABLED": "false", "OPENVERSE_ENABLED": "false"},
        clear=False,
    ), patch("apps.media_pipeline.stock_media.download_stock_asset", side_effect=_dl):
        res = resolve_scene_visuals(
            scenes=scenes,
            category="smartphone_tips",
            topic_key="phone_battery_care_basics",
            prefer_video=False,
            dest_dir=tmp_path,
            workspace_authorized_assets=ws_assets,
            download=True,
        )

    assert res["scenes"][0]["asset_id"] == "ws:phone_1"
    assert res["scenes"][1]["asset_id"] == "ws:phone_2"
    assert res["scenes"][1]["is_cta"] is True
    assert res["scenes"][1]["reused_for_cta"] is False
    assert res["scenes"][1]["crop_variant"] == "cta_alternate"
    assert res["counts"]["cta_reused"] == 0


def test_cta_fallback_reuses_modifiable_photo_preserves_retries_and_validates(tmp_path: Path):
    reset_provider_runtime_state()
    scenes = [
        {"kind": "cover", "heading": "Protect Phone Battery", "scene_keywords": ["smartphone charging desk"]},
        {"kind": "tip", "heading": "Avoid Overheating", "scene_keywords": ["smartphone battery heat"]},
        {"kind": "tip", "heading": "Lower Brightness", "scene_keywords": ["smartphone screen brightness"]},
        {"kind": "tip", "heading": "Use Certified Adapter", "scene_keywords": ["usb charging adapter"]},
        {"kind": "tip", "heading": "Unplug Overnight", "scene_keywords": ["smartphone nightstand charging"]},
        {"kind": "cta", "heading": "Follow ISMAA", "body": "Save & follow for daily guides.", "scene_keywords": ["Follow ISMAA"]},
    ]
    ws_assets = [
        {
            "asset_id": f"ws:p{i}",
            "kind": "image",
            "url": f"https://res.cloudinary.com/demo/image/upload/p{i}.jpg",
            "width": 1200,
            "height": 1500,
            "title": "smartphone battery charging desk adapter brightness nightstand heat usb screen",
            "tags": ["smartphone", "battery", "charging", "desk", "adapter", "usb", "brightness", "nightstand", "heat", "screen"],
            "commercial_use_allowed": True,
            "license": "CC0 1.0",
            "attribution": f"Creator {i}",
        }
        for i in range(1, 6)
    ]
    dl_calls: list[str] = []

    def _dl(cand, dest, stem):
        dl_calls.append(str(cand["asset_id"]))
        p = dest / f"{stem}.jpg"
        p.write_bytes(b"imgbytes")
        return p

    with patch.dict(
        "os.environ",
        {"PEXELS_API_KEY": "", "PIXABAY_API_KEY": "", "WIKIMEDIA_ENABLED": "false", "OPENVERSE_ENABLED": "false"},
        clear=False,
    ), patch("apps.media_pipeline.stock_media.download_stock_asset", side_effect=_dl):
        res = resolve_scene_visuals(
            scenes=scenes,
            category="smartphone_tips",
            topic_key="phone_battery_care_basics",
            prefer_video=False,
            dest_dir=tmp_path / "run1",
            workspace_authorized_assets=ws_assets,
            download=True,
        )

    assert len(res["scenes"]) == 6
    assert res["counts"]["illustration"] == 0
    assert res["counts"]["cta_reused"] == 1
    cta_scene = res["scenes"][5]
    assert cta_scene["reused_for_cta"] is True
    assert cta_scene["reused_from_scene_index"] == 1
    assert cta_scene["asset_id"] == "ws:p1"
    assert cta_scene["crop_variant"] == "cta_alternate"
    assert cta_scene["modification_allowed"] is True
    assert Path(cta_scene["local_path"]).exists()
    assert len(res["scene_selections"]) == 5

    # Retry preserves slides 1-5 via saved_scene_selections
    with patch.dict(
        "os.environ",
        {"PEXELS_API_KEY": "", "PIXABAY_API_KEY": "", "WIKIMEDIA_ENABLED": "false", "OPENVERSE_ENABLED": "false"},
        clear=False,
    ), patch("apps.media_pipeline.stock_media.download_stock_asset", side_effect=_dl):
        retry_res = resolve_scene_visuals(
            scenes=scenes,
            category="smartphone_tips",
            topic_key="phone_battery_care_basics",
            prefer_video=False,
            dest_dir=tmp_path / "run2",
            workspace_authorized_assets=[],
            saved_scene_selections=res["scene_selections"],
            download=True,
        )

    assert [s["asset_id"] for s in retry_res["scenes"][:5]] == [f"ws:p{i}" for i in range(1, 6)]
    assert all(s["preserved_from_retry"] is True for s in retry_res["scenes"][:5])
    assert retry_res["scenes"][5]["reused_for_cta"] is True
    assert retry_res["scenes"][5]["asset_id"] == "ws:p1"

    # Carousel validator accepts valid CTA reuse with warning, rejects non-CTA duplicate & ND reuse
    assert license_allows_modification("CC0 1.0", "", commercial_use_allowed=True) is True
    assert license_allows_modification("CC BY-ND 4.0", "", commercial_use_allowed=True) is False
    dummy_jpg = tmp_path / "slide.jpg"
    dummy_jpg.write_bytes(b"\x00" * 25000)
    slide_results = [
        {"path": str(dummy_jpg), "format": "jpeg", "width": 1080, "height": 1350, "bytes": 25000, "layout": f"magazine_layout_{i % 3}", "has_photo": True, "headline": "Keep battery healthy daily", "headline_word_count": 4}
        for i in range(6)
    ]
    with patch("apps.media_pipeline.quality_validator.analyze_full_bleed_image", return_value={"ok": True, "has_borders": False, "is_blank": False, "error": ""}):
        q_ok = validate_rendered_carousel_quality(
            slide_results,
            language="en",
            visual_meta=res,
            raqm_enabled=True,
            combined_text="Protect smartphone battery daily",
            require_full_bleed=True,
        )
        assert q_ok["passed"] is True, q_ok["errors"]
        assert any("reused authorized carousel photo" in w.lower() for w in q_ok["warnings"])

        bad_meta = {
            **res,
            "attributions": [
                {**a, "modification_allowed": False} if a.get("reused_for_cta") else a
                for a in res["attributions"]
            ],
        }
        q_nd = validate_rendered_carousel_quality(
            slide_results,
            language="en",
            visual_meta=bad_meta,
            raqm_enabled=True,
            combined_text="Protect smartphone battery daily",
            require_full_bleed=True,
        )
        assert q_nd["passed"] is False
        assert any("does not permit modification" in e.lower() for e in q_nd["errors"])

        dup_non_cta = {
            **res,
            "attributions": [
                {**a, "reused_for_cta": False} if a.get("reused_for_cta") else a
                for a in res["attributions"]
            ],
        }
        q_dup = validate_rendered_carousel_quality(
            slide_results,
            language="en",
            visual_meta=dup_non_cta,
            raqm_enabled=True,
            combined_text="Protect smartphone battery daily",
            require_full_bleed=True,
        )
        assert q_dup["passed"] is False
        assert any("duplicate" in e.lower() for e in q_dup["errors"])

    # Reel validator applies the exact same closing CTA reuse rule
    fake_mp4 = tmp_path / "reel.mp4"
    fake_mp4.write_bytes(b"mp4")
    with patch("apps.media_pipeline.quality_validator.probe_video_streams", return_value={
        "ok": True, "width": 1080, "height": 1920, "video_codec": "h264", "pix_fmt": "yuv420p",
        "sar": "1:1", "sar_ratio": 1.0, "fps": 30.0, "duration_seconds": 20.0,
        "audio_codec": "aac", "has_audio": True,
    }), patch("apps.media_pipeline.quality_validator.analyze_audio_loudness", return_value={
        "ok": True, "is_silent": False, "mean_volume_db": -16.0, "max_volume_db": -2.0,
    }), patch("apps.media_pipeline.quality_validator.detect_static_frames", return_value={
        "ok": True, "samples": 20, "static_frames": 1, "static_ratio": 0.05, "avg_motion": 0.5, "error": "",
    }), patch("apps.media_pipeline.quality_validator.detect_borders_and_blank_frames", return_value={
        "ok": True, "has_borders": False, "is_blank": False, "error": "",
    }):
        q_reel = validate_rendered_reel_quality(
            fake_mp4,
            language="en",
            visual_meta=res,
            raqm_enabled=True,
            script_text="Protect smartphone battery daily.",
            require_full_bleed=True,
            layout_variety_count=3,
        )
    assert q_reel["passed"] is True, q_reel["errors"]
    assert any("reused authorized reel photo" in w.lower() for w in q_reel["warnings"])


def test_cta_fallback_never_reuses_non_modifiable_nd_photo(tmp_path: Path):
    reset_provider_runtime_state()
    nd_scenes = [
        {"kind": "cover", "heading": "Smartphone Care", "scene_keywords": ["smartphone charging desk"]},
        {"kind": "cta", "heading": "Follow ISMAA", "scene_keywords": ["Follow ISMAA"]},
    ]
    nd_saved = [
        {
            "scene_index": 1,
            "asset_id": "test:nd1",
            "source": "openverse",
            "kind": "image",
            "url": "https://images.example.org/nd1.jpg",
            "width": 1200,
            "height": 1500,
            "relevance_score": 0.9,
            "license_rank": 1,
            "license": "CC BY-ND 4.0",
            "license_url": "https://creativecommons.org/licenses/by-nd/4.0/",
            "commercial_use_allowed": True,
            "modification_allowed": False,
        }
    ]

    def _dl(cand, dest, stem):
        p = dest / f"{stem}.jpg"
        p.write_bytes(b"imgbytes")
        return p

    with patch.dict(
        "os.environ",
        {"PEXELS_API_KEY": "", "PIXABAY_API_KEY": "", "WIKIMEDIA_ENABLED": "false", "OPENVERSE_ENABLED": "false"},
        clear=False,
    ), patch("apps.media_pipeline.stock_media.download_stock_asset", side_effect=_dl):
        r_nd = resolve_scene_visuals(
            scenes=nd_scenes,
            category="smartphone_tips",
            topic_key="nd_test",
            prefer_video=False,
            dest_dir=tmp_path,
            saved_scene_selections=nd_saved,
            download=True,
        )

    assert r_nd["scenes"][1]["reused_for_cta"] is False
    assert r_nd["scenes"][1]["source"] == "original_illustration"


def test_download_respects_retry_after_backoff_and_caches_authorized_media(tmp_path: Path):
    reset_provider_runtime_state()
    assert _parse_retry_after("3") == 3.0
    assert _parse_retry_after("invalid-date") == 0.0

    captured_headers: list[dict[str, str]] = []
    calls = {"count": 0}
    sample_url = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Test_battery.jpg"

    class _FakeResp:
        def __init__(self, status_code: int, headers: dict[str, str], body: bytes):
            self.status_code = status_code
            self.headers = headers
            self.url = sample_url
            self._body = body

        def iter_content(self, chunk_size: int = 65536):
            if self._body:
                yield self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_get(url, headers=None, **kwargs):
        captured_headers.append(dict(headers or {}))
        calls["count"] += 1
        if calls["count"] == 1:
            return _FakeResp(429, {"Retry-After": "0.1"}, b"")
        return _FakeResp(200, {"Content-Type": "image/jpeg"}, b"\xff\xd8\xff\xe0" + b"x" * 1024)

    asset = {
        "asset_id": "wikimedia:101",
        "kind": "image",
        "source": "wikimedia_commons",
        "url": sample_url,
        "license": "CC0 1.0",
        "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
        "commercial_use_allowed": True,
    }

    cache_dir = tmp_path / "cache"
    with patch.dict(
        "os.environ",
        {"MEDIA_SEARCH_CACHE_DIR": str(cache_dir), "WIKIMEDIA_DOWNLOAD_MIN_INTERVAL_SECONDS": "0.2"},
        clear=False,
    ), patch("apps.media_pipeline.stock_media.requests.get", side_effect=_fake_get), \
         patch("apps.media_pipeline.stock_media.time.sleep") as mock_sleep:
        out1 = download_stock_asset(asset, tmp_path / "run1", "slide_01")
        assert out1 is not None and out1.exists()
        assert calls["count"] == 2
        assert mock_sleep.called
        assert any("AffiliatePilotAI/2.0" in h.get("User-Agent", "") for h in captured_headers)

        # Worker retry serves the authorized cached photo with zero additional HTTP calls
        out2 = download_stock_asset(asset, tmp_path / "run2", "slide_01_retry")
        assert out2 is not None and out2.exists()
        assert calls["count"] == 2

        # Non-cacheable asset never reads or stores cached copy even with same URL
        no_cache_asset = {**asset, "cache_allowed": False}
        out3 = download_stock_asset(no_cache_asset, tmp_path / "run3", "slide_01_nocache")
        assert out3 is not None and out3.exists()
        assert calls["count"] == 3


def test_download_host_cooldown_stops_repeated_429s_and_recovers_cta_slide(tmp_path: Path):
    reset_provider_runtime_state()
    scenes = [
        {"kind": "cover", "heading": "Protect Phone Battery", "scene_keywords": ["smartphone charging desk"]},
        {"kind": "tip", "heading": "Avoid Overheating", "scene_keywords": ["smartphone battery heat"]},
        {"kind": "tip", "heading": "Lower Brightness", "scene_keywords": ["smartphone screen brightness"]},
        {"kind": "tip", "heading": "Use Certified Adapter", "scene_keywords": ["usb charging adapter"]},
        {"kind": "tip", "heading": "Unplug Overnight", "scene_keywords": ["smartphone nightstand charging"]},
        {"kind": "cta", "heading": "Follow ISMAA", "body": "Save & follow daily.", "scene_keywords": ["Follow ISMAA"]},
    ]
    saved_1_to_5 = [
        {
            "scene_index": i,
            "asset_id": f"wikimedia:s{i}",
            "source": "wikimedia_commons",
            "kind": "image",
            "url": f"https://upload.wikimedia.org/wikipedia/commons/p{i}.jpg",
            "width": 1200,
            "height": 1500,
            "relevance_score": 0.9,
            "license_rank": 3,
            "license": "CC0 1.0",
            "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
            "commercial_use_allowed": True,
            "modification_allowed": True,
        }
        for i in range(1, 6)
    ]

    # Pre-seed download cache for slides 1-5 from initial render attempt before retry
    class _OkResp:
        def __init__(self, url: str):
            self.status_code = 200
            self.headers = {"Content-Type": "image/jpeg"}
            self.url = url

        def iter_content(self, chunk_size: int = 65536):
            yield b"\xff\xd8\xff\xe0" + b"img" * 400

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _429Resp:
        def __init__(self, url: str):
            self.status_code = 429
            self.headers = {"Retry-After": "120"}
            self.url = url

        def iter_content(self, chunk_size: int = 65536):
            return iter(())

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    wiki_dl_calls = {"count": 0}

    def _seed_get(url, **kwargs):
        return _OkResp(url)

    cache_dir = tmp_path / "cache"
    with patch.dict(
        "os.environ",
        {"MEDIA_SEARCH_CACHE_DIR": str(cache_dir), "WIKIMEDIA_DOWNLOAD_MIN_INTERVAL_SECONDS": "0.2"},
        clear=False,
    ), patch("apps.media_pipeline.stock_media.requests.get", side_effect=_seed_get):
        for item in saved_1_to_5:
            assert download_stock_asset(item, tmp_path / "seed", f"s{item['scene_index']}") is not None

    # On retry, Wikimedia API returns HTTP 200 candidates on upload.wikimedia.org, which throws HTTP 429.
    # Host cooldown should stop hammering upload.wikimedia.org after the first 429 and let slide 6 recover cleanly via CTA reuse.
    wiki_candidates = [
        {
            "asset_id": f"wikimedia:cta_{k}",
            "kind": "image",
            "source": "wikimedia_commons",
            "url": f"https://upload.wikimedia.org/wikipedia/commons/cta_{k}.jpg",
            "width": 1200,
            "height": 1500,
            "portrait": True,
            "relevance_score": 0.9,
            "license_rank": 3,
            "creator": "Public",
            "attribution": "Public (CC0)",
            "license": "CC0 1.0",
            "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
            "provenance": "Wikimedia Commons MediaWiki API",
            "commercial_use_allowed": True,
            "query": "smartphone charging desk",
        }
        for k in range(1, 5)
    ]

    def _retry_get(url, **kwargs):
        wiki_dl_calls["count"] += 1
        return _429Resp(url)

    with patch.dict(
        "os.environ",
        {
            "MEDIA_SEARCH_CACHE_DIR": str(cache_dir),
            "WIKIMEDIA_DOWNLOAD_MIN_INTERVAL_SECONDS": "0.2",
            "PEXELS_API_KEY": "",
            "PIXABAY_API_KEY": "",
            "WIKIMEDIA_ENABLED": "true",
            "OPENVERSE_ENABLED": "false",
        },
        clear=False,
    ), patch("apps.media_pipeline.stock_media._search_wikimedia_commons_photos", return_value=wiki_candidates), \
         patch("apps.media_pipeline.stock_media.requests.get", side_effect=_retry_get):
        res = resolve_scene_visuals(
            scenes=scenes,
            category="smartphone_tips",
            topic_key="phone_battery_care_basics",
            prefer_video=False,
            dest_dir=tmp_path / "retry_run",
            saved_scene_selections=saved_1_to_5,
            download=True,
        )

    # Zero HTTP calls for cached slides 1-5, and ONLY 1 HTTP 429 call to upload.wikimedia.org before cooldown blocks the rest!
    assert wiki_dl_calls["count"] == 1
    status = get_stock_provider_status()
    assert status["active_host_cooldowns_seconds"].get("upload.wikimedia.org", 0) > 0
    assert res["provider_diagnostics"]["wikimedia_commons"]["download_cache_hits"] == 5
    assert res["provider_diagnostics"]["wikimedia_commons"]["download_429"] == 1
    assert res["provider_diagnostics"]["wikimedia_commons"]["skipped_cooldown"] >= 1
    assert len(res["scenes"]) == 6
    assert [s["asset_id"] for s in res["scenes"][:5]] == [f"wikimedia:s{i}" for i in range(1, 6)]
    assert res["scenes"][5]["reused_for_cta"] is True
    assert res["scenes"][5]["crop_variant"] == "cta_alternate"
    assert res["counts"]["illustration"] == 0



