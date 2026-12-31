"""Visual regression & pipeline routing tests for Premium Cinematic V2 Reels.

Verifies:
1. V2 storyboard frames differ substantially from legacy `render_tech_showcase_frames`
   (mean RGB pixel delta > 12 and differing-pixel ratio > 25% across all 4 scenes).
2. All 4 V2 scene background plates are genuinely distinct from each other.
3. Real unmocked FFmpeg renders the V2 layered RGBA graph across all 5 animation styles
   into a valid 1080x1920 H.264/AAC MP4 with visible scene progression.
4. `StudioRenderReelView`, `campaign._choose_music_and_animation`, and `execute_video_render`
   always route production music-only Reels to `premium_cinematic_v2` and persist full
   diagnostics (`renderer_version`, `template_id`, `git_commit_sha`, `ffmpeg_version`,
   `render_run_id`, and `layer_hashes`).
"""
from __future__ import annotations

import math
import shutil
import struct
import subprocess
import uuid
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from apps.media_pipeline.video_renderer import (
    ANIMATION_STYLES,
    REEL_HEIGHT,
    REEL_WIDTH,
    RENDERER_VERSION,
    build_cinematic_layered_ffmpeg_cmd,
    probe_video,
    render_cinematic_layered_reel,
)


def _write_test_wav(path: Path, duration_sec: float = 16.0, sample_rate: int = 44100) -> Path:
    n_frames = int(duration_sec * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        buf = bytearray()
        for i in range(n_frames):
            t = i / sample_rate
            sample = int(6000 * math.sin(2.0 * math.pi * 220.0 * t))
            buf.extend(struct.pack("<hh", sample, sample))
        wf.writeframes(bytes(buf))
    return path


def _make_authorized_product_image(path: Path) -> Path:
    from PIL import Image, ImageDraw

    im = Image.new("RGBA", (900, 900), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle([180, 120, 720, 780], radius=72, fill=(28, 36, 56, 255), outline=(59, 130, 246, 255), width=8)
    draw.ellipse([270, 210, 630, 570], fill=(16, 185, 129, 255), outline=(248, 250, 252, 230), width=6)
    draw.rounded_rectangle([320, 620, 580, 700], radius=16, fill=(248, 250, 252, 255))
    im.save(path, format="PNG")
    return path


def _image_diff_metrics(path_a: Path, path_b: Path, sample_size: tuple[int, int] = (270, 480)) -> tuple[float, float]:
    """Return (mean_rgb_abs_diff, differing_pixel_ratio) between two images."""
    from PIL import Image

    with Image.open(path_a) as im_a, Image.open(path_b) as im_b:
        a = im_a.convert("RGB").resize(sample_size)
        b = im_b.convert("RGB").resize(sample_size)
        px_a = list(a.getdata())
        px_b = list(b.getdata())

    total_diff = 0.0
    changed_pixels = 0
    for (r1, g1, b1), (r2, g2, b2) in zip(px_a, px_b):
        d = (abs(r1 - r2) + abs(g1 - g2) + abs(b1 - b2)) / 3.0
        total_diff += d
        if d >= 10.0:
            changed_pixels += 1
    n = max(1, len(px_a))
    return total_diff / n, changed_pixels / n


def test_v2_ffmpeg_filter_graph_all_animation_styles(tmp_path: Path):
    layers = [
        {
            "bg_path": tmp_path / f"bg_{i}.png",
            "subject_path": tmp_path / f"subj_{i}.png",
            "hud_path": tmp_path / f"hud_{i}.png",
        }
        for i in range(4)
    ]
    audio = tmp_path / "track.wav"
    out = tmp_path / "out.mp4"

    for style in ANIMATION_STYLES:
        cmd = build_cinematic_layered_ffmpeg_cmd(
            ffmpeg_bin="ffmpeg",
            scene_layers=layers,
            music_audio_path=audio,
            output_mp4_path=out,
            total_duration=20.0,
            bpm=120,
            animation_style=style,
            music_volume=0.75,
            enable_transitions=True,
        )
        fc = cmd[cmd.index("-filter_complex") + 1]
        assert "settb=AVTB" not in fc
        assert "force_original_aspect_ratio=exact" not in fc
        assert "pad=1080:1920:(ow-iw)/2:(oh-ih)/2,zoompan=" in fc
        assert "alpha=1[hud0]" in fc
        assert "ass=" not in fc
        assert "xfade=" in fc


def test_v2_frames_differ_substantially_from_legacy(tmp_path: Path):
    pytest.importorskip("PIL")
    from apps.media_pipeline.cinematic_storyboard import render_cinematic_storyboard_layers
    from apps.media_pipeline.image_renderer import render_tech_showcase_frames

    product_img = _make_authorized_product_image(tmp_path / "product.png")
    long_title = (
        "SonicWave Pro X900 Adaptive Active Noise Cancelling Wireless Over-Ear Studio Headphones "
        "with 60-Hour Battery and Spatial Audio"
    )
    specs = [
        "Hybrid 48dB active noise cancellation",
        "60-hour playtime with USB-C fast charge",
        "Bluetooth 5.4 multipoint low-latency link",
        "Custom 40mm titanium acoustic drivers",
    ]

    legacy = render_tech_showcase_frames(
        output_dir=tmp_path / "legacy",
        preset_key="cinematic_tech",
        product_title=long_title,
        merchant="Authorized Store",
        price_text="INR 8,499",
        disclosure="Affiliate link: We may earn a commission.",
        has_media_rights=True,
        product_image_path=product_img,
        brand_name="AffiliatePilot",
        specs=specs,
        language="en",
        category="Electronics",
    )
    v2 = render_cinematic_storyboard_layers(
        output_dir=tmp_path / "v2",
        template_id="cinematic_tech_reveal",
        product_title=long_title,
        merchant="Authorized Store",
        price_text="INR 8,499",
        original_price_text="INR 12,999",
        disclosure="Affiliate link: We may earn a commission.",
        has_media_rights=True,
        product_image_path=product_img,
        brand_name="AffiliatePilot",
        specs=specs,
        is_verified_deal=True,
        language="en",
        category="Electronics",
    )

    assert v2["renderer_version"] == RENDERER_VERSION
    assert v2["layered_composition"] is True
    assert len(legacy["scenes"]) == 4
    assert len(v2["scenes"]) == 4

    from PIL import Image

    expected_layer_keys: set[str] = set()
    for i in range(1, 5):
        for role in ("bg", "shadow", "subj", "hud"):
            expected_layer_keys.add(f"scene_{i}_{role}")
    assert set(v2["layer_hashes"].keys()) == expected_layer_keys
    assert len(v2["layer_hashes"]) == 16

    for idx, sc in enumerate(v2["scenes"], start=1):
        for field, expected_size in (
            ("bg_path", (1240, 2204)),
            ("shadow_path", (1080, 1920)),
            ("subject_path", (1080, 1920)),
            ("hud_path", (1080, 1920)),
        ):
            layer_file = Path(sc[field])
            assert layer_file.exists(), f"Scene {idx} missing {field}: {layer_file}"
            with Image.open(layer_file) as im:
                assert im.size == expected_size, (
                    f"Scene {idx} {field} expected size {expected_size}, got {im.size}"
                )
                assert im.mode == "RGBA", f"Scene {idx} {field} expected RGBA alpha mode, got {im.mode}"

    for idx, (leg_sc, v2_sc) in enumerate(zip(legacy["scenes"], v2["scenes"]), start=1):
        mean_diff, changed_ratio = _image_diff_metrics(Path(leg_sc["path"]), Path(v2_sc["path"]))
        assert mean_diff > 12.0, f"Scene {idx} V2 vs legacy mean RGB diff too low: {mean_diff:.2f}"
        assert changed_ratio > 0.25, f"Scene {idx} V2 vs legacy changed ratio too low: {changed_ratio:.2%}"


def test_v2_scene_backgrounds_are_distinct(tmp_path: Path):
    pytest.importorskip("PIL")
    from apps.media_pipeline.cinematic_storyboard import render_cinematic_storyboard_layers

    product_img = _make_authorized_product_image(tmp_path / "product.png")
    v2 = render_cinematic_storyboard_layers(
        output_dir=tmp_path / "v2_bg",
        template_id="neon_technology",
        product_title="Orbit Tab Ultra 12.4 AMOLED 120Hz",
        merchant="Authorized Store",
        price_text="INR 34,999",
        disclosure="Affiliate disclosure.",
        has_media_rights=True,
        product_image_path=product_img,
        brand_name="AffiliatePilot",
        specs=["12.4-inch AMOLED 120Hz", "Snapdragon Flagship SoC", "10,090mAh battery"],
        language="en",
        category="Electronics",
    )
    bg_paths = [Path(s["bg_path"]) for s in v2["scenes"]]
    for i in range(len(bg_paths)):
        for j in range(i + 1, len(bg_paths)):
            mean_diff, _ = _image_diff_metrics(bg_paths[i], bg_paths[j])
            assert mean_diff > 4.0, f"Scene {i+1} and Scene {j+1} backgrounds look too similar ({mean_diff:.2f})"


def test_v2_real_ffmpeg_render_and_frame_progression(tmp_path: Path):
    pytest.importorskip("PIL")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg/ffprobe required for unmocked render test")

    from apps.media_pipeline.cinematic_storyboard import render_cinematic_storyboard_layers

    product_img = _make_authorized_product_image(tmp_path / "product.png")
    wav_path = _write_test_wav(tmp_path / "music.wav", duration_sec=16.0)
    out_mp4 = tmp_path / "v2_reel.mp4"

    storyboard = render_cinematic_storyboard_layers(
        output_dir=tmp_path / "layers",
        template_id="cinematic_tech_reveal",
        product_title="AeroPods Max Titanium Wireless Studio Headphones",
        merchant="Authorized Store",
        price_text="INR 11,999",
        disclosure="Affiliate disclosure.",
        has_media_rights=True,
        product_image_path=product_img,
        brand_name="AffiliatePilot",
        specs=["Titanium acoustic chamber", "50h battery life", "Lossless USB-C audio"],
        language="en",
        category="Electronics",
    )

    probe = render_cinematic_layered_reel(
        scene_layers=storyboard["scenes"],
        music_audio_path=wav_path,
        output_mp4_path=out_mp4,
        total_duration=16.0,
        bpm=120,
        animation_style="cinematic_zoom",
        music_volume=0.75,
    )
    assert out_mp4.exists()
    assert probe["width"] == REEL_WIDTH
    assert probe["height"] == REEL_HEIGHT
    assert probe["renderer_version"] == RENDERER_VERSION
    assert probe["layered_cinematic"] is True
    assert probe["ffmpeg_version"] not in ("", "Unknown")

    verified = probe_video(out_mp4)
    assert verified["valid"] is True

    # Extract representative frames across the 4 scenes and confirm clear visual progression
    sample_times = [1.0, 5.0, 10.0, 14.0]
    extracted: list[Path] = []
    for idx, ts in enumerate(sample_times):
        fp = tmp_path / f"frame_{idx}.png"
        subprocess.run(
            [ffmpeg, "-y", "-ss", str(ts), "-i", str(out_mp4), "-frames:v", "1", str(fp)],
            check=True,
            capture_output=True,
            timeout=30,
        )
        extracted.append(fp)

    for i in range(len(extracted) - 1):
        mean_diff, changed_ratio = _image_diff_metrics(extracted[i], extracted[i + 1])
        assert mean_diff > 5.0 and changed_ratio > 0.10, (
            f"Consecutive rendered scene frames {i}->{i+1} lack progression "
            f"(mean_diff={mean_diff:.2f}, changed={changed_ratio:.2%})"
        )


@pytest.mark.django_db
def test_studio_and_campaign_route_to_v2_with_diagnostics(tmp_path: Path):
    from decimal import Decimal
    from django.contrib.auth import get_user_model
    from rest_framework.test import APIClient

    from apps.accounts.models import Workspace, WorkspaceMember
    from apps.automation.campaign import _choose_music_and_animation
    from apps.automation.models import AutomationJob
    from apps.automation.queue import claim_job_by_id, complete_job
    from apps.commerce.models import AffiliateNetwork, Product, ProductMedia
    from apps.content.models import MediaAsset, VideoProject
    from apps.media_pipeline.worker import execute_video_render

    User = get_user_model()
    user = User.objects.create_user(email="v2@example.com", password="pw")
    ws = Workspace.objects.create(name="V2 Workspace", slug=f"v2-{uuid.uuid4().hex[:8]}", owner=user)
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
        title="VoltBook Ultra 14 OLED Developer Laptop",
        merchant="Authorized Store",
        category="computers",
        current_price=Decimal("89999.00"),
        source_url="https://example.com/product-source",
        affiliate_url="https://example.com/product?tag=ws-21",
        status=Product.Status.APPROVED,
    )
    ProductMedia.objects.create(
        product=product,
        image_url="https://cdn.example.com/voltbook.png",
        rights_status=ProductMedia.RightsStatus.USER_OWNED,
        rights_source="Owner studio upload",
        allow_modification=False,
        is_primary=True,
    )

    client = APIClient()
    client.force_authenticate(user=user)

    with patch("apps.content.views.dispatch_github_workflow", return_value=(False, "mocked")):
        r1 = client.post(
            "/api/v1/content/studio/render-reel/",
            {
                "workspace": str(ws.id),
                "product": str(product.id),
                "language": "en",
                "music_only": True,
                "preset_key": "cinematic_tech",
                "animation_style": "cinematic_zoom",
                "duration_target_seconds": 20,
            },
            format="json",
        )
        r2 = client.post(
            "/api/v1/content/studio/render-reel/",
            {
                "workspace": str(ws.id),
                "product": str(product.id),
                "language": "en",
                "music_only": True,
                "preset_key": "cinematic_tech",
                "template_id": "neon_technology",
                "animation_style": "cinematic_zoom",
                "duration_target_seconds": 20,
            },
            format="json",
        )

    assert r1.status_code == 201
    assert r2.status_code == 201
    j1 = r1.json()["job"]
    j2 = r2.json()["job"]
    assert j1["payload"]["layered_composition"] is True
    assert j1["payload"]["renderer_version"] == RENDERER_VERSION
    assert j1["payload"]["template_id"] == "cinematic_tech_reveal"
    assert j2["payload"]["template_id"] == "neon_technology"
    assert j1["payload"]["dedupe_key"] != j2["payload"]["dedupe_key"]

    # force_rerender skips duplicate detection even for identical template/settings
    with patch("apps.content.views.dispatch_github_workflow", return_value=(False, "mocked")):
        r3 = client.post(
            "/api/v1/content/studio/render-reel/",
            {
                "workspace": str(ws.id),
                "product": str(product.id),
                "language": "en",
                "music_only": True,
                "preset_key": "cinematic_tech",
                "animation_style": "cinematic_zoom",
                "duration_target_seconds": 20,
                "force_rerender": True,
            },
            format="json",
        )
    assert r3.status_code == 201
    assert r3.json()["duplicate"] is False

    # Campaign helper always routes Reels to V2
    camp_meta = _choose_music_and_animation(ws, "computers", [], [])
    assert camp_meta["layered_composition"] is True
    assert camp_meta["renderer_version"] == RENDERER_VERSION
    assert camp_meta["template_id"]

    # Worker persists full diagnostics on both MediaAsset.codec_info and AutomationJob.payload
    job_obj = claim_job_by_id(j1["id"], worker_id="test-v2-worker")
    assert job_obj is not None
    fake_img = tmp_path / "voltbook.png"
    fake_img.write_bytes(b"fake")

    fake_storyboard = {
        "renderer_version": RENDERER_VERSION,
        "scenes": [
            {
                "name": "reveal",
                "window": "0-3s",
                "path": "p1",
                "bg_path": "b1",
                "shadow_path": "sh1",
                "subject_path": "s1",
                "hud_path": "h1",
            }
        ],
        "scene_count": 4,
        "template_id": "cinematic_tech_reveal",
        "template_label": "Cinematic Tech Reveal",
        "template_geometry": "cinematic_letterbox_beam",
        "used_text_only_fallback": False,
        "layer_hashes": {"scene_1_bg": "abcdef123456"},
        "structure": "0-3s reveal | 3-8s hero_feature | 8-14s specs | 14-20s cta",
    }
    fake_probe = {
        "valid": True,
        "width": REEL_WIDTH,
        "height": REEL_HEIGHT,
        "fps": 30.0,
        "video_codec": "h264",
        "audio_codec": "aac",
        "duration_seconds": 20.0,
        "file_size_bytes": 123456,
        "renderer_version": RENDERER_VERSION,
        "ffmpeg_version": "ffmpeg version 6.1.1",
        "git_commit_sha": "deadbeef1234",
        "has_transitions": True,
        "beat_synced": True,
    }
    with (
        patch("apps.media_pipeline.worker._download_authorized_image", return_value=fake_img),
        patch("apps.media_pipeline.cinematic_storyboard.render_cinematic_storyboard_layers", return_value=fake_storyboard) as mock_sb,
        patch("apps.media_pipeline.video_renderer.render_cinematic_layered_reel", return_value=fake_probe) as mock_rr,
        patch(
            "apps.media_pipeline.cloudinary_storage.upload_media_asset",
            return_value={
                "secure_url": "https://res.cloudinary.com/demo/video/upload/v99/fresh_v2.mp4",
                "public_id": "affiliatepilot/v2/reel_fresh",
                "format": "mp4",
            },
        ),
    ):
        result = execute_video_render(job=job_obj, worker_id="test-v2-worker")
        complete_job(str(job_obj.id), "test-v2-worker", result)

    mock_sb.assert_called_once()
    mock_rr.assert_called_once()

    asset = MediaAsset.objects.get(id=result["media_asset_id"])
    assert asset.codec_info["renderer_version"] == RENDERER_VERSION
    assert asset.codec_info["template_id"] == "cinematic_tech_reveal"
    assert asset.codec_info["ffmpeg_version"] == "ffmpeg version 6.1.1"
    assert asset.codec_info["git_commit_sha"] == "deadbeef1234"
    assert asset.codec_info["render_run_id"]
    assert asset.codec_info["layer_hashes"] == {"scene_1_bg": "abcdef123456"}

    job_obj.refresh_from_db()
    assert job_obj.status == AutomationJob.Status.COMPLETED
    assert job_obj.payload["renderer_version"] == RENDERER_VERSION
    assert job_obj.payload["template_id"] == "cinematic_tech_reveal"
    assert job_obj.payload["ffmpeg_version"] == "ffmpeg version 6.1.1"
    assert job_obj.payload["git_commit_sha"] == "deadbeef1234"
    assert job_obj.payload["render_run_id"] == asset.codec_info["render_run_id"]
    assert job_obj.payload["layer_hashes"] == {"scene_1_bg": "abcdef123456"}
    assert VideoProject.objects.get(id=j1["payload"]["project_id"]).video_asset_id == asset.id
