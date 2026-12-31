"""Unmocked integration & regression tests for Premium Product Motion V3.

Covers:
- All 12 Motion V3 presets, unique IDs, and backward-compatible legacy aliases
- Category auto-selection and anti-repeat rotation across daily Reels
- Verified-data-only specification counter extraction (zero fabricated metrics)
- Safe real multi-angle assignment without inventing unseen angles
- Independent 4-layer FFmpeg filter graph ([bg], [shd], [subj], [hud]) across all 12 styles
- Real unmocked FFmpeg 4.4+ execution verifying 4-layer parsing, speed/style motion differences,
  valid H.264/AAC 1080x1920 30 FPS output, and preserved product cutout colors
- Django API tests for GET /api/v1/content/motions/ and motion_config dedupe isolation
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from apps.media_pipeline.background_engine import resolve_scene_backgrounds
from apps.media_pipeline.motion_engine import (
    LEGACY_STYLE_ALIASES,
    MOTION_MODES,
    MOTION_RENDERER_VERSION,
    MOTION_STYLES,
    assign_real_multi_angle_paths,
    extract_verified_counters,
    motion_config_hash,
    normalize_motion_config,
    resolve_motion_style,
    select_motion_style,
)
from apps.media_pipeline.video_renderer import (
    ANIMATION_STYLES,
    build_cinematic_layered_ffmpeg_cmd,
    render_cinematic_layered_reel,
)

EXPECTED_MOTION_IDS = {
    "floating_reveal",
    "cinematic_zoom",
    "luxury_pedestal",
    "spotlight_reveal",
    "macro_detail_zoom",
    "smooth_slide_reveal",
    "dynamic_parallax",
    "diagonal_product_entry",
    "animated_reflection",
    "split_screen_features",
    "dramatic_shadow_reveal",
    "minimal_studio_motion",
}


def test_all_12_motion_styles_and_legacy_aliases():
    assert len(MOTION_STYLES) == 12
    assert {s["id"] for s in MOTION_STYLES} == EXPECTED_MOTION_IDS
    for style_id in EXPECTED_MOTION_IDS:
        assert style_id in ANIMATION_STYLES
    for alias, target in LEGACY_STYLE_ALIASES.items():
        assert alias in ANIMATION_STYLES
        assert resolve_motion_style(alias)["id"] == target


def test_auto_selection_anti_repeat_and_config_hash():
    picked: list[str] = []
    for _ in range(6):
        sel = select_motion_style(category="smartphones", recent_styles=picked)
        assert sel["id"] not in picked
        picked.append(sel["id"])

    cfg = normalize_motion_config({"mode": "bad", "style": "parallax_drift", "speed": 9.0, "intensity": -1.0})
    assert cfg["mode"] == "auto"
    assert cfg["style"] == "dynamic_parallax"
    assert cfg["speed"] == 2.0
    assert cfg["intensity"] == 0.0

    assert motion_config_hash({"mode": "manual", "style": "floating_reveal", "speed": 1.0}) != motion_config_hash(
        {"mode": "manual", "style": "floating_reveal", "speed": 1.8}
    )


def test_verified_counters_never_fabricate_specs():
    counters = extract_verified_counters(
        ["5000mAh Battery", "120Hz AMOLED Display", "65W Fast Charge", "Premium matte finish"],
        max_items=3,
    )
    assert len(counters) == 3
    assert counters[0]["value"] == "5000mAh"
    assert counters[1]["value"] == "120Hz"
    assert counters[2]["value"] == "65W"

    # Specs with no numeric metrics must yield zero fabricated counters
    assert extract_verified_counters(["Ergonomic grip", "Authorized warranty included"]) == []


def test_real_multi_angle_assignment_does_not_fabricate_angles():
    assert assign_real_multi_angle_paths([], scene_count=4) == [None, None, None, None]
    assert assign_real_multi_angle_paths(["a.png"], scene_count=4, closeup_fallback="a_close.png") == [
        "a.png",
        "a_close.png",
        "a.png",
        "a.png",
    ]
    assert assign_real_multi_angle_paths(["a.png", "b.png", "c.png"], scene_count=4) == [
        "a.png",
        "b.png",
        "c.png",
        "a.png",
    ]


def test_filter_graph_has_independent_four_layers_for_all_12_styles():
    bg_spec = resolve_scene_backgrounds(
        background_config={"mode": "manual", "preset_id": "electric_blue"}
    )["scenes"][0]
    for style in MOTION_STYLES:
        layers = [
            {
                "bg_path": f"/tmp/bg{i}.png",
                "shadow_path": f"/tmp/shd{i}.png",
                "subject_path": f"/tmp/subj{i}.png",
                "hud_path": f"/tmp/hud{i}.png",
                "bg_spec": bg_spec,
            }
            for i in range(4)
        ]
        cmd = build_cinematic_layered_ffmpeg_cmd(
            ffmpeg_bin="ffmpeg",
            scene_layers=layers,
            music_audio_path="/tmp/track.m4a",
            output_mp4_path="/tmp/out.mp4",
            total_duration=8.0,
            bpm=120,
            animation_style=style["id"],
            music_volume=0.75,
            enable_transitions=True,
            motion_config={"mode": "manual", "style": style["id"], "speed": 1.3, "intensity": 0.8},
        )
        fc = cmd[cmd.index("-filter_complex") + 1]
        assert "settb=AVTB" not in fc
        assert "force_original_aspect_ratio=exact" not in fc
        assert "[bg0]" in fc and "[shd0]" in fc and "[subj0]" in fc and "[hud0]" in fc
        assert "eval=frame" in fc
        for seg in fc.split(";"):
            if "[subj" in seg:
                assert "gblur" not in seg and "hue=" not in seg and "vignette" not in seg


def _make_test_assets(td: Path) -> tuple[str, str, str, str, str]:
    audio = str(td / "track.m4a")
    bg = str(td / "bg.png")
    shd = str(td / "shd.png")
    subj = str(td / "subj.png")
    hud = str(td / "hud.png")
    run_kw = dict(check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=5", "-c:a", "aac", audio],
        **run_kw,
    )
    subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "color=c=0x04122B:s=1240x2204:d=1,format=rgba", "-frames:v", "1", bg],
        **run_kw,
    )
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-y",
            "-f", "lavfi", "-i", "color=c=black@0.0:s=1080x1920:d=1,format=rgba",
            "-f", "lavfi", "-i", "color=c=0x000000@0.65:s=580x120:d=1,format=rgba",
            "-filter_complex", "[0:v][1:v]overlay=x=250:y=1380:format=auto",
            "-frames:v", "1", shd,
        ],
        **run_kw,
    )
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-y",
            "-f", "lavfi", "-i", "color=c=black@0.0:s=1080x1920:d=1,format=rgba",
            "-f", "lavfi", "-i", "color=c=0x00FF00@1.0:s=540x960:d=1,format=rgba",
            "-filter_complex", "[0:v][1:v]overlay=x=270:y=480:format=auto",
            "-frames:v", "1", subj,
        ],
        **run_kw,
    )
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-y",
            "-f", "lavfi", "-i", "color=c=black@0.0:s=1080x1920:d=1,format=rgba",
            "-f", "lavfi", "-i", "color=c=0xFFFFFF@0.95:s=700x80:d=1,format=rgba",
            "-filter_complex", "[0:v][1:v]overlay=x=190:y=1540:format=auto",
            "-frames:v", "1", hud,
        ],
        **run_kw,
    )
    return audio, bg, shd, subj, hud


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not available")
def test_real_ffmpeg_all_12_styles_parse_and_render_frames():
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        audio, bg, shd, subj, hud = _make_test_assets(td)
        bg_spec = resolve_scene_backgrounds(
            background_config={"mode": "manual", "preset_id": "electric_blue"}
        )["scenes"][0]
        layers = [
            {"bg_path": bg, "shadow_path": shd, "subject_path": subj, "hud_path": hud, "bg_spec": bg_spec}
            for _ in range(4)
        ]

        # Test EVERY ONE of the 12 motion styles through real unmocked FFmpeg + FFprobe
        # using compact test resolution/fps/duration for fast deterministic execution.
        style_diagnostics: dict[str, dict] = {}
        for style in MOTION_STYLES:
            out_check = str(td / f"check_{style['id']}.mp4")
            meta = render_cinematic_layered_reel(
                scene_layers=layers,
                music_audio_path=audio,
                output_mp4_path=out_check,
                total_duration=2.0,
                bpm=120,
                animation_style=style["id"],
                music_volume=0.7,
                motion_config={"mode": "manual", "style": style["id"], "speed": 1.2, "intensity": 0.85},
                output_width=270,
                output_height=480,
                fps=15,
                preset="ultrafast",
            )
            assert meta["valid"] is True, f"Invalid FFprobe output for {style['id']}"
            assert meta["pipeline"] == "staged_v3"
            assert meta["width"] == 270 and meta["height"] == 480
            assert meta["video_codec"] == "h264" and meta["audio_codec"] == "aac"
            assert meta["motion_style"] == style["id"]
            assert meta["independent_shadow_layer"] is True
            assert meta["render_elapsed_seconds"] < 30.0
            assert 1.6 <= meta["duration_seconds"] <= 2.3
            for off in meta["xfade_offsets"]:
                assert 0.0 <= off < meta["duration_seconds"]
            style_diagnostics[style["id"]] = {
                "elapsed_s": meta["render_elapsed_seconds"],
                "duration_s": meta["duration_seconds"],
                "size_bytes": meta["file_size_bytes"],
                "has_transitions": meta["has_transitions"],
                "stages": meta["stage_timings_seconds"],
            }
        assert len(style_diagnostics) == 12

        # Confirm two distinct motion styles produce visibly different frame bytes
        f_float = subprocess.check_output(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-ss", "0.4", "-i", str(td / "check_floating_reveal.mp4"),
                "-frames:v", "1", "-vf", "scale=108:192", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
            ],
            stdin=subprocess.DEVNULL, timeout=30,
        )
        f_diag = subprocess.check_output(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-ss", "0.4", "-i", str(td / "check_diagonal_product_entry.mp4"),
                "-frames:v", "1", "-vf", "scale=108:192", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
            ],
            stdin=subprocess.DEVNULL, timeout=30,
        )
        avg_diff = sum(abs(a - b) for a, b in zip(f_float, f_diag)) / len(f_float)
        assert avg_diff > 2.0, f"Expected visibly distinct motion frames, got avg_diff={avg_diff:.3f}"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not available")
def test_real_ffmpeg_full_hd_1080x1920_end_to_end():
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        audio, bg, shd, subj, hud = _make_test_assets(td)
        bg_spec = resolve_scene_backgrounds(
            background_config={"mode": "manual", "preset_id": "electric_blue"}
        )["scenes"][0]
        layers = [
            {"bg_path": bg, "shadow_path": shd, "subject_path": subj, "hud_path": hud, "bg_spec": bg_spec}
            for _ in range(4)
        ]

        out_hd = str(td / "full_hd_float.mp4")
        meta = render_cinematic_layered_reel(
            scene_layers=layers,
            music_audio_path=audio,
            output_mp4_path=out_hd,
            total_duration=5.0,
            bpm=120,
            animation_style="floating_reveal",
            music_volume=0.7,
            motion_config={"mode": "manual", "style": "floating_reveal", "speed": 1.0, "intensity": 0.85},
        )
        assert meta["valid"] is True
        assert meta["pipeline"] == "staged_v3"
        assert meta["renderer_version"] == MOTION_RENDERER_VERSION
        assert meta["independent_shadow_layer"] is True
        assert meta["width"] == 1080 and meta["height"] == 1920
        assert meta["fps"] == 30.0
        assert meta["video_codec"] == "h264" and meta["audio_codec"] == "aac"
        assert meta["render_elapsed_seconds"] > 0
        assert 4.5 <= meta["duration_seconds"] <= 5.4
        for off in meta["xfade_offsets"]:
            assert 0.0 <= off < meta["duration_seconds"]

        # Extract center product RGB and verify original green product pixels stay unaltered
        raw_subj = subprocess.check_output(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-ss", "0.5", "-i", out_hd,
                "-frames:v", "1", "-vf", "crop=16:16:530:950",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
            ],
            stdin=subprocess.DEVNULL, timeout=30,
        )
        r, g, b = sum(raw_subj[0::3]) // 256, sum(raw_subj[1::3]) // 256, sum(raw_subj[2::3]) // 256
        assert g > 180 and g > r + 120 and g > b + 120, f"Product color altered: {(r, g, b)}"


@pytest.mark.django_db
def test_motion_styles_api_and_render_dedupe_isolation():
    django = pytest.importorskip("django")
    del django
    from decimal import Decimal
    from django.contrib.auth import get_user_model
    from rest_framework.test import APIClient
    from apps.accounts.models import Workspace, WorkspaceMember
    from apps.commerce.models import AffiliateNetwork, Product

    User = get_user_model()
    user = User.objects.create_user(email="motiontester@example.com", password="strong-password-123")
    ws = Workspace.objects.create(name="Motion V3 WS", slug="motion-v3-ws", owner=user)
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
        title="Pro Wireless Monitor",
        category="electronics",
        merchant="Test Merchant",
        source_url="https://example.com/p/monitor-source",
        affiliate_url="https://example.com/p/monitor",
        current_price=Decimal("14999.00"),
        availability=Product.Availability.IN_STOCK,
        status=Product.Status.APPROVED,
    )

    client = APIClient()
    client.force_authenticate(user=user)

    resp_list = client.get("/api/v1/content/motions/")
    assert resp_list.status_code == 200
    assert resp_list.data["renderer_version"] == MOTION_RENDERER_VERSION
    assert len(resp_list.data["styles"]) == 12
    assert set(resp_list.data["modes"]) == set(MOTION_MODES)

    with patch("apps.content.views.dispatch_github_workflow", return_value=("queued", "test")):
        r1 = client.post(
            "/api/v1/content/studio/render-reel/",
            {
                "workspace": str(ws.id),
                "product": str(product.id),
                "language": "en",
                "music_only": True,
                "motion_config": {"mode": "manual", "style": "floating_reveal", "speed": 1.0, "intensity": 0.75},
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
                "motion_config": {"mode": "manual", "style": "luxury_pedestal", "speed": 1.5, "intensity": 0.9},
            },
            format="json",
        )

    assert r1.status_code in (200, 201)
    assert r2.status_code in (200, 201)
    assert r1.data["job"]["id"] != r2.data["job"]["id"]
    assert r1.data["job"]["payload"]["motion_config"]["style"] == "floating_reveal"
    assert r2.data["job"]["payload"]["motion_config"]["style"] == "luxury_pedestal"
