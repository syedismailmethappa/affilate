"""Regression tests for music-only international tech showcase Reels.

Covers:
1. Original music library (6 styles, 12 built-in tracks, category matching, no consecutive repeat,
   commercial-use gating for uploaded tracks, stereo 44.1 kHz WAV synthesis with fade-in/out).
2. Beat-synchronized 4-stage showcase scene timing (0–3s Reveal, 3–8s Feature, 8–14s Specs, 14–20s CTA)
   and FFmpeg command generation (all 4 animation styles, zero `ass=` subtitle filter, smooth fades, volume).
3. Worker security & behavior (_download_authorized_audio blocks YouTube/Instagram/Spotify/TikTok/Amazon;
   execute_video_render defaults to music-only mode, skips TTS completely, clears SRT/ASS, stores codec_info).
4. API endpoints (StudioRenderReelView defaults to music_only=True without narration_script, rejects bad
   styles/tracks/cross-workspace tracks, clamps duration 15–25s; MusicTrackListView/UploadView/DeleteView
   enforce RBAC, MIME/extension, commercial-use confirmation, rights evidence, and workspace isolation).
5. Image storyboard rendering (4 1080×1920 PNG showcase frames when Pillow is installed).
"""
from __future__ import annotations

import array
import io
import math
import uuid
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from apps.media_pipeline.music_library import (
    BUILTIN_TRACKS,
    MUSIC_STYLES,
    SAMPLE_RATE,
    get_recommended_styles_for_category,
    select_soundtrack_for_product,
    synthesize_instrumental_wav,
)
from apps.media_pipeline.video_renderer import (
    ANIMATION_STYLES,
    REEL_FPS,
    REEL_HEIGHT,
    REEL_WIDTH,
    build_music_showcase_ffmpeg_cmd,
    compute_showcase_scene_timings,
)


# ---------------------------------------------------------------------------
# 1. Pure-Python Music Library & Synthesizer
# ---------------------------------------------------------------------------

def test_music_library_has_all_six_styles_and_twelve_originals():
    expected_styles = {
        "futuristic_electronic",
        "upbeat_tech",
        "cinematic_bass",
        "minimal_electronic",
        "luxury_ambient",
        "modern_chill",
    }
    assert set(MUSIC_STYLES.keys()) == expected_styles
    assert len(BUILTIN_TRACKS) == 12
    for style in expected_styles:
        style_tracks = [t for t in BUILTIN_TRACKS if t.style == style]
        assert len(style_tracks) >= 2, f"Style {style} needs >=2 tracks to avoid consecutive repeats."


def test_category_recommendations_and_non_repeating_selection():
    assert get_recommended_styles_for_category("smartphones")[0] == "futuristic_electronic"
    assert get_recommended_styles_for_category("computers")[0] == "cinematic_bass"
    assert get_recommended_styles_for_category("fashion")[0] == "luxury_ambient"
    assert get_recommended_styles_for_category("home_kitchen")[0] == "modern_chill"

    first = select_soundtrack_for_product(category="smartphones", requested_style="auto")
    second = select_soundtrack_for_product(
        category="smartphones",
        requested_style="auto",
        last_used_track_id=first["id"],
    )
    assert first["id"] != second["id"], "Consecutive Reels must not repeat the exact same soundtrack."


def test_uploaded_track_requires_commercial_use_allowed():
    unlicensed = {
        "id": "track-unlicensed",
        "title": "Unverified Audio",
        "style": "futuristic_electronic",
        "bpm": 124,
        "storage_url": "https://res.cloudinary.com/demo/video/upload/v1/test.mp3",
        "commercial_use_allowed": False,
    }
    chosen = select_soundtrack_for_product(
        category="smartphones",
        requested_track_id="track-unlicensed",
        uploaded_tracks=[unlicensed],
    )
    assert chosen["id"] != "track-unlicensed"
    assert chosen["source"] == "builtin_original"

    licensed = {**unlicensed, "id": "track-licensed", "commercial_use_allowed": True}
    chosen_licensed = select_soundtrack_for_product(
        category="smartphones",
        requested_track_id="track-licensed",
        uploaded_tracks=[licensed],
    )
    assert chosen_licensed["id"] == "track-licensed"
    assert chosen_licensed["source"] == "uploaded_licensed"


def test_synthesize_instrumental_wav_stereo_44k_with_fades(tmp_path: Path):
    out_wav = tmp_path / "showcase.wav"
    meta = synthesize_instrumental_wav(
        track_id="builtin:futuristic_electronic:a",
        duration_seconds=5.0,
        output_path=out_wav,
        fade_in_seconds=0.6,
        fade_out_seconds=1.0,
    )
    assert out_wav.exists()
    assert meta["sample_rate"] == SAMPLE_RATE

    with wave.open(str(out_wav), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getframerate() == 44100
        assert wf.getsampwidth() == 2
        nframes = wf.getnframes()
        actual_dur = nframes / wf.getframerate()
        assert abs(actual_dur - 5.0) < 0.05
        raw = wf.readframes(nframes)

    samples = array.array("h")
    samples.frombytes(raw)
    assert max(abs(s) for s in samples) > 1000, "Synthesized track must not be silent."

    # First 5ms (fade-in) & last 5ms (fade-out) must be significantly quieter than mid body
    win = int(44100 * 0.005) * 2
    head_peak = max(abs(s) for s in samples[:win])
    tail_peak = max(abs(s) for s in samples[-win:])
    mid_start = len(samples) // 2
    mid_peak = max(abs(s) for s in samples[mid_start : mid_start + int(44100 * 0.25) * 2])
    assert head_peak < mid_peak * 0.25
    assert tail_peak < mid_peak * 0.25


# ---------------------------------------------------------------------------
# 2. Beat-Synced Showcase Timing & Music-Only FFmpeg Command
# ---------------------------------------------------------------------------

def test_showcase_scene_timings_four_stages_exact_total():
    durations, eff_trans, beat_cuts = compute_showcase_scene_timings(
        total_duration=20.0,
        scene_count=4,
        bpm=120,
        transition_duration=0.48,
    )
    assert len(durations) == 4
    # 20s effective visual timeline matches total_duration within 10ms accounting for 3 xfade overlaps
    effective_total = sum(durations) - 3 * eff_trans
    assert abs(effective_total - 20.0) < 0.05
    # Cuts progress monotonically inside (0, 20)
    assert len(beat_cuts) == 3
    assert beat_cuts[0] < beat_cuts[1] < beat_cuts[2]
    assert 2.0 <= beat_cuts[0] <= 4.0
    assert 6.5 <= beat_cuts[1] <= 9.5
    assert 12.0 <= beat_cuts[2] <= 15.5


@pytest.mark.parametrize("anim_style", list(ANIMATION_STYLES.keys()))
def test_build_music_showcase_ffmpeg_cmd_no_subtitles_and_proper_av_specs(anim_style: str, tmp_path: Path):
    scenes = [tmp_path / f"s{i}.png" for i in range(4)]
    music = tmp_path / "bg.wav"
    out = tmp_path / "reel.mp4"

    cmd = build_music_showcase_ffmpeg_cmd(
        ffmpeg_bin="ffmpeg",
        scene_paths=scenes,
        music_audio_path=music,
        output_mp4_path=out,
        total_duration=20.0,
        bpm=124,
        animation_style=anim_style,
        music_volume=0.65,
        enable_transitions=True,
    )
    joined = " ".join(cmd)
    # ZERO speech subtitles burned in music-only mode
    assert "ass=" not in joined
    assert "subtitles=" not in joined
    # Resolution, FPS, codec, stereo AAC, fades, volume, faststart
    assert f"s={REEL_WIDTH}x{REEL_HEIGHT}:fps={REEL_FPS}" in joined
    assert "xfade=" in joined
    assert "volume=0.65" in joined
    assert "afade=t=in" in joined
    assert "afade=t=out" in joined
    assert "libx264" in cmd
    assert "aac" in cmd
    assert "128k" in cmd
    assert "44100" in cmd
    assert "-ac" in cmd and "2" in cmd
    assert "+faststart" in cmd
    assert "-stream_loop" in cmd


# ---------------------------------------------------------------------------
# 3. Worker Copyright Blocking & TTS Skipping
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "blocked_url",
    [
        "https://www.youtube.com/watch?v=abc123",
        "https://youtu.be/abc123",
        "https://www.instagram.com/reels/audio/999/",
        "https://open.spotify.com/track/12345",
        "https://www.tiktok.com/@creator/video/12345",
        "https://www.amazon.in/dp/B0EXAMPLE",
    ],
)
def test_worker_blocks_copyrighted_music_hosts(blocked_url: str, tmp_path: Path):
    from apps.media_pipeline.worker import _download_authorized_audio

    assert _download_authorized_audio(blocked_url, tmp_path) is None


@pytest.mark.django_db
def test_worker_execute_video_render_defaults_to_music_only_skips_tts(tmp_path: Path):
    from django.contrib.auth import get_user_model
    from apps.accounts.models import BrandKit, Workspace
    from apps.automation.models import AutomationJob
    from apps.commerce.models import AffiliateNetwork, Product, ProductMedia
    from apps.content.models import MediaAsset, VideoProject
    from apps.media_pipeline.worker import execute_video_render

    User = get_user_model()
    owner = User.objects.create_user(email="worker-music@example.com", password="Password123!")
    ws = Workspace.objects.create(
        name="MusicTestWS",
        slug=f"music-{uuid.uuid4().hex[:8]}",
        owner=owner,
    )
    BrandKit.objects.create(workspace=ws, store_name="MusicTestWS")
    net, _ = AffiliateNetwork.objects.get_or_create(
        slug="custom",
        defaults={"name": "Custom", "region": "India"},
    )
    product = Product.objects.create(
        workspace=ws,
        network=net,
        title="Pro Wireless Headphones X5",
        merchant="BrandStore",
        category="electronics",
        description="Active noise cancellation, 40-hour battery life, Bluetooth 5.4, USB-C fast charging",
        current_price="7999.00",
        currency="INR",
        source_url="https://example.com/product",
        affiliate_url="https://example.com/aff",
        status="approved",
    )
    ProductMedia.objects.create(
        product=product,
        image_url="https://res.cloudinary.com/demo/image/upload/v1/test_product.jpg",
        rights_status=ProductMedia.RightsStatus.AUTHORIZED,
        rights_source="Brand Feed",
        allow_modification=True,
        is_primary=True,
    )
    project = VideoProject.objects.create(
        workspace=ws,
        product=product,
        language="en",
        voice_name="en-IN-NeerjaNeural",
        narration_script="",
        duration_target_seconds=20,
    )
    job = AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_VIDEO,
        idempotency_key=f"test-music-{uuid.uuid4().hex}",
        payload={
            "project_id": str(project.id),
            "product_id": str(product.id),
            "music_style": "auto",
            "animation_style": "parallax_drift",
            "music_volume": 0.7,
            "duration_target_seconds": 20,
            # Note: music_only intentionally omitted to assert default=True
        },
    )

    fake_frame = tmp_path / "frame.png"
    try:
        from PIL import Image
        img = Image.new("RGBA", (400, 400), (30, 100, 220, 255))
        img.save(fake_frame, "PNG")
    except Exception:
        fake_frame.write_bytes(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x10\x00\x00\x00\x10\x08\x06\x00\x00\x00\x1f\xf3\xffa"
            b"\x00\x00\x00\x19IDATx\x9cc\xfc\xff\xff?\x03\x13\x01\x18\x0c\xfe\xff\xff?\x00\x05\xfe\x02\xfe\xa74d\xa2"
            b"\x00\x00\x00\x00IEND\xaeB`\x82"
        )
    fake_storyboard = {
        "scenes": [
            {"name": "reveal", "window": "0-3s", "path": str(fake_frame)},
            {"name": "hero_feature", "window": "3-8s", "path": str(fake_frame)},
            {"name": "specs", "window": "8-14s", "path": str(fake_frame)},
            {"name": "cta", "window": "14-20s", "path": str(fake_frame)},
        ],
        "scene_count": 4,
        "used_text_only_fallback": False,
        "structure": "0-3s reveal | 3-8s hero_feature | 8-14s specs | 14-20s cta",
    }

    with (
        patch("apps.media_pipeline.tts_service.synthesize_narration") as mock_tts,
        patch(
            "apps.media_pipeline.worker._download_authorized_image",
            return_value=fake_frame,
        ) as mock_download,
        patch(
            "apps.media_pipeline.image_renderer.render_tech_showcase_frames",
            return_value=fake_storyboard,
        ) as mock_frames,
        patch(
            "apps.media_pipeline.video_renderer.render_music_showcase_reel",
            return_value={
                "width": 1080,
                "height": 1920,
                "fps": 30.0,
                "video_codec": "h264",
                "audio_codec": "aac",
                "duration_seconds": 20.0,
                "has_transitions": True,
                "beat_synced": True,
                "beat_cut_seconds": [3.0, 8.0, 14.0],
                "verified_by_ffprobe": True,
            },
        ) as mock_render,
        patch(
            "apps.media_pipeline.cloudinary_storage.upload_media_asset",
            return_value={
                "secure_url": "https://res.cloudinary.com/demo/video/upload/v1/showcase.mp4",
                "public_id": "showcase_mp4",
            },
        ),
    ):
        execute_video_render(job=job)

    mock_tts.assert_not_called()
    mock_download.assert_called_once()
    mock_frames.assert_called_once()
    mock_render.assert_called_once()

    project.refresh_from_db()
    assert project.render_status == VideoProject.RenderStatus.COMPLETED
    assert project.srt_content == ""
    assert project.ass_content == ""

    asset = MediaAsset.objects.get(id=project.video_asset_id)
    ci = asset.codec_info or {}
    assert ci["music_only"] is True
    assert ci["tts_skipped"] is True
    assert ci["subtitles_burned"] is False
    assert ci["animation_style"] == "parallax_drift"
    assert ci["music_volume"] == 0.7
    assert ci["music_track_id"].startswith("builtin:")


# ---------------------------------------------------------------------------
# 4. Content Studio API & Music Library Endpoints
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_studio_render_reel_defaults_to_music_only_and_validates_inputs():
    from django.contrib.auth import get_user_model
    from rest_framework.test import APIClient
    from apps.accounts.models import Workspace, WorkspaceMember
    from apps.commerce.models import AffiliateNetwork, Product
    from apps.content.models import MediaAsset

    User = get_user_model()
    user = User.objects.create_user(email="studio@example.com", password="Password123!")
    other_owner = User.objects.create_user(email="other-owner@example.com", password="Password123!")
    ws = Workspace.objects.create(
        name="StudioWS",
        slug=f"studio-{uuid.uuid4().hex[:8]}",
        owner=user,
        block_render_without_media_rights=False,
    )
    WorkspaceMember.objects.create(
        user=user, workspace=ws, role=WorkspaceMember.Role.OWNER, is_active=True
    )
    other_ws = Workspace.objects.create(
        name="OtherWS",
        slug=f"other-{uuid.uuid4().hex[:8]}",
        owner=other_owner,
    )

    net, _ = AffiliateNetwork.objects.get_or_create(
        slug="custom",
        defaults={"name": "Custom", "region": "India"},
    )
    product = Product.objects.create(
        workspace=ws,
        network=net,
        title="Ultra 4K Monitor",
        merchant="BrandStore",
        category="computers",
        description="IPS Black panel, 120Hz, 98% DCI-P3",
        current_price="29999.00",
        source_url="https://example.com/m",
        affiliate_url="https://example.com/m-aff",
        status="approved",
    )
    cross_track = MediaAsset.objects.create(
        workspace=other_ws,
        product=None,
        asset_type=MediaAsset.AssetType.AUDIO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/other.mp3",
        cloudinary_public_id="other_mp3",
        codec_info={"kind": "music_track", "title": "Other", "commercial_use_allowed": True},
    )

    client = APIClient()
    client.force_authenticate(user=user)

    # 1. Invalid style rejected
    bad_style = client.post(
        "/api/v1/content/studio/render-reel/",
        {
            "workspace": str(ws.id),
            "product": str(product.id),
            "music_style": "copyrighted_pop",
        },
        format="json",
    )
    assert bad_style.status_code == 400

    # 2. Cross-workspace track rejected
    bad_track = client.post(
        "/api/v1/content/studio/render-reel/",
        {
            "workspace": str(ws.id),
            "product": str(product.id),
            "music_track_id": str(cross_track.id),
        },
        format="json",
    )
    assert bad_track.status_code == 404

    # 3. Default music-only succeeds without narration_script and clamps duration to 15..25
    with patch("apps.content.views.dispatch_github_workflow", return_value=(False, "test-skip")):
        ok_resp = client.post(
            "/api/v1/content/studio/render-reel/",
            {
                "workspace": str(ws.id),
                "product": str(product.id),
                "music_style": "cinematic_bass",
                "animation_style": "dynamic_slide",
                "duration_target_seconds": 99,  # clamped to 25
                "music_volume": 0.8,
            },
            format="json",
        )
    assert ok_resp.status_code == 201
    data = ok_resp.json()
    assert data["music_only"] is True
    assert data["project"]["duration_target_seconds"] == 25
    assert data["job"]["payload"]["music_only"] is True
    assert data["job"]["payload"]["music_style"] == "cinematic_bass"
    assert data["job"]["payload"]["animation_style"] == "smooth_slide_reveal"
    assert data["job"]["payload"]["requested_animation_style"] == "dynamic_slide"


@pytest.mark.django_db
def test_music_track_upload_rbac_rights_and_isolation():
    from django.contrib.auth import get_user_model
    from django.core.files.uploadedfile import SimpleUploadedFile
    from rest_framework.test import APIClient
    from apps.accounts.models import Workspace, WorkspaceMember

    User = get_user_model()
    editor = User.objects.create_user(email="editor@example.com", password="Password123!")
    viewer = User.objects.create_user(email="viewer@example.com", password="Password123!")
    outsider = User.objects.create_user(email="outsider@example.com", password="Password123!")
    ws = Workspace.objects.create(
        name="AudioWS",
        slug=f"audio-{uuid.uuid4().hex[:8]}",
        owner=editor,
    )
    WorkspaceMember.objects.create(
        user=editor, workspace=ws, role=WorkspaceMember.Role.EDITOR, is_active=True
    )
    WorkspaceMember.objects.create(
        user=viewer, workspace=ws, role=WorkspaceMember.Role.VIEWER, is_active=True
    )

    # Minimal valid WAV header bytes
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\x00\x00" * 100)
    wav_bytes = buf.getvalue()

    def make_wav():
        return SimpleUploadedFile("demo.wav", wav_bytes, content_type="audio/wav")

    # Viewer cannot upload
    viewer_client = APIClient()
    viewer_client.force_authenticate(user=viewer)
    r_viewer = viewer_client.post(
        "/api/v1/content/music-tracks/upload/",
        {
            "workspace": str(ws.id),
            "file": make_wav(),
            "title": "Blocked",
            "style": "upbeat_tech",
            "commercial_use_allowed": "true",
            "license_type": "CC0",
        },
        format="multipart",
    )
    assert r_viewer.status_code == 403

    # Editor blocked without commercial-use confirmation
    editor_client = APIClient()
    editor_client.force_authenticate(user=editor)
    r_no_rights = editor_client.post(
        "/api/v1/content/music-tracks/upload/",
        {
            "workspace": str(ws.id),
            "file": make_wav(),
            "title": "No Rights",
            "style": "upbeat_tech",
            "commercial_use_allowed": "false",
            "license_type": "CC0",
        },
        format="multipart",
    )
    assert r_no_rights.status_code == 400

    # Editor blocked without license/rights source/evidence
    r_no_evidence = editor_client.post(
        "/api/v1/content/music-tracks/upload/",
        {
            "workspace": str(ws.id),
            "file": make_wav(),
            "title": "No Evidence",
            "style": "upbeat_tech",
            "commercial_use_allowed": "true",
        },
        format="multipart",
    )
    assert r_no_evidence.status_code == 400

    # Editor succeeds with commercial rights + evidence
    with patch(
        "apps.media_pipeline.cloudinary_storage.upload_media_asset",
        return_value={
            "secure_url": "https://res.cloudinary.com/demo/video/upload/v1/demo.wav",
            "public_id": "music_demo",
            "format": "wav",
            "bytes": len(wav_bytes),
        },
    ):
        r_ok = editor_client.post(
            "/api/v1/content/music-tracks/upload/",
            {
                "workspace": str(ws.id),
                "file": make_wav(),
                "title": "Launch Beat",
                "style": "futuristic_electronic",
                "bpm": "124",
                "license_type": "Commercial Royalty-Free",
                "rights_source": "Licensed Studio",
                "permission_evidence": "INV-2026-001",
                "commercial_use_allowed": "true",
            },
            format="multipart",
        )
    assert r_ok.status_code == 201
    track_id = r_ok.json()["id"]

    # List returns built-in + uploaded
    r_list = editor_client.get(f"/api/v1/content/music-tracks/?workspace={ws.id}")
    assert r_list.status_code == 200
    assert len(r_list.json()["styles"]) == 6
    assert len(r_list.json()["uploaded_tracks"]) == 1

    # Outsider cannot delete and viewer cannot delete
    outsider_client = APIClient()
    outsider_client.force_authenticate(user=outsider)
    assert outsider_client.delete(f"/api/v1/content/music-tracks/{track_id}/").status_code in (403, 404)
    assert viewer_client.delete(f"/api/v1/content/music-tracks/{track_id}/").status_code == 403

    # Editor can delete
    assert editor_client.delete(f"/api/v1/content/music-tracks/{track_id}/").status_code == 204


# ---------------------------------------------------------------------------
# 5. Storyboard Frame Rendering (runs whenever Pillow is installed)
# ---------------------------------------------------------------------------

def test_render_tech_showcase_frames_four_pngs(tmp_path: Path):
    pytest.importorskip("PIL")
    from PIL import Image
    from apps.media_pipeline.image_renderer import render_tech_showcase_frames

    result = render_tech_showcase_frames(
        output_dir=tmp_path,
        preset_key="electronics_spotlight",
        product_title="SoundCore Ultra ANC Headphones",
        merchant="Authorized Store",
        price_text="INR 6,999",
        disclosure="Affiliate link disclosure: We may earn a commission.",
        has_media_rights=False,
        product_image_path=None,
        brand_name="AffiliatePilot",
        specs=[
            "Active noise cancellation",
            "45h battery life",
            "Spatial audio",
            "USB-C fast charging",
        ],
        language="en",
        category="Electronics",
    )
    assert result["scene_count"] == 4
    assert len(result["scenes"]) == 4
    assert [s["name"] for s in result["scenes"]] == ["reveal", "hero_feature", "specs", "cta"]
    assert result["used_text_only_fallback"] is True
    for scene in result["scenes"]:
        frame_path = Path(scene["path"])
        assert frame_path.exists()
        with Image.open(frame_path) as im:
            assert im.size == (REEL_WIDTH, REEL_HEIGHT)

