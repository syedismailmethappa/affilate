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
from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import User, Workspace, WorkspaceMember
from apps.analytics.models import NotificationChannel
from apps.automation.models import AutomationJob, OrganicContentPost, OrganicNotificationDelivery
from apps.automation.organic_planner import (
    DESIGN_STYLES,
    TOPIC_BANK,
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
    _safe_validate_url,
    resolve_scene_visuals,
    score_visual_relevance,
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
    assert _safe_validate_url("http://images.pexels.com/photos/1/photo.jpg") == ""
    assert _safe_validate_url("https://localhost/internal.jpg") == ""
    assert _safe_validate_url("https://169.254.169.254/latest/meta-data/") == ""


def test_stock_media_workspace_priority_and_fallback(tmp_path: Path):
    scenes = [
        {"heading": "Tip 1", "body": "Charge phone safely", "scene_keywords": ["smartphone", "charging"]},
        {"heading": "Tip 2", "body": "Check adapter wattage", "scene_keywords": ["usb", "charger"]},
    ]
    ws_assets = [
        {
            "id": "workspace:abc",
            "kind": "image",
            "url": "https://res.cloudinary.com/demo/image/upload/phone.jpg",
            "width": 1080,
            "height": 1920,
            "title": "smartphone charging setup",
            "keywords": ["smartphone", "charging"],
            "source": "workspace_authorized",
            "license": "workspace_authorized",
            "commercial_use_allowed": True,
            "attribution": "ISMAA",
        }
    ]
    with patch("apps.media_pipeline.stock_media.download_stock_asset", return_value=tmp_path / "ws.jpg"), \
         patch.dict("os.environ", {"PEXELS_API_KEY": "", "PIXABAY_API_KEY": ""}, clear=False):
        res = resolve_scene_visuals(
            scenes=scenes,
            category="smartphone_tips",
            topic_key="phone_charging_habits",
            prefer_video=False,
            dest_dir=tmp_path,
            workspace_authorized_assets=ws_assets,
            download=True,
        )
    assert res["scenes"][0]["source"] == "workspace_authorized"
    assert res["scenes"][1]["source"] == "original_illustration"
    assert res["counts"]["workspace"] == 1
    assert res["counts"]["illustration"] == 1


def test_stock_media_pexels_avoids_duplicates(tmp_path: Path):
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
            used_asset_ids={"pexels:video:101"},
            download=True,
        )
    assert res["scenes"][0]["id"] == "pexels:video:102"
    assert res["scenes"][0]["attribution"] == "Bob (Pexels)"
    assert "pexels:video:102" in res["used_asset_ids"]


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
         patch("apps.media_pipeline.organic_audio._run_edge_tts_with_retry", side_effect=RuntimeError("network blocked")), \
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
    slide_path = tmp_path / "slide_01.jpg"
    slide_path.write_bytes(b"jpegdata")
    slides = [{"path": str(slide_path), "width": 1080, "height": 1350, "layout": "cover_hero_photo", "clipping_warnings": []}]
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
    assert any("RAQM" in e for e in res_ta["errors"])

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
    for topic in TOPIC_BANK:
        meta = TOPIC_VISUAL_METADATA.get(topic["topic_key"])
        assert meta is not None, f"Missing visual metadata for {topic['topic_key']}"
        assert meta.get("diagram_type")
        assert len(meta.get("scene_keywords") or []) >= 2
        assert len(meta.get("comparison_pair") or ()) == 2

    d1 = build_organic_post_draft(topic=TOPIC_BANK[0], language="en", content_format="carousel", variation_index=0)
    d2 = build_organic_post_draft(topic=TOPIC_BANK[0], language="en", content_format="carousel", variation_index=1)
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
    post.diagnostics = {"notifications": {"render_completed_preview": "2027-01-01T00:00:00+00:00"}}
    post.save()

    with patch("apps.automation.organic_service.send_workspace_telegram_video", return_value=True) as mock_vid:
        first_alert = _send_combined_preview_notification(ws, post)
        dup_alert = _send_combined_preview_notification(ws, post)
        assert first_alert["delivered"] is True
        assert dup_alert["suppressed"] is True
        assert mock_vid.call_count == 1

    # Viewer cannot regenerate
    res_denied = handle_telegram_v4_command(ws, "viewer", f"/regenerate {str(post.id)[:8]}")
    assert res_denied["ok"] is False

    # Editor/owner regenerates via Telegram command
    res_regen = handle_telegram_v4_command(ws, "owner", f"/regenerate {str(post.id)[:8]}", actor_user=owner)
    assert res_regen["ok"] is True
    job = AutomationJob.objects.get(id=res_regen["render_job_id"])
    assert job.payload["renderer_version"] == "organic-v2"
    assert job.payload["regenerate"] is True

    post.refresh_from_db()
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
