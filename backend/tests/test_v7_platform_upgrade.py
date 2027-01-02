"""Comprehensive V7 platform upgrade tests for AffiliatePilot AI."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import re
from unittest.mock import patch

import pytest
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import BrandKit, User, Workspace, WorkspaceMember
from apps.analytics.models import NotificationChannel
import apps.automation.models as automation_models
from apps.automation.autopilot_v6 import record_scheduler_heartbeat
from apps.automation.free_tier import get_free_tier_usage_summary
from apps.automation.health_v7 import (
    get_workspace_health_report,
    list_authorized_media_library,
    run_safe_connection_tests,
    toggle_authorized_media_blacklist,
)
from apps.automation.models import (
    AuthorizedMediaAsset,
    AutomationJob,
    OrganicContentConfig,
    OrganicContentPost,
    OrganicNotificationDelivery,
    ProviderRateLimitState,
    PublishingSlot,
)
from apps.automation.organic_planner import (
    DESIGN_STYLES,
    ORGANIC_CATEGORIES,
    ORGANIC_TOPIC_LIBRARY,
    TOPIC_BANK,
    TOPIC_VISUAL_METADATA,
    V3_CONTENT_FORMATS,
    build_organic_post_draft,
)
from apps.automation.organic_service import configure_organic_mode, generate_organic_post
from apps.automation.queue import (
    classify_failure,
    defer_job_for_provider,
    defer_job_for_quota,
    enqueue_job,
    resume_waiting_jobs,
)
from apps.commerce.connectors.cuelinks import check_cuelinks_channel_status_and_alert
from apps.commerce.intake_v4 import handle_telegram_v4_command
from apps.commerce.models import AffiliateAccount, AffiliateNetwork
from apps.media_pipeline.organic_audio import (
    build_ducked_audio_mix_cmd,
    resolve_organic_voice,
)
from apps.media_pipeline.stock_media import (
    _db_record_rate_limit,
    build_scene_search_queries,
    save_verified_authorized_asset,
)
from apps.publishing.models import SocialAccountConnection


def _setup_workspace(slug: str, *, chat_id: str = "987654321") -> tuple[Workspace, User, User]:
    owner = User.objects.create_user(email=f"{slug}-owner@example.com", password="pw")
    viewer = User.objects.create_user(email=f"{slug}-viewer@example.com", password="pw")
    ws = Workspace.objects.create(
        name=f"Workspace {slug}",
        slug=slug,
        owner=owner,
        automation_enabled=True,
        global_pause=False,
    )
    WorkspaceMember.objects.create(workspace=ws, user=owner, role=WorkspaceMember.Role.OWNER)
    WorkspaceMember.objects.create(workspace=ws, user=viewer, role=WorkspaceMember.Role.VIEWER)
    NotificationChannel.objects.create(
        workspace=ws,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id=chat_id,
        is_enabled=True,
    )
    return ws, owner, viewer


# ---------------------------------------------------------------------------
# 1. Models, Migration 0005, No Invented SchedulerHeartbeat & Queue States
# ---------------------------------------------------------------------------

def test_notification_indexes_unchanged_and_v7_models_exist():
    assert not hasattr(automation_models, "SchedulerHeartbeat")
    index_names = {idx.name for idx in OrganicNotificationDelivery._meta.indexes}
    assert "automation__ws_ev_cr_orgnotif" in index_names
    assert "automation__post_ev_orgnotif" in index_names
    assert AutomationJob.Status.WAITING_FOR_PROVIDER == "waiting_for_provider"
    assert AutomationJob.Status.WAITING_FOR_QUOTA == "waiting_for_quota"
    assert AutomationJob.Status.NEEDS_REVIEW == "needs_review"
    assert OrganicContentPost.Status.WAITING_FOR_PROVIDER == "waiting_for_provider"
    assert OrganicContentPost.Status.WAITING_FOR_QUOTA == "waiting_for_quota"
    assert OrganicContentPost.Status.NEEDS_REVIEW == "needs_review"


@pytest.mark.django_db
def test_queue_classification_deferral_and_auto_resume():
    ws, _, _ = _setup_workspace("v7-queue")
    cls_429, _ = classify_failure("ProviderRateLimited", "HTTP 429 rate limit exceeded")
    cls_quota, _ = classify_failure("QuotaGuardPaused", "Cloudinary monthly quota reached")
    cls_perm, _ = classify_failure("PolicyBlocked", "SSRF blocked unsafe URL")
    assert cls_429 == "rate_limited"
    assert cls_quota == "quota_exhausted"
    assert cls_perm == "permanent"

    job, _ = enqueue_job(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        idempotency_key="v7-defer-test-1",
        payload={"mode": "organic"},
    )
    future_eligible = timezone.now() + timedelta(minutes=5)
    job = defer_job_for_provider(
        job,
        next_eligible_at=future_eligible,
        reason="Wikimedia HTTP 429",
    )
    job.refresh_from_db()
    assert job.status == AutomationJob.Status.WAITING_FOR_PROVIDER
    assert job.failure_classification == "rate_limited"
    assert job.attempt_count == 0
    assert job.next_eligible_at is not None

    # Not yet eligible -> should not resume
    res_before = resume_waiting_jobs(ws)
    assert res_before["resumed_provider"] == 0

    # Force eligibility in past -> resumes cleanly
    job.next_eligible_at = timezone.now() - timedelta(minutes=2)
    job.save(update_fields=["next_eligible_at"])
    res_after = resume_waiting_jobs(ws)
    job.refresh_from_db()
    assert res_after["resumed_provider"] == 1
    assert job.status == AutomationJob.Status.QUEUED

    job = defer_job_for_quota(
        job,
        next_eligible_at=timezone.now() + timedelta(hours=1),
        reason="GitHub Actions cap reached",
    )
    job.refresh_from_db()
    assert job.status == AutomationJob.Status.WAITING_FOR_QUOTA
    assert job.failure_classification == "quota_exhausted"


# ---------------------------------------------------------------------------
# 2. Organic V3 Planner: 18 Categories, 12 Formats, 10 Styles, >= 365 Topics
# ---------------------------------------------------------------------------

def test_organic_v3_topic_library_scale_and_safety():
    assert TOPIC_BANK is ORGANIC_TOPIC_LIBRARY
    assert len(ORGANIC_CATEGORIES) == 18
    assert len(V3_CONTENT_FORMATS) == 12
    assert len(DESIGN_STYLES) == 10
    assert len(ORGANIC_TOPIC_LIBRARY) >= 365

    banned_substrings = ("best overall", "#1", "guaranteed cheapest", "highest rated", "₹")
    for item in ORGANIC_TOPIC_LIBRARY:
        assert item["category"] in ORGANIC_CATEGORIES
        assert item["topic_key"] in TOPIC_VISUAL_METADATA
        slide_texts = [f"{h} {b}" for h, b in (item.get("slides_en") or []) + (item.get("slides_ta") or [])]
        blob = f"{item['title']} {item.get('title_ta', '')} {' '.join(slide_texts)}".lower()
        for phrase in banned_substrings:
            assert phrase not in blob, f"Banned phrase '{phrase}' in topic {item['topic_key']}"
        assert not re.search(r"\brs\.?\s*\d", blob), f"Banned Rs price claim in topic {item['topic_key']}"
        queries = build_scene_search_queries(
            category=item["category"],
            topic_key=item["topic_key"],
            scene_heading=item["title"],
        )
        assert len(queries) >= 1

    draft = build_organic_post_draft(
        topic=ORGANIC_TOPIC_LIBRARY[0],
        language="bilingual",
        content_format="carousel",
        v3_format="comparison_carousel",
        preferred_design_styles=["teal_contrast"],
    )
    assert draft["v3_format"] == "comparison_carousel"
    assert draft["design_style"] == "teal_contrast"
    assert len(draft["script_slides"]) >= 5


@pytest.mark.django_db
def test_organic_v3_preferences_and_generate_with_style():
    ws, owner, _ = _setup_workspace("v7-org-prefs", chat_id="987654322")
    res = configure_organic_mode(
        ws,
        {
            "enabled": True,
            "preferences": {
                "enabled_weekdays": [0, 2, 4],
                "enabled_categories": ["home_kitchen_tips", "student_tech_guides"],
                "preferred_formats": ["comparison_carousel"],
                "preferred_design_styles": ["sandstone_editorial"],
                "reel_duration_target_seconds": 24,
                "voice_mode": "music_only",
                "voice_gender": "male",
                "voice_speed": 1.1,
            },
        },
        actor_user=owner,
        actor_role="owner",
    )
    assert res["ok"] is True
    prefs = res["config"]["preferences"]
    assert prefs["enabled_weekdays"] == [0, 2, 4]
    assert prefs["enabled_categories"] == ["home_kitchen_tips", "student_tech_guides"]
    assert prefs["preferred_design_styles"] == ["sandstone_editorial"]
    assert prefs["voice_mode"] == "music_only"
    assert prefs["voice_gender"] == "male"
    assert prefs["voice_speed"] == 1.1
    assert prefs["reel_duration_target_seconds"] == 24

    gen = generate_organic_post(
        ws,
        content_format="carousel",
        language="ta",
        v3_format="myth_vs_fact",
        design_style="teal_contrast",
        enqueue_render=False,
    )
    assert gen["ok"] is True
    assert gen["post"].diagnostics["v3_format"] == "myth_vs_fact"
    assert gen["post"].diagnostics["design_style"] == "teal_contrast"


# ---------------------------------------------------------------------------
# 3. Reel Audio Options & Authorized Media Library Reuse / Blacklist
# ---------------------------------------------------------------------------

def test_organic_audio_gender_and_ducked_mix_command():
    female_ta = resolve_organic_voice("ta", gender="female")
    male_ta = resolve_organic_voice("ta", gender="male")
    assert female_ta != male_ta
    assert "Pallavi" in female_ta
    assert "Valluvar" in male_ta

    cmd = build_ducked_audio_mix_cmd(
        ffmpeg_bin="ffmpeg",
        narration_path=Path("/tmp/vo.wav"),
        music_path=Path("/tmp/bgm.wav"),
        output_path=Path("/tmp/out.m4a"),
        total_duration=22.0,
    )
    assert "ffmpeg" in cmd[0]
    assert any("sidechaincompress" in str(arg) for arg in cmd)


@pytest.mark.django_db
def test_authorized_media_library_save_list_and_blacklist():
    ws, owner, _ = _setup_workspace("v7-media-lib", chat_id="987654323")
    save_verified_authorized_asset(
        workspace_id=str(ws.id),
        asset={
            "asset_id": "wikimedia:sample_kitchen_1",
            "source": "wikimedia_commons",
            "kind": "image",
            "url": "https://upload.wikimedia.org/wikipedia/commons/a/ab/Sample_Kitchen.jpg",
            "source_page_url": "https://commons.wikimedia.org/wiki/File:Sample_Kitchen.jpg",
            "license": "CC BY 4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "attribution": "Test Photographer",
            "creator": "Test Photographer",
            "title_text": "Modern Kitchen Lighting",
            "commercial_use_allowed": True,
            "modification_allowed": True,
            "width": 1200,
            "height": 1500,
        },
        category="home_kitchen",
        subject_tags=["kitchen", "lighting"],
    )
    assert AuthorizedMediaAsset.objects.filter(workspace=ws).count() == 1
    asset = AuthorizedMediaAsset.objects.get(workspace=ws)
    assert asset.is_active is True
    assert asset.use_count == 1

    listed = list_authorized_media_library(ws)
    assert listed["total"] == 1
    assert listed["usable"] == 1
    assert listed["results"][0]["reuse_count"] == 1
    assert listed["results"][0]["is_blacklisted"] is False

    toggled = toggle_authorized_media_blacklist(ws, str(asset.id), is_blacklisted=True, actor=owner)
    assert toggled["ok"] is True
    assert toggled["is_blacklisted"] is True
    assert toggled["is_active"] is False
    asset.refresh_from_db()
    assert asset.is_active is False
    assert list_authorized_media_library(ws, include_blacklisted=False)["results"] == []


# ---------------------------------------------------------------------------
# 4. Scheduler Heartbeat States (healthy, stale, never_run, unavailable) & V7 Health
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_scheduler_heartbeat_states_and_job_lease_distinction():
    ws, _, _ = _setup_workspace("v7-sched-states", chat_id="987654324")

    # 1) Never run (no Autopilot V6 BrandKit heartbeat recorded yet)
    # Even when an individual AutomationJob has a recent heartbeat_at (worker lease),
    # cron scheduler state must still accurately report 'never_run'!
    AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        status=AutomationJob.Status.RUNNING,
        idempotency_key="v7-lease-only-job",
        heartbeat_at=timezone.now(),
    )
    rep_never = get_workspace_health_report(ws)
    sched_never = next(s for s in rep_never["subsystems"] if s["id"] == "daily_campaign_scheduler")
    assert rep_never["scheduler_heartbeat"]["state"] == "never_run"
    assert sched_never["status"] == "unconfigured"
    assert sched_never["details"]["scheduler_state"] == "never_run"
    assert sched_never["last_run"] is None

    # 2) Healthy cron heartbeat via real Autopilot V6 persistence
    record_scheduler_heartbeat(worker_id="cloudflare-cron", summary={"recovered": 0})
    rep_healthy = get_workspace_health_report(ws)
    sched_healthy = next(s for s in rep_healthy["subsystems"] if s["id"] == "daily_campaign_scheduler")
    assert rep_healthy["scheduler_heartbeat"]["state"] == "healthy"
    assert sched_healthy["status"] == "healthy"
    assert sched_healthy["details"]["scheduler_state"] == "healthy"
    assert sched_healthy["details"]["heartbeat_stale"] is False
    assert sched_healthy["last_run"] is not None

    # 3) Stale cron heartbeat (> 75 min old), distinct from fresh AutomationJob.heartbeat_at
    brand = BrandKit.objects.get(workspace=ws)
    stale_dt = timezone.now() - timedelta(minutes=95)
    brand.social_links["autopilot_v6_heartbeat"] = {
        "last_tick_at": stale_dt.isoformat(),
        "worker_id": "cloudflare-cron",
        "tick_count": 4,
    }
    brand.save(update_fields=["social_links"])
    rep_stale = get_workspace_health_report(ws)
    sched_stale = next(s for s in rep_stale["subsystems"] if s["id"] == "daily_campaign_scheduler")
    assert rep_stale["scheduler_heartbeat"]["state"] == "stale"
    assert sched_stale["status"] == "degraded"
    assert sched_stale["details"]["scheduler_state"] == "stale"
    assert sched_stale["details"]["heartbeat_stale"] is True
    assert "older than" in sched_stale["last_error"].lower()

    # 4) Unavailable (malformed/unparseable heartbeat payload)
    brand.social_links["autopilot_v6_heartbeat"] = {
        "last_tick_at": "not-a-valid-iso-timestamp",
        "worker_id": "cloudflare-cron",
    }
    brand.save(update_fields=["social_links"])
    rep_unavail = get_workspace_health_report(ws)
    sched_unavail = next(s for s in rep_unavail["subsystems"] if s["id"] == "daily_campaign_scheduler")
    assert rep_unavail["scheduler_heartbeat"]["state"] == "unavailable"
    assert sched_unavail["status"] == "error"
    assert sched_unavail["details"]["scheduler_state"] == "unavailable"


@pytest.mark.django_db
def test_health_v7_endpoints_22_subsystems_and_real_model_fields():
    ws, owner, viewer = _setup_workspace("v7-health", chat_id="987654325")
    PublishingSlot.objects.create(
        workspace=ws,
        time_ist="09:00",
        label="Morning Spot",
        content_kind=PublishingSlot.ContentKind.IMAGE,
        language="en",
        is_active=True,
    )
    SocialAccountConnection.objects.create(
        workspace=ws,
        provider=SocialAccountConnection.Provider.INSTAGRAM,
        external_account_id="17841400000000999",
        username="ismaa_products24l7",
        status=SocialAccountConnection.Status.CONNECTED,
        can_publish=True,
        is_selected=True,
        last_verified_at=timezone.now(),
    )
    _db_record_rate_limit(
        "openverse",
        host="api.openverse.org",
        status=429,
        retry_after_raw="120",
        cooldown_seconds=120,
        error_note="Openverse throttled",
    )

    free_summary = get_free_tier_usage_summary(ws)
    assert free_summary["provider_rate_limits"]["openverse"]["cooling_down"] is True
    assert free_summary["provider_rate_limits"]["openverse"]["consecutive_errors"] >= 1

    report = get_workspace_health_report(ws)
    assert report["counts"]["total"] == 22
    assert len(report["subsystems"]) == 22
    for sub in report["subsystems"]:
        assert {"id", "name", "category", "status", "last_run", "next_run", "root_cause", "recovery_action"} <= set(sub.keys())

    sub_by_id = {s["id"]: s for s in report["subsystems"]}
    assert sub_by_id["meta_graph_api"]["status"] == "healthy"
    assert sub_by_id["meta_graph_api"]["details"]["username"] == "ismaa_products24l7"
    assert sub_by_id["telegram_bot"]["details"]["chat_bound"] is True
    assert sub_by_id["openverse_api"]["status"] == "paused"
    assert sub_by_id["openverse_api"]["details"]["cooling_down"] is True
    assert sub_by_id["daily_campaign_scheduler"]["details"]["enabled_slots"] == 1

    client = APIClient()
    client.force_authenticate(user=viewer)
    resp = client.get(f"/api/v1/automation/health/?workspace={ws.id}")
    assert resp.status_code == 200
    assert resp.data["counts"]["total"] == 22

    # Viewer cannot run connection tests
    forbidden_test = client.post(
        "/api/v1/automation/health/test/",
        {"workspace": str(ws.id), "include_live_probes": False},
        format="json",
    )
    assert forbidden_test.status_code == 403

    client.force_authenticate(user=owner)
    ok_test = client.post(
        "/api/v1/automation/health/test/",
        {"workspace": str(ws.id), "include_live_probes": False},
        format="json",
    )
    assert ok_test.status_code == 200
    assert "results" in ok_test.data
    assert "test_results" in ok_test.data
    assert "health" in ok_test.data
    assert run_safe_connection_tests(ws, include_live_probes=False)["live_probes"] is False


@pytest.mark.django_db
def test_cuelinks_channel_alert_dedupe_and_no_hardcoded_ids():
    ws, _, _ = _setup_workspace("v7-cuelinks", chat_id="987654326")
    net, _ = AffiliateNetwork.objects.get_or_create(slug="cuelinks", defaults={"name": "Cuelinks", "region": "IN"})
    AffiliateAccount.objects.create(
        workspace=ws,
        network=net,
        account_label="Cuelinks Main",
        partner_tag="env-configured-tag",
    )
    with override_settings(CUELINKS_API_KEY="test-key", DRY_RUN=True):
        with patch("apps.commerce.connectors.cuelinks.CuelinksApiClient") as mock_cls, patch(
            "apps.analytics.services.send_workspace_telegram_message", return_value=True
        ) as mock_tg:
            mock_cls.return_value.resolve_verified_channel.return_value = {
                "ok": False,
                "detail_status": "channel_pending",
                "message": "Channel pending approval",
            }
            first = check_cuelinks_channel_status_and_alert(ws)
            second = check_cuelinks_channel_status_and_alert(ws)
            assert first["detail_status"] == "channel_pending"
            assert second["detail_status"] == "channel_pending"
            assert mock_tg.call_count == 1  # Deduplicated on repeat unchanged status

    # Verify zero hardcoded personal publisher IDs in runtime commerce & automation code
    root = Path(__file__).resolve().parents[1] / "apps"
    for py_file in root.rglob("*.py"):
        if "migrations" in py_file.parts:
            continue
        text = py_file.read_text(encoding="utf-8", errors="ignore")
        assert "293452" not in text, f"Hardcoded ID found in {py_file}"
        assert "ismaaffiliate-21" not in text, f"Hardcoded tag found in {py_file}"


# ---------------------------------------------------------------------------
# 5. Telegram V7 Commands & RBAC
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_telegram_v7_commands_and_rbac():
    ws, owner, _ = _setup_workspace("v7-tg", chat_id="987654321")
    PublishingSlot.objects.create(
        workspace=ws,
        time_ist="13:00",
        label="Afternoon Reel",
        content_kind=PublishingSlot.ContentKind.REEL,
        language="ta",
        is_active=True,
    )
    assert handle_telegram_v4_command("987654321", "/start", actor_user=owner)["ok"] is True
    assert handle_telegram_v4_command("987654321", "/health", actor_user=owner)["ok"] is True
    assert handle_telegram_v4_command("987654321", "/quotas", actor_user=owner)["ok"] is True
    assert handle_telegram_v4_command("987654321", "/categories", actor_user=owner)["ok"] is True
    assert handle_telegram_v4_command("987654321", "/slots", actor_user=owner)["ok"] is True
    assert handle_telegram_v4_command("987654321", "/pause", actor_user=owner)["ok"] is True
    ws.refresh_from_db()
    assert ws.global_pause is True
    assert handle_telegram_v4_command("987654321", "/resume", actor_user=owner)["ok"] is True
    ws.refresh_from_db()
    assert ws.global_pause is False

    # Wrong phrase on /dryrun_off keeps live disabled
    bad_live = handle_telegram_v4_command("987654321", "/dryrun_off WRONG", actor_user=owner)
    assert bad_live["ok"] is False
    cfg = OrganicContentConfig.objects.filter(workspace=ws).first()
    assert not cfg or cfg.live_publishing_enabled is False

    # Unauthorized chat is denied
    denied = handle_telegram_v4_command("111000999", "/pause", actor_user=owner)
    assert denied["ok"] is False
    ws.refresh_from_db()
    assert ws.global_pause is False
