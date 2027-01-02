"""End-to-end integration tests for AffiliatePilot AI V7 Organic Content V3 rendering.

Covers:
1. Empty/null OrganicContentConfig.preferences auto-backfill and centralized renderer selection precedence.
2. Scheduled daily planning & manual /generate defaulting to `organic-v3`.
3. Telegram & REST API /regenerate defaulting to `organic-v3`, archiving V2 history & updating replies.
4. Worker execution of `organic-v3-fullbleed` carousels (6 distinct photos, 1080x1350 full-bleed, diagnostics persisted).
5. Strict V3 ban on CTA photo reuse (`allow_cta_reuse=False`) in Carousel & Reel resolvers/validators.
6. Subtitle synchronization verification (`verify_subtitle_synchronization`) & Reel V3 quality gates (EN & TA, audio/subtitles).
7. Persistent 429 rate-limit deferral (`WAITING_FOR_PROVIDER`) + retry preserving slides 1-5 without re-downloading.
8. Deduplicated Telegram V3 preview alerts + DRY_RUN / owner-only live publishing safety.
"""
from __future__ import annotations

import math
from pathlib import Path
import random
import shutil
import subprocess
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import patch

from PIL import Image, ImageDraw
import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import User, Workspace, WorkspaceMember
from apps.analytics.models import NotificationChannel
from apps.automation.models import (
    AutomationJob,
    OrganicContentConfig,
    OrganicContentPost,
    OrganicNotificationDelivery,
)
from apps.automation.organic_planner import build_organic_post_draft, ORGANIC_TOPIC_LIBRARY
from apps.automation.organic_service import (
    _send_combined_preview_notification,
    ensure_daily_organic_plan,
    ensure_effective_organic_preferences,
    generate_organic_post,
    get_or_create_organic_config,
    regenerate_organic_post,
    serialize_organic_config,
    serialize_organic_post,
)
from apps.automation.publisher import publish_organic_post_to_instagram
from apps.automation.renderer_selection import (
    DEFAULT_ORGANIC_RENDERER_VERSION,
    ORGANIC_RENDERER_V1,
    ORGANIC_RENDERER_V2,
    ORGANIC_RENDERER_V3,
    ORGANIC_RENDERER_V3_EXECUTED,
    normalize_organic_renderer_version,
    resolve_organic_renderer_selection,
)
from apps.commerce.intake_v4 import handle_telegram_v4_command
from apps.media_pipeline.organic_renderer_v3 import (
    RENDERER_VERSION_V3,
    _build_v3_safe_zone_ass,
    render_organic_carousel_v3,
    render_organic_reel_v3,
)
from apps.media_pipeline.quality_validator import (
    validate_rendered_carousel_quality,
    validate_rendered_reel_quality,
    verify_subtitle_synchronization,
)
from apps.media_pipeline.stock_media import reset_provider_runtime_state, resolve_scene_visuals
from apps.media_pipeline.worker import _execute_organic_render_job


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


def _make_distinct_photo(path: Path, seed: int, width: int = 1200, height: int = 1500) -> Path:
    """Create a rich, textured photographic-like JPEG so full-bleed & pHash checks treat each slide as unique."""
    rng = random.Random(seed * 997 + 17)
    base_rgb = (
        rng.randint(35, 195),
        rng.randint(40, 200),
        rng.randint(45, 205),
    )
    img = Image.new("RGB", (width, height), base_rgb)
    draw = ImageDraw.Draw(img)

    # Distinct diagonal, radial, and grid geometry per seed so dHash & edge-strip stddevs differ sharply
    mode = seed % 4
    for step in range(42):
        frac = step / 42.0
        col = (
            max(10, min(250, base_rgb[0] + int(65 * math.sin(frac * 9.0 + seed)))),
            max(10, min(250, base_rgb[1] + int(65 * math.cos(frac * 7.0 + seed * 2)))),
            max(10, min(250, base_rgb[2] + int(60 * math.sin(frac * 5.0 - seed)))),
        )
        if mode == 0:
            x0 = int(frac * width)
            draw.line([(x0, 0), (width - x0, height)], fill=col, width=36)
        elif mode == 1:
            r = int((1.0 - frac * 0.85) * min(width, height) * 0.65)
            cx = width // 2 + ((seed % 3) - 1) * 180
            cy = height // 2 + ((seed % 2) - 1) * 140
            draw.ellipse([(cx - r, cy - r), (cx + r, cy + r)], outline=col, width=28)
        elif mode == 2:
            y0 = int(frac * height)
            draw.polygon([(0, y0), (width, (y0 + 380) % height), (width, (y0 + 520) % height), (0, y0 + 140)], fill=col)
        else:
            rx = rng.randint(40, width - 220)
            ry = rng.randint(40, height - 220)
            draw.rectangle([(rx, ry), (rx + rng.randint(120, 260), ry + rng.randint(120, 260))], fill=col)

    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(path), format="JPEG", quality=92)
    return path


def _make_six_scene_visuals_payload(tmp_path: Path, *, dup_cta: bool = False) -> dict:
    """Build valid 6-scene visual_meta backed by 6 distinct textured JPEG files."""
    scenes: list[dict] = []
    attributions: list[dict] = []
    selections: list[dict] = []
    used_ids: list[str] = []
    for idx in range(1, 7):
        seed = 1 if (dup_cta and idx == 6) else idx * 11
        img_path = _make_distinct_photo(tmp_path / f"src_{idx:02d}_{seed}.jpg", seed=seed)
        aid = "wikimedia_commons:cta_dup_1" if (dup_cta and idx == 6) else f"wikimedia_commons:unique_{idx}"
        if dup_cta and idx == 1:
            aid = "wikimedia_commons:cta_dup_1"
        ph = f"{(seed * 0x13572468ACEF0123) & ((1 << 64) - 1):016x}"
        cph = f"{(seed * 0x2468ACEF13579BDF) & ((1 << 64) - 1):016x}"
        entry = {
            "scene_index": idx,
            "asset_id": aid,
            "source": "wikimedia_commons",
            "kind": "image",
            "local_path": str(img_path),
            "url": f"https://upload.wikimedia.org/wikipedia/commons/test_{idx}_{seed}.jpg",
            "source_page_url": f"https://commons.wikimedia.org/wiki/File:Test_{idx}.jpg",
            "width": 1200,
            "height": 1500,
            "relevance_score": 0.88,
            "visual_score": 0.92,
            "phash": ph,
            "center_phash": cph,
            "subject_phrase": "power bank fast charging",
            "subject_matched": True,
            "license_rank": 3,
            "creator": f"Creator {idx}",
            "attribution": f"Power bank portable charger slide {idx}",
            "license": "CC0 1.0",
            "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
            "provenance": "Wikimedia Commons",
            "commercial_use_allowed": True,
            "modification_allowed": True,
            "query": "power bank fast charging smartphone",
            "is_cta": idx == 6,
            "reused_for_cta": bool(dup_cta and idx == 6),
            "crop_variant": "cta_alternate" if idx == 6 else "default",
            "preserved_from_retry": False,
        }
        scenes.append(entry)
        attributions.append({k: v for k, v in entry.items() if k not in ("local_path", "url")})
        selections.append({k: v for k, v in entry.items() if k != "local_path"})
        if aid not in used_ids:
            used_ids.append(aid)

    return {
        "subject": "power bank fast charging",
        "scenes": scenes,
        "attributions": attributions,
        "scene_selections": selections,
        "used_asset_ids": used_ids,
        "unique_media_count": len(used_ids),
        "duplicate_rejections": 0,
        "counts": {
            "total": 6,
            "stock": 6,
            "workspace": 0,
            "pexels": 0,
            "pixabay": 0,
            "wikimedia_commons": 6,
            "openverse": 0,
            "video": 0,
            "photo": 6,
            "cta_reused": 1 if dup_cta else 0,
            "illustration": 0,
            "unique_media": len(used_ids),
            "duplicate_rejections": 0,
        },
        "provider_status": {"wikimedia_commons": "enabled", "openverse": "enabled"},
        "provider_diagnostics": {},
        "rate_limited": False,
        "rate_limited_providers": [],
        "next_eligible_at": None,
        "errors": [],
    }


@pytest.mark.django_db
@override_settings(ORGANIC_RENDERER_VERSION="organic-v3", STRICT_FREE_MODE=True, MONTHLY_PAID_API_BUDGET_INR=0)
def test_empty_preferences_backfill_and_centralized_renderer_selection():
    ws, _ = _make_workspace_with_owner("v3-pref-backfill")
    # Simulate Neon row where preferences={} and saved renderer_version=null
    cfg = OrganicContentConfig.objects.create(
        workspace=ws,
        enabled=True,
        preferences={},
    )
    assert cfg.preferences == {}

    resolved_cfg = get_or_create_organic_config(ws)
    resolved_cfg.refresh_from_db()
    assert resolved_cfg.preferences["renderer_version"] == ORGANIC_RENDERER_V3

    # Explicitly corrupt preferences with renderer_version=None and verify serialize_organic_config heals it
    OrganicContentConfig.objects.filter(pk=cfg.pk).update(preferences={"renderer_version": None, "voice_mode": "voiceover"})
    cfg.refresh_from_db()
    serialized = serialize_organic_config(cfg)
    assert serialized["renderer_version"] == ORGANIC_RENDERER_V3
    assert serialized["executed_renderer_version"] == ORGANIC_RENDERER_V3_EXECUTED
    assert serialized["preferences"]["renderer_version"] == ORGANIC_RENDERER_V3
    assert "organic-v3" in serialized["catalog"]["renderer_versions"]

    cfg.refresh_from_db()
    assert cfg.preferences["renderer_version"] == ORGANIC_RENDERER_V3

    # Precedence rules: explicit_request > job_payload > workspace_preferences > settings_default
    assert normalize_organic_renderer_version("v3") == ORGANIC_RENDERER_V3
    assert normalize_organic_renderer_version("organic-v2-fullbleed") == ORGANIC_RENDERER_V2

    sel_default = resolve_organic_renderer_selection(config=cfg, payload={})
    assert sel_default["requested_renderer_version"] == ORGANIC_RENDERER_V3
    assert sel_default["executed_renderer_version"] == ORGANIC_RENDERER_V3_EXECUTED

    sel_payload = resolve_organic_renderer_selection(config=cfg, payload={"renderer_version": "organic-v2"})
    assert sel_payload["requested_renderer_version"] == ORGANIC_RENDERER_V2
    assert sel_payload["source"] == "job_payload"

    sel_explicit = resolve_organic_renderer_selection(
        config=cfg,
        payload={"renderer_version": "organic-v2"},
        requested_renderer="organic-v1",
    )
    assert sel_explicit["requested_renderer_version"] == ORGANIC_RENDERER_V1
    assert sel_explicit["executed_renderer_version"] == ORGANIC_RENDERER_V1
    assert sel_explicit["source"] == "explicit_request"

    # Explicit preferences override settings default
    eff = ensure_effective_organic_preferences(cfg, persist=False)
    assert eff["renderer_version"] == DEFAULT_ORGANIC_RENDERER_VERSION


@pytest.mark.django_db
@override_settings(DRY_RUN=True, ALLOW_LIVE_PUBLISHING=False, STRICT_FREE_MODE=True, MONTHLY_PAID_API_BUDGET_INR=0)
def test_scheduled_and_manual_generation_select_organic_v3():
    ws, owner = _make_workspace_with_owner("v3-plan-gen")
    cfg = get_or_create_organic_config(ws)
    cfg.enabled = True
    cfg.save(update_fields=["enabled", "updated_at"])

    plan = ensure_daily_organic_plan(ws, enqueue_render=True)
    assert plan["planned_count"] >= 1
    jobs = AutomationJob.objects.filter(workspace=ws, payload__mode="organic")
    assert jobs.exists()
    for job in jobs:
        assert job.payload["renderer_version"] == ORGANIC_RENDERER_V3
        assert job.payload["executed_renderer_target"] == ORGANIC_RENDERER_V3_EXECUTED

    tg_gen = handle_telegram_v4_command("123456789", "/generate carousel en", actor_user=owner)
    assert tg_gen["ok"] is True
    assert tg_gen["renderer_version"] == ORGANIC_RENDERER_V3
    assert f"Renderer: {ORGANIC_RENDERER_V3}" in tg_gen["reply"]
    gen_job = AutomationJob.objects.get(id=tg_gen["render_job_id"])
    assert gen_job.payload["renderer_version"] == ORGANIC_RENDERER_V3
    post = OrganicContentPost.objects.get(id=tg_gen["post_id"])
    assert post.diagnostics["requested_renderer_version"] == ORGANIC_RENDERER_V3


@pytest.mark.django_db
@override_settings(DRY_RUN=True, ALLOW_LIVE_PUBLISHING=False, STRICT_FREE_MODE=True, MONTHLY_PAID_API_BUDGET_INR=0)
def test_regenerate_defaults_to_v3_archives_v2_and_updates_telegram_reply():
    ws, owner = _make_workspace_with_owner("v3-regen-upgrade")
    created = generate_organic_post(ws, content_format="carousel", language="en", enqueue_render=False)
    post: OrganicContentPost = created["post"]
    post.media_urls = [
        f"https://res.cloudinary.com/demo/image/upload/old_v2_slide_{i}.jpg" for i in range(1, 7)
    ]
    post.media_format = "jpeg"
    post.status = OrganicContentPost.Status.READY
    post.diagnostics = {
        "requested_renderer_version": ORGANIC_RENDERER_V2,
        "executed_renderer_version": "organic-v2-fullbleed",
        "style_id": "crimson_alert",
        "media_source_counts": {"stock": 5, "cta_reused": 1, "illustration": 0},
        "v2_renderer": {"version": "organic-v2-fullbleed", "style_id": "crimson_alert"},
    }
    post.save()

    # Telegram /regenerate must default to organic-v3 without saying Organic V2
    tg_res = handle_telegram_v4_command("123456789", f"/regenerate {str(post.id)[:8]}", actor_user=owner)
    assert tg_res["ok"] is True
    assert tg_res["renderer_version"] == ORGANIC_RENDERER_V3
    assert tg_res["executed_renderer_target"] == ORGANIC_RENDERER_V3_EXECUTED
    assert "Organic (organic-v3) regeneration queued" in tg_res["reply"]
    assert "Organic V2" not in tg_res["reply"]

    tg_job = AutomationJob.objects.get(id=tg_res["render_job_id"])
    assert tg_job.payload["renderer_version"] == ORGANIC_RENDERER_V3
    assert tg_job.payload["executed_renderer_target"] == ORGANIC_RENDERER_V3_EXECUTED
    assert tg_job.payload["regenerate"] is True

    post.refresh_from_db()
    assert len(post.diagnostics["media_history"]) == 1
    archived = post.diagnostics["media_history"][0]
    assert archived["executed_renderer_version"] == "organic-v2-fullbleed"
    assert len(archived["media_urls"]) == 6

    # REST API /regenerate/ defaults to organic-v3, but also honors explicit fallback override if asked
    client = APIClient()
    client.force_authenticate(user=owner)
    resp = client.post(
        f"/api/v1/automation/organic/posts/{post.id}/regenerate/?workspace={ws.id}",
        data={},
        format="json",
    )
    assert resp.status_code == 202
    assert resp.data["renderer_version"] == ORGANIC_RENDERER_V3
    assert resp.data["executed_renderer_target"] == ORGANIC_RENDERER_V3_EXECUTED

    resp_v2 = client.post(
        f"/api/v1/automation/organic/posts/{post.id}/regenerate/?workspace={ws.id}",
        data={"renderer_version": "organic-v2"},
        format="json",
    )
    assert resp_v2.status_code == 202
    assert resp_v2.data["renderer_version"] == ORGANIC_RENDERER_V2
    v2_job = AutomationJob.objects.get(id=resp_v2.data["render_job_id"])
    assert v2_job.payload["renderer_version"] == ORGANIC_RENDERER_V2


@pytest.mark.django_db
@override_settings(DRY_RUN=True, ALLOW_LIVE_PUBLISHING=False, STRICT_FREE_MODE=True, MONTHLY_PAID_API_BUDGET_INR=0)
def test_worker_executes_v3_carousel_with_six_distinct_photos_and_persists_diagnostics(tmp_path: Path):
    ws, owner = _make_workspace_with_owner("v3-worker-car")
    cfg = get_or_create_organic_config(ws)
    cfg.preferences = {}  # Ensure empty DB preferences still resolves V3 in worker
    cfg.save(update_fields=["preferences", "updated_at"])

    draft = build_organic_post_draft(
        topic=ORGANIC_TOPIC_LIBRARY[0],
        language="en",
        content_format="carousel",
        v3_format="tip_carousel",
        variation_index=0,
    )
    post = OrganicContentPost.objects.create(
        workspace=ws,
        topic_key=draft["topic_key"],
        topic_title=draft["topic_title"],
        category=draft["category"],
        language="en",
        content_format=OrganicContentPost.Format.CAROUSEL,
        hook=draft["hook"],
        script_slides=draft["script_slides"],
        caption=draft["caption"],
        caption_hash=draft["caption_hash"],
        hashtags=draft["hashtags"],
        cta_text=draft["cta_text"],
        quality_passed=True,
        quality_score=draft["quality_score"],
        diagnostics={},
        idempotency_key="v3-worker-car-post-1",
        status=OrganicContentPost.Status.PREVIEW,
        is_dry_run=True,
    )
    job = AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        status=AutomationJob.Status.RUNNING,
        idempotency_key="v3-worker-car-job-1",
        payload={
            "mode": "organic",
            "organic_post_id": str(post.id),
            "content_format": "carousel",
            "language": "en",
            "category": post.category,
        },
    )

    vis_payload = _make_six_scene_visuals_payload(tmp_path, dup_cta=False)
    upload_counter = {"n": 0}

    def _fake_upload(file_path, resource_type="image", folder="affiliatepilot/organic"):
        upload_counter["n"] += 1
        assert Path(file_path).exists()
        return {
            "secure_url": f"https://res.cloudinary.com/demo/image/upload/v3_slide_{upload_counter['n']}.jpg",
            "public_id": f"organic_v3_{upload_counter['n']}",
        }

    with (
        patch("apps.media_pipeline.organic_renderer_v3.resolve_scene_visuals", return_value=vis_payload),
        patch("apps.media_pipeline.cloudinary_storage.upload_media_asset", side_effect=_fake_upload),
    ):
        res = _execute_organic_render_job(job, worker_id="gha-v3-worker-1")

    assert res["requested_renderer_version"] == ORGANIC_RENDERER_V3
    assert res["executed_renderer_version"] == RENDERER_VERSION_V3
    assert res["quality_passed"] is True
    assert res["unique_media_count"] == 6
    assert len(res["media_urls"]) == 6

    post.refresh_from_db()
    assert post.status == OrganicContentPost.Status.READY
    assert post.media_width == 1080
    assert post.media_height == 1350
    assert post.diagnostics["requested_renderer_version"] == ORGANIC_RENDERER_V3
    assert post.diagnostics["executed_renderer_version"] == RENDERER_VERSION_V3
    assert post.diagnostics["unique_media_count"] == 6
    assert post.diagnostics["worker_id"] == "gha-v3-worker-1"
    assert post.diagnostics["quality_results"]["cta_reused_count"] == 0
    assert post.diagnostics["quality_results"]["full_bleed_ok"] is True

    serialized = serialize_organic_post(post)
    assert serialized["executed_renderer_version"] == RENDERER_VERSION_V3
    assert serialized["requested_renderer_version"] == ORGANIC_RENDERER_V3
    assert serialized["unique_media_count"] == 6
    assert serialized["publishing_status"] == "dry_run_preview"


def test_v3_carousel_and_reel_strictly_reject_cta_image_reuse(tmp_path: Path):
    reset_provider_runtime_state()
    draft = build_organic_post_draft(
        topic=ORGANIC_TOPIC_LIBRARY[0],
        language="en",
        content_format="carousel",
        variation_index=0,
    )
    slides = draft["script_slides"]

    # 1. Stock media resolver with allow_cta_reuse=False refuses to reuse slide 1 when slide 6 CTA lacks a 6th photo
    five_photos = [
        {
            "asset_id": f"ws:pb_{i}",
            "url": f"https://res.cloudinary.com/demo/image/upload/power_bank_{i}.jpg",
            "title": "Power bank smartphone battery charging cable",
            "attribution": "Power bank smartphone battery charger",
            "commercial_use_allowed": True,
            "width": 1200,
            "height": 1500,
        }
        for i in range(1, 6)
    ]
    with (
        patch.dict("os.environ", {"WIKIMEDIA_ENABLED": "false", "OPENVERSE_ENABLED": "false", "PEXELS_API_KEY": "", "PIXABAY_API_KEY": ""}),
    ):
        v3_vis = resolve_scene_visuals(
            scenes=slides,
            category="power_banks",
            topic_key=draft["topic_key"],
            topic_title=draft["topic_title"],
            prefer_video=False,
            dest_dir=tmp_path / "dl",
            workspace_authorized_assets=five_photos,
            download=False,
            allow_cta_reuse=False,
        )
    assert v3_vis["counts"]["cta_reused"] == 0
    assert v3_vis["scenes"][-1]["reused_for_cta"] is False
    assert v3_vis["scenes"][-1]["kind"] == "illustration"

    # 2. render_organic_carousel_v3 rejects duplicated/reused CTA metadata and exposes partial_visuals
    dup_payload = _make_six_scene_visuals_payload(tmp_path, dup_cta=True)
    with (
        patch("apps.media_pipeline.organic_renderer_v3.resolve_scene_visuals", return_value=dup_payload),
        pytest.raises(RuntimeError) as exc_info,
    ):
        render_organic_carousel_v3(
            slides=slides,
            output_dir=tmp_path / "car_out",
            category="power_banks",
            topic_key=draft["topic_key"],
            topic_title=draft["topic_title"],
            language="en",
            require_real_visuals=True,
        )
    assert "CTA image reuse disabled in V3" in str(exc_info.value)
    assert hasattr(exc_info.value, "partial_visuals")

    # 3. Direct quality validator gate rejects CTA reuse when allow_cta_reuse=False
    fake_slides = [
        {
            "path": _make_distinct_photo(tmp_path / f"out_s_{i}.jpg", seed=30 + i, width=1080, height=1350),
            "format": "jpeg",
            "width": 1080,
            "height": 1350,
            "bytes": 65000,
            "has_photo": True,
            "slide_index": i,
            "layout": s.get("layout"),
            "headline": s.get("heading"),
            "supporting_font_size": 40,
            "crop_meta": {"ar_drift": 0.0, "stretched": False},
        }
        for i, s in enumerate(slides, start=1)
    ]
    q_car_v3 = validate_rendered_carousel_quality(
        fake_slides,
        language="en",
        visual_meta=dup_payload,
        raqm_enabled=True,
        allow_cta_reuse=False,
    )
    assert q_car_v3["passed"] is False
    assert any("CTA slide reuse/duplication rejected" in e for e in q_car_v3["errors"])


def test_subtitle_synchronization_verification_en_and_ta():
    en_cues = [
        (0.0, 4.1, "Stop fast-draining your power bank battery."),
        (3.8, 8.2, "Use USB Power Delivery cables built for 20W."),
        (7.9, 12.6, "Avoid overnight heat on dashboard chargers."),
        (12.3, 18.0, "Follow ISMAA for daily honest tech guides."),
    ]
    ass_en = _build_v3_safe_zone_ass(en_cues, language="en", brand_name="ISMAA", accent_hex="#38BDF8")
    ok_en = verify_subtitle_synchronization(
        en_cues,
        total_duration=18.2,
        ass_text=ass_en,
        language="en",
        raqm_enabled=True,
    )
    assert ok_en["ok"] is True
    assert ok_en["cue_count"] == 4
    assert ok_en["coverage_ratio"] >= 0.9

    ta_cues = [
        (0.0, 5.0, "பவர் பேங்க் பேட்டரியை பாதுகாக்கும் எளிய வழிகள்."),
        (4.7, 10.5, "வேகமான USB PD கேபிள் பயன்படுத்துங்கள்."),
        (10.2, 16.0, "தினசரி தமிழ் டெக் தகவல்களுக்கு ISMAA தொடருங்கள்."),
    ]
    ass_ta = _build_v3_safe_zone_ass(ta_cues, language="ta", brand_name="ISMAA", accent_hex="#F59E0B")
    ok_ta = verify_subtitle_synchronization(
        ta_cues,
        total_duration=16.0,
        ass_text=ass_ta,
        language="ta",
        raqm_enabled=True,
    )
    assert ok_ta["ok"] is True

    bad_ta = verify_subtitle_synchronization(
        ta_cues,
        total_duration=16.0,
        ass_text=ass_ta,
        language="ta",
        raqm_enabled=False,
    )
    assert bad_ta["ok"] is False
    assert any("RAQM" in e.upper() or "libraqm" in e.lower() for e in bad_ta["errors"])

    # Unsynced captions: cue starts backwards and exceeds reel duration + insufficient ASS dialogues
    unsynced = verify_subtitle_synchronization(
        [(5.0, 9.0, "First"), (2.0, 22.0, "Second backwards overflow")],
        total_duration=16.0,
        ass_text="[Events]\nDialogue: 0,0:00:05.00,0:00:09.00,Latin,,0,0,0,,First\n",
        language="en",
        raqm_enabled=True,
    )
    assert unsynced["ok"] is False
    assert len(unsynced["errors"]) >= 3


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg not installed")
def test_v3_reel_renders_audible_video_with_verified_synced_subtitles(tmp_path: Path):
    draft = build_organic_post_draft(
        topic=ORGANIC_TOPIC_LIBRARY[0],
        language="en",
        content_format="reel",
        variation_index=0,
    )
    vis_payload = _make_six_scene_visuals_payload(tmp_path, dup_cta=False)
    out_mp4 = tmp_path / "reel_v3.mp4"

    with (
        patch("apps.media_pipeline.organic_renderer_v3.resolve_scene_visuals", return_value=vis_payload),
        patch("apps.media_pipeline.organic_renderer_v3.synthesize_organic_narration") as mock_tts,
    ):
        # Generate real audible 17s speech-like tone mp3/wav via ffmpeg so no internet TTS call runs in CI
        narr_file = tmp_path / "fake_narr.mp3"
        subprocess.run(
            [
                "ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=17.0",
                "-c:a", "libmp3lame", "-b:a", "96k", str(narr_file),
            ],
            check=True,
            capture_output=True,
        )
        mock_tts.return_value = {
            "provider": "edge_tts",
            "voice_name": "en-IN-NeerjaNeural",
            "output_path": str(narr_file),
            "duration_seconds": 17.0,
            "mean_volume_db": -16.0,
            "max_volume_db": -3.0,
        }
        res = render_organic_reel_v3(
            slides=draft["script_slides"],
            output_path=out_mp4,
            category=draft["category"],
            topic_key=draft["topic_key"],
            topic_title=draft["topic_title"],
            language="en",
            hook_text=draft["hook"],
            cta_text=draft["cta_text"],
            require_real_visuals=True,
        )

    assert res["renderer_version"] == RENDERER_VERSION_V3
    assert res["audio_verified"] is True
    assert res["subtitle_verified"] is True
    assert res["quality"]["passed"] is True
    assert res["quality"]["cta_reused_count"] == 0
    assert res["visuals"]["unique_media_count"] == 6


@pytest.mark.django_db
@override_settings(DRY_RUN=True, ALLOW_LIVE_PUBLISHING=False, STRICT_FREE_MODE=True, MONTHLY_PAID_API_BUDGET_INR=0)
def test_rate_limit_partial_recovery_preserves_slides_1_to_5_without_redownload(tmp_path: Path):
    ws, _ = _make_workspace_with_owner("v3-rate-limit-resume")
    draft = build_organic_post_draft(
        topic=ORGANIC_TOPIC_LIBRARY[0],
        language="en",
        content_format="carousel",
        variation_index=0,
    )
    post = OrganicContentPost.objects.create(
        workspace=ws,
        topic_key=draft["topic_key"],
        topic_title=draft["topic_title"],
        category=draft["category"],
        language="en",
        content_format=OrganicContentPost.Format.CAROUSEL,
        hook=draft["hook"],
        script_slides=draft["script_slides"],
        caption=draft["caption"],
        caption_hash=draft["caption_hash"],
        hashtags=draft["hashtags"],
        cta_text=draft["cta_text"],
        quality_passed=True,
        quality_score=draft["quality_score"],
        diagnostics={},
        idempotency_key="v3-rl-post-1",
        status=OrganicContentPost.Status.PREVIEW,
        is_dry_run=True,
    )
    job = AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        status=AutomationJob.Status.RUNNING,
        idempotency_key="v3-rl-job-1",
        payload={
            "mode": "organic",
            "organic_post_id": str(post.id),
            "content_format": "carousel",
            "language": "en",
            "category": post.category,
            "renderer_version": ORGANIC_RENDERER_V3,
        },
    )

    vis_payload = _make_six_scene_visuals_payload(tmp_path, dup_cta=False)
    partial_five = vis_payload["scene_selections"][:5]
    next_retry_iso = (datetime.now(dt_timezone.utc) + timedelta(minutes=10)).isoformat()

    def _fail_with_429_on_cta(**kwargs):
        err = RuntimeError("HTTP 429 rate limited on slide 6")
        err.partial_visuals = {  # type: ignore[attr-defined]
            "counts": {"total": 6, "stock": 5, "workspace": 0, "illustration": 1},
            "attributions": vis_payload["attributions"][:5],
            "scene_selections": partial_five,
            "used_asset_ids": [s["asset_id"] for s in partial_five],
            "unique_media_count": 5,
            "duplicate_rejections": 0,
            "provider_status": {"wikimedia_commons": "rate_limited"},
            "provider_diagnostics": {"wikimedia_commons": {"download_429": 2, "rate_limited": True}},
            "rate_limited": True,
            "rate_limited_providers": ["wikimedia_commons"],
            "next_eligible_at": next_retry_iso,
            "errors": ["download_429:wikimedia_commons"],
        }
        raise err

    with (
        patch("apps.media_pipeline.organic_renderer_v3.render_organic_carousel_v3", side_effect=_fail_with_429_on_cta),
        pytest.raises(RuntimeError),
    ):
        _execute_organic_render_job(job, worker_id="gha-rl-1")

    post.refresh_from_db()
    job.refresh_from_db()
    assert post.status == OrganicContentPost.Status.WAITING_FOR_PROVIDER
    assert job.status == AutomationJob.Status.WAITING_FOR_PROVIDER
    assert len(post.diagnostics["scene_selections"]) == 5
    assert post.diagnostics["executed_renderer_version"] == RENDERER_VERSION_V3
    assert post.diagnostics["unique_media_count"] == 5

    # Simulate cooldown resume retry: worker passes saved slides 1-5 to V3 renderer
    captured_saved: list = []

    def _succeed_with_saved(**kwargs):
        captured_saved.append(kwargs.get("saved_scene_selections"))
        rendered_slides = [
            {
                "path": _make_distinct_photo(tmp_path / f"resumed_{i}.jpg", seed=70 + i, width=1080, height=1350),
                "format": "jpeg",
                "width": 1080,
                "height": 1350,
                "bytes": 62000,
                "has_photo": True,
                "slide_index": i,
                "layout": "magazine_cover_bleed" if i == 1 else "magazine_bottom_editorial",
                "headline": "Resumed slide headline",
                "supporting_font_size": 40,
                "crop_meta": {"ar_drift": 0.0, "stretched": False},
            }
            for i in range(1, 7)
        ]
        return {
            "slides": rendered_slides,
            "visuals": vis_payload,
            "quality": {
                "passed": True,
                "score": 96,
                "errors": [],
                "warnings": [],
                "full_bleed_ok": True,
                "unique_media_count": 6,
                "cta_reused_count": 0,
            },
            "renderer_version": RENDERER_VERSION_V3,
            "style_id": "obsidian_pro",
        }

    job.status = AutomationJob.Status.RUNNING
    job.save(update_fields=["status", "updated_at"])
    with (
        patch("apps.media_pipeline.organic_renderer_v3.render_organic_carousel_v3", side_effect=_succeed_with_saved),
        patch(
            "apps.media_pipeline.cloudinary_storage.upload_media_asset",
            side_effect=lambda p, **kw: {"secure_url": f"https://res.cloudinary.com/demo/image/upload/{Path(p).name}", "public_id": Path(p).stem},
        ),
    ):
        res_ok = _execute_organic_render_job(job, worker_id="gha-rl-2")

    assert res_ok["quality_passed"] is True
    assert len(captured_saved) == 1
    assert len(captured_saved[0]) == 5
    post.refresh_from_db()
    assert post.status == OrganicContentPost.Status.READY
    assert post.diagnostics["executed_renderer_version"] == RENDERER_VERSION_V3


@pytest.mark.django_db
@override_settings(DRY_RUN=True, ALLOW_LIVE_PUBLISHING=False, STRICT_FREE_MODE=True, MONTHLY_PAID_API_BUDGET_INR=0)
def test_v3_preview_notification_dedupe_and_dry_run_safety():
    ws, _ = _make_workspace_with_owner("v3-notif-dryrun")
    created = generate_organic_post(ws, content_format="reel", language="ta", enqueue_render=False)
    post: OrganicContentPost = created["post"]
    post.media_urls = ["https://res.cloudinary.com/demo/video/upload/v3_tamil_reel.mp4"]
    post.media_format = "mp4"
    post.media_width = 1080
    post.media_height = 1920
    post.duration_seconds = 19.5
    post.status = OrganicContentPost.Status.READY
    post.diagnostics = {
        "requested_renderer_version": ORGANIC_RENDERER_V3,
        "executed_renderer_version": RENDERER_VERSION_V3,
        "style_id": "emerald_modern",
        "retry_reason": "manual_retry",
        "media_source_counts": {"stock": 6, "wikimedia_commons": 4, "openverse": 2, "workspace": 0, "illustration": 0},
        "unique_media_count": 6,
        "audio_verified": True,
        "subtitle_verified": True,
        "v2_audio": {"tts": {"provider": "edge_tts"}},
        "v2_media": {
            "counts": {"stock": 6, "wikimedia_commons": 4, "openverse": 2, "workspace": 0, "illustration": 0},
            "attributions": [{"source": "wikimedia_commons", "creator": "Wiki Author", "license": "CC0 1.0"}],
        },
    }
    post.save()

    with patch("apps.automation.organic_service.send_workspace_telegram_video", return_value=True) as mock_vid:
        first = _send_combined_preview_notification(ws, post)
        dup = _send_combined_preview_notification(ws, post)
        assert first["delivered"] is True
        assert dup["suppressed"] is True
        assert mock_vid.call_count == 1
        caption = mock_vid.call_args.kwargs.get("caption") or mock_vid.call_args.args[2]
        assert f"Renderer: {RENDERER_VERSION_V3} (requested: {ORGANIC_RENDERER_V3})" in caption
        assert "Audio OK" in caption
        assert "Subtitles Synced" in caption
        assert "6 unique" in caption
        assert "Wikimedia:4" in caption
        assert "Retry reason: manual_retry" in caption
        assert "DRY_RUN" in caption

    # Confirm DRY_RUN never publishes live to Instagram
    pub = publish_organic_post_to_instagram(post)
    assert pub["dry_run"] is True
    post.refresh_from_db()
    assert not post.platform_post_id
    assert OrganicNotificationDelivery.objects.filter(organic_post=post, event_type="render_completed_preview").count() == 1


@pytest.mark.django_db
@override_settings(DRY_RUN=True, ALLOW_LIVE_PUBLISHING=False, STRICT_FREE_MODE=True, MONTHLY_PAID_API_BUDGET_INR=0)
def test_telegram_retry_upgrades_failed_v2_post_to_v3():
    ws, owner = _make_workspace_with_owner("v3-tg-retry")
    created = generate_organic_post(ws, content_format="carousel", language="en", enqueue_render=False)
    post: OrganicContentPost = created["post"]
    post.status = OrganicContentPost.Status.FAILED
    post.retry_count = 1
    post.save(update_fields=["status", "retry_count", "updated_at"])

    # Simulate an old failed V2 AutomationJob matching retry suffix
    old_job = AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        status=AutomationJob.Status.FAILED,
        attempt_count=1,
        max_retries=3,
        idempotency_key=f"organic_render:{post.id}:r1",
        payload={"mode": "organic", "organic_post_id": str(post.id), "renderer_version": ORGANIC_RENDERER_V2},
    )

    res = handle_telegram_v4_command("123456789", f"/retry {str(post.id)[:8]}", actor_user=owner)
    assert res["ok"] is True
    assert res["renderer_version"] == ORGANIC_RENDERER_V3
    assert ORGANIC_RENDERER_V3 in res["reply"]

    old_job.refresh_from_db()
    assert old_job.status == AutomationJob.Status.QUEUED
    assert old_job.payload["renderer_version"] == ORGANIC_RENDERER_V3
    assert old_job.payload["retry_reason"] == "manual_retry"
