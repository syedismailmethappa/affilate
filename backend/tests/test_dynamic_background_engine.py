"""Regression tests for the Dynamic Cinematic Background Engine.

Covers:
- All 12 curated presets, unique IDs, valid hex colors, and WCAG auto-contrast polarity
- Auto / Manual / Random / Per-Scene modes, custom hex overrides, and anti-repeat rotation
- Independent Pillow background plate rendering with spotlight positioning & particles
- FFmpeg filter graph isolation (gblur/hue/vignette strictly on [bg{idx}], never [subj{idx}])
- Real unmocked FFmpeg rendering across dark & light presets preserving product cutout colors
- Django API routing, dedupe hashing, GET /content/backgrounds/, and worker metadata persistence
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from apps.media_pipeline.background_engine import (
    BACKGROUND_MODES,
    BACKGROUND_PRESETS,
    SPOTLIGHT_POSITIONS,
    background_config_hash,
    compute_contrast_palette,
    normalize_background_config,
    render_dynamic_background_plate,
    resolve_scene_backgrounds,
    select_background_preset,
)
from apps.media_pipeline.video_renderer import (
    build_cinematic_layered_ffmpeg_cmd,
    render_cinematic_layered_reel,
)

EXPECTED_PRESET_IDS = {
    "luxury_black_gold",
    "clean_white_studio",
    "electric_blue",
    "cyber_purple",
    "sunset_orange",
    "emerald_green",
    "pastel_pink",
    "metallic_silver",
    "crimson_red",
    "ocean_gradient",
    "midnight_neon",
    "warm_beige_studio",
}

LIGHT_PRESET_IDS = {
    "clean_white_studio",
    "pastel_pink",
    "metallic_silver",
    "warm_beige_studio",
}


def test_all_12_presets_present_with_valid_hex_and_wcag_contrast():
    assert len(BACKGROUND_PRESETS) == 12
    assert {p["id"] for p in BACKGROUND_PRESETS} == EXPECTED_PRESET_IDS

    for preset in BACKGROUND_PRESETS:
        for key in ("bg_top", "bg_bottom", "primary", "secondary"):
            val = preset[key]
            assert isinstance(val, str) and val.startswith("#") and len(val) == 7

        pal = compute_contrast_palette(
            preset["bg_top"], preset["bg_bottom"], preset["primary"], preset["secondary"]
        )
        expected_light = preset["id"] in LIGHT_PRESET_IDS
        assert preset["is_light"] is expected_light
        assert pal["is_light"] is expected_light
        assert pal["text_primary"] == ("#0F172A" if expected_light else "#F8FAFC")


def test_normalize_and_hash_background_config():
    cfg = normalize_background_config(
        {
            "mode": "invalid_mode",
            "preset_id": "electric_blue",
            "primary_color": "#ff5500",
            "secondary_color": "not-a-hex",
            "gradient_intensity": 1.8,
            "spotlight_position": "nowhere",
            "bg_blur": -20,
        }
    )
    assert cfg["mode"] == "auto"
    assert cfg["preset_id"] == "electric_blue"
    assert cfg["primary_color"] == "#FF5500"
    assert cfg["secondary_color"] is None
    assert cfg["gradient_intensity"] == 1.0
    assert cfg["spotlight_position"] == "top"
    assert cfg["bg_blur"] == 0

    h_blue = background_config_hash({"mode": "manual", "preset_id": "electric_blue"})
    h_orange = background_config_hash({"mode": "manual", "preset_id": "sunset_orange"})
    assert h_blue != h_orange


def test_anti_repeat_and_per_scene_resolution():
    picked: list[str] = []
    for _ in range(6):
        chosen = select_background_preset(category="electronics", recent_background_ids=picked)
        assert chosen["id"] not in picked
        picked.append(chosen["id"])

    resolved = resolve_scene_backgrounds(
        background_config={
            "mode": "per_scene",
            "scene_preset_ids": [
                "electric_blue",
                "clean_white_studio",
                "sunset_orange",
                "emerald_green",
            ],
            "gradient_intensity": 0.85,
            "spotlight_position": "right",
            "bg_blur": 45,
        },
        scene_count=4,
    )
    scenes = resolved["scenes"]
    assert [s["preset_id"] for s in scenes] == [
        "electric_blue",
        "clean_white_studio",
        "sunset_orange",
        "emerald_green",
    ]
    assert scenes[0]["is_light"] is False
    assert scenes[1]["is_light"] is True


def test_random_mode_produces_coordinated_scenes_with_custom_colors():
    cfg = {
        "mode": "random",
        "primary_color": "#00E5FF",
        "secondary_color": "#FF00AA",
        "gradient_intensity": 0.65,
        "spotlight_position": "left",
        "bg_blur": 50,
    }
    res = resolve_scene_backgrounds(
        background_config=cfg,
        category="smartphones",
        recent_background_ids=["electric_blue"],
        seed=42,
        scene_count=4,
    )
    res_repeat = resolve_scene_backgrounds(
        background_config=cfg,
        category="smartphones",
        recent_background_ids=["electric_blue"],
        seed=42,
        scene_count=4,
    )
    assert res["preset_id"] == res["primary_preset_id"]
    assert res["primary_preset_id"] == res_repeat["primary_preset_id"]
    assert res["scene_background_ids"] == res_repeat["scene_background_ids"]
    assert res["excluded_background_ids"] == ["electric_blue"]
    assert res["primary_preset_id"] != "electric_blue"
    assert res["custom_primary_color"] == "#00E5FF"
    assert res["custom_secondary_color"] == "#FF00AA"
    assert len(res["scenes"]) == 4
    assert res["scene_background_ids"] == [sc["preset_id"] for sc in res["scenes"]]
    for sc in res["scenes"]:
        assert sc["preset_id"] != "electric_blue"
        assert sc["custom_primary_color"] == "#00E5FF"
        assert sc["custom_secondary_color"] == "#FF00AA"
        assert sc["raw_primary"] == "#00E5FF"
        assert sc["raw_secondary"] == "#FF00AA"
        if not sc["is_light"]:
            assert sc["primary"] == "#00E5FF"
        assert sc["secondary"] == "#FF00AA"
        assert sc["bg_blur"] == 50
    assert res["scenes"][0]["spotlight_position"] == "left"
    assert res["scenes"][3]["spotlight_position"] == "left"


def test_pillow_background_plate_differs_across_presets_and_spotlights():
    PIL = pytest.importorskip("PIL")
    del PIL
    resolved_blue = resolve_scene_backgrounds(
        background_config={"mode": "manual", "preset_id": "electric_blue", "spotlight_position": "top"}
    )
    resolved_white = resolve_scene_backgrounds(
        background_config={"mode": "manual", "preset_id": "clean_white_studio", "spotlight_position": "bottom"}
    )
    img_blue = render_dynamic_background_plate(270, 480, resolved_blue["scenes"][0], scene_idx=0)
    img_white = render_dynamic_background_plate(270, 480, resolved_white["scenes"][0], scene_idx=0)
    px_blue = img_blue.getpixel((20, 20))[:3]
    px_white = img_white.getpixel((20, 20))[:3]
    assert sum(abs(a - b) for a, b in zip(px_blue, px_white)) > 250


def test_ffmpeg_filter_graph_isolates_background_from_product_layer():
    resolved = resolve_scene_backgrounds(
        background_config={
            "mode": "manual",
            "preset_id": "electric_blue",
            "gradient_intensity": 0.85,
            "spotlight_position": "center",
            "bg_blur": 40,
        },
        scene_count=4,
    )
    scene_layers = [
        {
            "bg_path": f"/tmp/bg{i}.png",
            "subject_path": f"/tmp/subj{i}.png",
            "hud_path": f"/tmp/hud{i}.png",
            "bg_spec": resolved["scenes"][i],
        }
        for i in range(4)
    ]
    cmd = build_cinematic_layered_ffmpeg_cmd(
        ffmpeg_bin="ffmpeg",
        scene_layers=scene_layers,
        music_audio_path="/tmp/music.m4a",
        output_mp4_path="/tmp/out.mp4",
        total_duration=8.0,
        bpm=120,
        animation_style="cinematic_zoom",
        music_volume=0.75,
        enable_transitions=True,
    )
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert "settb=AVTB" not in fc
    assert "force_original_aspect_ratio=exact" not in fc
    assert "gblur=sigma=" in fc
    assert "hue=h=" in fc
    assert "vignette=angle=" in fc

    for seg in fc.split(";"):
        if "[subj" in seg:
            assert "gblur" not in seg
            assert "hue=" not in seg
            assert "vignette" not in seg


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not available")
def test_real_ffmpeg_dynamic_background_presets_preserve_product_colors():
    def _sample_rgb(video_path: str, ts: float, x: int, y: int) -> tuple[int, int, int]:
        raw = subprocess.check_output(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-ss", f"{ts:.2f}", "-i", video_path,
                "-frames:v", "1", "-vf", f"crop=16:16:{x}:{y}",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
            ],
            stdin=subprocess.DEVNULL, timeout=30,
        )
        n = len(raw) // 3
        return (sum(raw[0::3]) // n, sum(raw[1::3]) // n, sum(raw[2::3]) // n)

    with tempfile.TemporaryDirectory() as td:
        run_kw = dict(check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        audio = str(Path(td) / "track.m4a")
        subprocess.run(
            ["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=5", "-c:a", "aac", audio],
            **run_kw,
        )
        subj = str(Path(td) / "subj.png")
        hud = str(Path(td) / "hud.png")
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
            ["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "color=c=black@0.0:s=1080x1920:d=1,format=rgba", "-frames:v", "1", hud],
            **run_kw,
        )

        sampled: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {}
        for preset_id, bg_hex in (
            ("electric_blue", "0x04122B"),
            ("sunset_orange", "0x7A2408"),
            ("clean_white_studio", "0xF1F5F9"),
        ):
            bg = str(Path(td) / f"bg_{preset_id}.png")
            subprocess.run(
                ["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", f"color=c={bg_hex}:s=1240x2204:d=1,format=rgba", "-frames:v", "1", bg],
                **run_kw,
            )
            resolved = resolve_scene_backgrounds(
                background_config={
                    "mode": "manual",
                    "preset_id": preset_id,
                    "gradient_intensity": 0.85,
                    "spotlight_position": "center",
                    "bg_blur": 35,
                },
                scene_count=4,
            )
            out_mp4 = str(Path(td) / f"out_{preset_id}.mp4")
            meta = render_cinematic_layered_reel(
                scene_layers=[
                    {"bg_path": bg, "subject_path": subj, "hud_path": hud, "bg_spec": resolved["scenes"][i]}
                    for i in range(4)
                ],
                music_audio_path=audio,
                output_mp4_path=out_mp4,
                total_duration=2.0,
                bpm=120,
                animation_style="cinematic_zoom",
                music_volume=0.7,
                output_width=270,
                output_height=480,
                fps=15,
                preset="ultrafast",
            )
            assert meta["valid"] is True
            assert meta["width"] == 270 and meta["height"] == 480
            assert meta["render_elapsed_seconds"] < 30.0
            sampled[preset_id] = (_sample_rgb(out_mp4, 0.25, 10, 10), _sample_rgb(out_mp4, 0.25, 128, 232))

        diff_blue_orange = sum(abs(a - b) for a, b in zip(sampled["electric_blue"][0], sampled["sunset_orange"][0]))
        diff_blue_white = sum(abs(a - b) for a, b in zip(sampled["electric_blue"][0], sampled["clean_white_studio"][0]))
        assert diff_blue_orange > 60
        assert diff_blue_white > 300
        for name, (_, (r, g, b)) in sampled.items():
            assert g > 180 and g > r + 120 and g > b + 120, f"Product color altered for {name}: {(r, g, b)}"


@pytest.mark.django_db
def test_background_presets_api_and_render_dedupe_isolation():
    django = pytest.importorskip("django")
    del django
    from decimal import Decimal
    from django.contrib.auth import get_user_model
    from rest_framework.test import APIClient
    from apps.accounts.models import Workspace, WorkspaceMember
    from apps.commerce.models import AffiliateNetwork, Product

    User = get_user_model()
    user = User.objects.create_user(email="bgtester@example.com", password="strong-password-123")
    ws = Workspace.objects.create(name="BG Studio WS", slug="bg-studio-ws", owner=user)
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
        title="Studio Test Headphones",
        category="electronics",
        merchant="Test Merchant",
        source_url="https://example.com/p/headphones-source",
        affiliate_url="https://example.com/p/headphones",
        current_price=Decimal("2999.00"),
        availability=Product.Availability.IN_STOCK,
        status=Product.Status.APPROVED,
    )

    client = APIClient()
    client.force_authenticate(user=user)

    resp_list = client.get("/api/v1/content/backgrounds/")
    assert resp_list.status_code == 200
    assert len(resp_list.data["presets"]) == 12
    assert set(resp_list.data["modes"]) == set(BACKGROUND_MODES)
    assert set(resp_list.data["spotlight_positions"]) == set(SPOTLIGHT_POSITIONS)

    with patch("apps.content.views.dispatch_github_workflow", return_value=("queued", "test")):
        r1 = client.post(
            "/api/v1/content/studio/render-reel/",
            {
                "workspace": str(ws.id),
                "product": str(product.id),
                "language": "en",
                "music_only": True,
                "preset_key": "cinematic_tech",
                "background_config": {"mode": "manual", "preset_id": "electric_blue"},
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
                "background_config": {"mode": "manual", "preset_id": "sunset_orange"},
            },
            format="json",
        )

    assert r1.status_code in (200, 201)
    assert r2.status_code in (200, 201)
    assert r1.data["job"]["id"] != r2.data["job"]["id"]
    assert r2.data["duplicate"] is False
    assert r1.data["job"]["payload"]["background_config"]["preset_id"] == "electric_blue"
    assert r2.data["job"]["payload"]["background_config"]["preset_id"] == "sunset_orange"
