"""Comprehensive V7 platform upgrade tests for AffiliatePilot AI."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, Workspace, WorkspaceMember
from apps.analytics.models import NotificationChannel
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
from apps.automation.organic_service import (
    configure_organic_mode,
    generate_organic_post,
    normalize_organic_preferences,
)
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
    build_music_only_track_cmd,
    resolve_organic_voice,
)
from apps.media_pipeline.stock_media import (
    StockMediaExhaustedError,
    build_scene_search_queries,
    save_authorized_media_asset,
)


def _setup_workspace(slug: str) -> tuple[Workspace, User, User]:
    owner = User.objects.create_user(email=f"{slug}-owner@example.com", password="pw")
    viewer = User.objects.create_user(email=f"{slug}-viewer@example.com", password="pw")
    ws = Workspace.objects.create(
        name=f"Workspace {slug}",
        slug=slug,
        owner=owner,
        telegram_chat_id="987654321",
    )
    WorkspaceMember.objects.create(workspace=ws, user=owner, role=WorkspaceMember.Role.OWNER)
    WorkspaceMember.objects.create(workspace=ws, user=viewer, role=WorkspaceMember.Role.VIEWER)
    NotificationChannel.objects.create(
        workspace=ws,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="987654321",
        is_enabled=True,
    )
    return ws, owner, viewer


# ---------------------------------------------------------------------------
# 1. Models, Migration 0005 & Index Alignment
# ---------------------------------------------------------------------------

def test_notification_indexes_unchanged_and_v7_models_exist():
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
    assert classify_failure("HTTP 429 rate limit exceeded") == "rate_limit"
    assert classify_failure("Cloudinary monthly quota reached") == "quota_exhausted"
    assert classify_failure("SSRF blocked unsafe URL") == "policy_rejected"

    job, _ = enqueue_job(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        idempotency_key="v7-defer-test-1",
        payload={"mode": "organic"},
    )
    defer_job_for_provider(job, reason="Wikimedia HTTP 429", cooldown_seconds=300)
    job.refresh_from_db()
    assert job.status == AutomationJob.Status.WAITING_FOR_PROVIDER
    assert job.failure_classification == "rate_limit"
    assert job.attempt_count == 0
    assert job.next_eligible_at is not None

    # Not yet eligible -> should not resume
    res_before = resume_waiting_jobs(ws)
    assert res_before["resumed"] == 0

    # Force eligibility in past -> resumes cleanly
    job.next_eligible_at = timezone.now() - timedelta(minutes=2)
    job.save(update_fields=["next_eligible_at"])
    res_after = resume_waiting_jobs(ws)
    job.refresh_from_db()
    assert res_after["resumed"] == 1
    assert job.status == AutomationJob.Status.QUEUED

    defer_job_for_quota(job, reason="GitHub Actions cap reached")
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
    import re as _re
    for item in ORGANIC_TOPIC_LIBRARY:
        assert item["category"] in ORGANIC_CATEGORIES
        assert item["topic_key"] in TOPIC_VISUAL_METADATA
        slide_texts = [f"{h} {b}" for h, b in (item.get("slides_en") or []) + (item.get("slides_ta") or [])]
        blob = f"{item['title']} {item.get('title_ta', '')} {' '.join(slide_texts)}".lower()
        for phrase in banned_substrings:
            assert phrase not in blob, f"Banned phrase '{phrase}' in topic {item['topic_key']}"
        assert not _re.search(r"\brs\.?\s*\d", blob), f"Banned Rs price claim in topic {item['topic_key']}"
        queries = build_scene_search_queries(item["title"], category=item["category"])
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
    ws, owner, _ = _setup_workspace("v7-org-prefs")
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
# 3. Reel Audio Preferences & Media Library Reuse / Blacklist
# ---------------------------------------------------------------------------

def test_organic_audio_gender_speed_and_music_only():
    female_ta = resolve_organic_voice("ta", voice_gender="female", voice_speed=1.1)
    male_ta = resolve_organic_voice("ta", voice_gender="male", voice_speed=1.1)
    assert female_ta["edge_voice"] != male_ta["edge_voice"]
    assert female_ta["rate"] == "+10%"

    cmd = build_music_only_track_cmd(Path("/tmp/in.wav"), Path("/tmp/out.m4a"), duration_seconds=22.0)
    assert "ffmpeg" in cmd[0]
    assert any("loudnorm" in str(arg) for arg in cmd)


@pytest.mark.django_db
def test_authorized_media_library_save_list_and_blacklist():
    ws, owner, _ = _setup_workspace("v7-media-lib")
    asset = save_authorized_media_asset(
        workspace_id=str(ws.id),
        provider="wikimedia_commons",
        source_url="https://upload.wikimedia.org/wikipedia/commons/a/ab/Sample_Kitchen.jpg",
        source_page_url="https://commons.wikimedia.org/wiki/File:Sample_Kitchen.jpg",
        license_name="CC BY 4.0",
        license_url="https://creativecommons.org/licenses/by/4.0/",
        attribution="Test Photographer",
        title="Modern Kitchen Lighting",
        category="home_kitchen",
        subject_tags=["kitchen", "lighting"],
        width=1200,
        height=1500,
    )
    assert asset is not None
    assert AuthorizedMediaAsset.objects.filter(workspace=ws).count() == 1

    listed = list_authorized_media_library(ws)
    assert listed["total"] == 1
    assert listed["usable"] == 1

    toggled = toggle_authorized_media_blacklist(ws, str(asset.id), is_blacklisted=True, actor=owner)
    assert toggled["ok"] is True
    assert toggled["is_blacklisted"] is True
    assert list_authorized_media_library(ws, include_blacklisted=False)["results"] == []


# ---------------------------------------------------------------------------
# 4. 22-Subsystem Health Monitor, API Endpoints & Cuelinks Channel Alert
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_health_v7_endpoints_and_22_subsystems():
    ws, owner, viewer = _setup_workspace("v7-health")
    report = get_workspace_health_report(ws)
    assert report["counts"]["total"] == 22
    assert len(report["subsystems"]) == 22
    for sub in report["subsystems"]:
        assert {"id", "name", "category", "status", "last_run", "next_run", "root_cause", "recovery_action"} <= set(sub.keys())

    client = APIClient()
    client.force_authenticate(user=viewer)
    resp = client.get(f"/api/v1/automation/health/?workspace={ws.id}")
    assert resp.status_code == 200
    assert resp.data["counts"]["total"] == 22

    # Viewer cannot run connection tests or toggle media library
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
    assert run_safe_connection_tests(ws, include_live_probes=False)["live_probes"] is False


@pytest.mark.django_db
def test_cuelinks_channel_alert_dedupe_and_no_hardcoded_ids():
    ws, _, _ = _setup_workspace("v7-cuelinks")
    net, _ = AffiliateNetwork.objects.get_or_create(slug="cuelinks", defaults={"name": "Cuelinks", "region": "IN"})
    AffiliateAccount.objects.create(
        workspace=ws,
        network=net,
        account_label="Cuelinks Main",
        partner_tag="env-configured-tag",
    )
    with override_settings(CUELINKS_API_KEY="test-key", DRY_RUN=True):
        with patch("apps.commerce.connectors.cuelinks.CuelinksClient") as mock_cls, patch(
            "apps.commerce.connectors.cuelinks.send_workspace_telegram_message", return_value=True
        ) as mock_tg:
            mock_cls.return_value.test_connection.return_value = {
                "connected": False,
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
    ws, _, _ = _setup_workspace("v7-tg")
    with patch("apps.commerce.intake_v4._send_tg_reply", return_value=True) as mock_reply:
        assert handle_telegram_v4_command("/start", workspace=ws, actor_chat_id="987654321", actor_username="owner")
        assert handle_telegram_v4_command("/health", workspace=ws, actor_chat_id="987654321", actor_username="owner")
        assert handle_telegram_v4_command("/quotas", workspace=ws, actor_chat_id="987654321", actor_username="owner")
        assert handle_telegram_v4_command("/categories", workspace=ws, actor_chat_id="987654321", actor_username="owner")
        assert handle_telegram_v4_command("/pause", workspace=ws, actor_chat_id="987654321", actor_username="owner")
        ws.refresh_from_db()
        assert ws.global_pause is True
        assert handle_telegram_v4_command("/resume", workspace=ws, actor_chat_id="987654321", actor_username="owner")
        ws.refresh_from_db()
        assert ws.global_pause is False

        # Wrong phrase on /dryrun_off keeps live disabled
        handle_telegram_v4_command("/dryrun_off WRONG", workspace=ws, actor_chat_id="987654321", actor_username="owner")
        cfg = OrganicContentConfig.objects.get(workspace=ws)
        assert cfg.live_publishing_enabled is False

        # Unauthorized chat is denied
        handle_telegram_v4_command("/pause", workspace=ws, actor_chat_id="111000999", actor_username="intruder")
        ws.refresh_from_db()
        assert ws.global_pause is False
        assert mock_reply.call_count >= 7
