"""Regression tests for independent Instagram Organic Content Mode & Meta HTTP 400 fixes."""
from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings

from apps.accounts.models import Workspace, WorkspaceMember
from apps.analytics.models import NotificationChannel
from apps.automation.models import OrganicContentConfig, OrganicContentPost
from apps.automation.organic_planner import (
    ORGANIC_CATEGORIES,
    ORGANIC_TOPIC_LIBRARY,
    build_organic_post_draft,
    evaluate_organic_quality_gate,
)
from apps.automation.organic_service import (
    configure_organic_mode,
    ensure_daily_organic_plan,
    generate_organic_post,
    get_organic_analytics,
)
from apps.automation.publisher import (
    check_media_url_accessibility,
    classify_meta_error,
    normalize_instagram_image_url,
    publish_organic_post_to_instagram,
    reconcile_uncertain_meta_publish,
    validate_meta_token_live,
)
from apps.commerce.intake_v4 import handle_telegram_v4_command
from apps.publishing.models import SocialAccountConnection

User = get_user_model()


def _make_workspace_with_owner(slug: str = "org-test", chat_id: str = "999888777"):
    owner = User.objects.create_user(email=f"{slug}@example.com", password="pw")
    ws = Workspace.objects.create(
        name=f"WS {slug}",
        slug=f"ws-{slug}",
        owner=owner,
        global_pause=False,
    )
    WorkspaceMember.objects.create(workspace=ws, user=owner, role=WorkspaceMember.Role.OWNER, is_active=True)
    NotificationChannel.objects.create(
        workspace=ws,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        is_enabled=True,
        destination_id=chat_id,
    )
    return ws, owner


def _make_ig_connection(ws: Workspace):
    conn = SocialAccountConnection.objects.create(
        workspace=ws,
        provider=SocialAccountConnection.Provider.INSTAGRAM,
        external_account_id="17841400000000001",
        username="ismaa_products24l7",
        status=SocialAccountConnection.Status.CONNECTED,
        can_publish=True,
        is_selected=True,
    )
    conn.set_access_token("EAA_TEST_TOKEN_VALUE")
    conn.save()
    return conn


def test_planner_covers_all_8_categories_and_blocks_fabricated_claims():
    categories_present = {t["category"] for t in ORGANIC_TOPIC_LIBRARY}
    assert set(ORGANIC_CATEGORIES).issubset(categories_present)

    draft_en = build_organic_post_draft(language="en", content_format="carousel")
    assert draft_en["quality_passed"] is True
    assert len(draft_en["script_slides"]) >= 4

    draft_ta = build_organic_post_draft(language="ta", content_format="reel")
    assert draft_ta["quality_passed"] is True
    assert any("\u0b80" <= ch <= "\u0bff" for ch in draft_ta["caption"])

    bad_payload = dict(draft_en)
    bad_payload["caption"] = "Amazing deal! Buy now for ₹999 flat 50% off with 4.8/5 stars!"
    gate = evaluate_organic_quality_gate(bad_payload)
    assert gate["passed"] is False
    assert len(gate["errors"]) >= 2


def test_cloudinary_png_normalization_and_meta_error_classification():
    png_url = "https://res.cloudinary.com/demo/image/upload/v123/affiliatepilot/slide_01.png"
    assert normalize_instagram_image_url(png_url) == (
        "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/v123/affiliatepilot/slide_01.jpg"
    )
    already_jpg = "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/v123/slide_01.jpg"
    assert normalize_instagram_image_url(already_jpg) == already_jpg

    assert classify_meta_error({"code": 9007, "error_subcode": 2207027})["category"] == "container_not_ready"
    assert classify_meta_error({"code": 190})["category"] == "token_invalid"
    assert classify_meta_error({"code": 200})["category"] == "permission_missing"
    assert classify_meta_error({"code": 9})["category"] == "rate_limit"
    assert classify_meta_error({"code": 36003, "error_subcode": 2207009})["category"] == "media_invalid"


@patch("apps.automation.publisher.requests.head")
def test_media_url_accessibility_rejects_png_and_accepts_jpeg(mock_head):
    png_resp = MagicMock(status_code=200, headers={"Content-Type": "image/png", "Content-Length": "4096"})
    mock_head.return_value = png_resp
    res_bad = check_media_url_accessibility("https://res.cloudinary.com/demo/image/upload/test.png", expected_kind="image")
    assert res_bad["ok"] is False

    jpg_resp = MagicMock(status_code=200, headers={"Content-Type": "image/jpeg", "Content-Length": "120000"})
    mock_head.return_value = jpg_resp
    res_ok = check_media_url_accessibility("https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/test.jpg", expected_kind="image")
    assert res_ok["ok"] is True


@pytest.mark.django_db
def test_independent_planning_with_zero_products_and_idempotency():
    ws, _ = _make_workspace_with_owner("zero-prod")
    plan1 = ensure_daily_organic_plan(ws, target_date_ist=date(2027, 1, 15), enqueue_render=False)
    assert plan1["planned_count"] == 3
    plan2 = ensure_daily_organic_plan(ws, target_date_ist=date(2027, 1, 15), enqueue_render=False)
    assert plan2["planned_count"] == 0
    assert OrganicContentPost.objects.filter(workspace=ws).count() == 3
    assert all(p.is_dry_run for p in OrganicContentPost.objects.filter(workspace=ws))


@pytest.mark.django_db
def test_owner_only_live_authorization_and_dry_run_never_published():
    ws, owner = _make_workspace_with_owner("owner-gate")
    _make_ig_connection(ws)

    # Admin without owner role cannot authorize live
    denied = configure_organic_mode(
        ws,
        {"enabled": True, "live_publishing_enabled": True, "confirmation_phrase": OrganicContentConfig.LIVE_CONFIRMATION_PHRASE},
        actor_user=owner,
        actor_role="admin",
    )
    assert denied["ok"] is False

    # Owner without exact phrase cannot authorize live
    denied_phrase = configure_organic_mode(
        ws,
        {"enabled": True, "live_publishing_enabled": True, "confirmation_phrase": "yes"},
        actor_user=owner,
        actor_role="owner",
    )
    assert denied_phrase["ok"] is False

    # Dry-run must NEVER mark post as published
    gen = generate_organic_post(ws, content_format="carousel", language="en", enqueue_render=False)
    post = gen["post"]
    post.media_urls = [
        "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/s1.jpg",
        "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/s2.jpg",
    ]
    post.save(update_fields=["media_urls"])
    dry = publish_organic_post_to_instagram(post, dry_run_override=True)
    assert dry["ok"] is True
    assert dry["published_to_meta"] is False
    post.refresh_from_db()
    assert post.status != OrganicContentPost.Status.PUBLISHED
    assert post.platform_post_id == ""


@pytest.mark.django_db
@override_settings(
    DRY_RUN=False,
    ALLOW_LIVE_PUBLISHING=True,
    ENABLE_SCHEDULED_LIVE_PUBLISHING=True,
    AUTOMATION_ENABLED=True,
)
@patch("apps.automation.publisher.requests.get")
@patch("apps.automation.publisher.requests.post")
@patch("apps.automation.publisher.requests.head")
def test_live_carousel_publish_and_reconciliation(mock_head, mock_post, mock_get):
    ws, owner = _make_workspace_with_owner("live-carousel")
    conn = _make_ig_connection(ws)
    configure_organic_mode(
        ws,
        {"enabled": True, "live_publishing_enabled": True, "confirmation_phrase": OrganicContentConfig.LIVE_CONFIRMATION_PHRASE},
        actor_user=owner,
        actor_role="owner",
    )
    post = generate_organic_post(ws, content_format="carousel", language="en", enqueue_render=False)["post"]
    post.is_dry_run = False
    post.media_urls = [
        "https://res.cloudinary.com/demo/image/upload/v1/s1.png",
        "https://res.cloudinary.com/demo/image/upload/v1/s2.png",
    ]
    post.save(update_fields=["is_dry_run", "media_urls"])

    mock_head.return_value = MagicMock(status_code=200, headers={"Content-Type": "image/jpeg", "Content-Length": "90000"})
    mock_get.side_effect = [
        MagicMock(status_code=200, content=b"{}", json=lambda: {"id": "17841400000000001", "username": "ismaa_products24l7"}),
        MagicMock(status_code=200, content=b"{}", json=lambda: {"data": [{"quota_usage": 2, "config": {"quota_total": 50}}]}),
        MagicMock(status_code=200, content=b"{}", json=lambda: {"status_code": "FINISHED", "status": "ok"}),
        MagicMock(status_code=200, content=b"{}", json=lambda: {"permalink": "https://www.instagram.com/p/ABC123/"}),
    ]
    mock_post.side_effect = [
        MagicMock(status_code=200, json=lambda: {"id": "child_1"}),
        MagicMock(status_code=200, json=lambda: {"id": "child_2"}),
        MagicMock(status_code=200, json=lambda: {"id": "parent_99"}),
        MagicMock(status_code=200, json=lambda: {"id": "ig_media_777"}),
    ]

    res = publish_organic_post_to_instagram(post, poll_interval_seconds=0, max_poll_attempts=2)
    assert res["ok"] is True
    assert res["platform_post_id"] == "ig_media_777"
    assert res["published_url"] == "https://www.instagram.com/p/ABC123/"

    # Verify reconciliation matches caption cleanly
    mock_get.side_effect = [
        MagicMock(status_code=200, content=b"{}", json=lambda: {"status_code": "PUBLISHED", "status": "ok"}),
        MagicMock(status_code=200, content=b"{}", json=lambda: {"data": [{"id": "ig_media_777", "caption": post.caption, "permalink": "https://www.instagram.com/p/ABC123/"}]}),
    ]
    rec = reconcile_uncertain_meta_publish(conn, "parent_99", post.caption)
    assert rec["published"] is True
    assert rec["platform_post_id"] == "ig_media_777"

    an = get_organic_analytics(ws)
    assert an["live_published_count"] == 1
    assert an["reach"] is None  # never fabricated


@pytest.mark.django_db
def test_telegram_organic_commands_and_rbac():
    ws, owner = _make_workspace_with_owner("tg-org", chat_id="555444333")
    r_on = handle_telegram_v4_command("555444333", "/autopilot_on", actor_user=owner)
    assert r_on["ok"] is True and "DRY_RUN" in r_on["reply"]

    r_gen = handle_telegram_v4_command("555444333", "/generate reel ta", actor_user=owner)
    assert r_gen["ok"] is True

    r_q = handle_telegram_v4_command("555444333", "/queue", actor_user=owner)
    assert r_q["ok"] is True and r_q["count"] >= 1

    r_an = handle_telegram_v4_command("555444333", "/analytics", actor_user=owner)
    assert r_an["ok"] is True and "Unavailable" in r_an["reply"]

    r_status = handle_telegram_v4_command("555444333", "/status", actor_user=owner)
    assert r_status["ok"] is True and "Organic Content Mode: ON" in r_status["reply"]

    r_off = handle_telegram_v4_command("555444333", "/autopilot_off", actor_user=owner)
    assert r_off["ok"] is True
    assert OrganicContentConfig.objects.get(workspace=ws).enabled is False


@pytest.mark.django_db
def test_organic_video_dispatch_without_project_id_and_while_affiliate_paused():
    import uuid
    from apps.automation.models import AutomationJob
    from apps.automation.queue import (
        claim_job_by_id,
        collect_render_dispatch_plan,
        mark_job_dispatched,
    )

    # Workspace simulates default production state: Affiliate automation OFF, global_pause ON
    ws, owner = _make_workspace_with_owner("org-dispatch", chat_id="777666555")
    ws.global_pause = True
    ws.automation_enabled = False
    ws.save(update_fields=["global_pause", "automation_enabled"])

    configure_organic_mode(ws, {"enabled": True, "live_publishing_enabled": False}, actor_user=owner, actor_role="owner")
    plan = ensure_daily_organic_plan(ws, target_date_ist=date(2027, 1, 16), enqueue_render=True)
    assert plan["planned_count"] == 3

    video_jobs = list(
        AutomationJob.objects.filter(
            workspace=ws,
            job_type=AutomationJob.JobType.RENDER_VIDEO,
            payload__mode="organic",
        )
    )
    assert len(video_jobs) == 2
    for vj in video_jobs:
        assert not vj.payload.get("project_id")

    # Scheduler discovers all 3 organic jobs (1 carousel image + 2 Reels) without product_id or project_id
    dispatch_plan = collect_render_dispatch_plan(max_dispatches=5)
    assert dispatch_plan["queued_organic_render_jobs"] == 3
    assert len(dispatch_plan["candidates"]) == 3

    vid_cand = next(c for c in dispatch_plan["candidates"] if c["job_type"] == AutomationJob.JobType.RENDER_VIDEO)
    assert vid_cand["workflow"] == "video-render.yml"
    assert "project_id" not in vid_cand["inputs"]
    uuid.UUID(vid_cand["inputs"]["job_id"])  # valid UUID required by video-render.yml

    img_cand = next(c for c in dispatch_plan["candidates"] if c["job_type"] == AutomationJob.JobType.RENDER_IMAGE)
    assert img_cand["workflow"] == "image-render.yml"
    uuid.UUID(img_cand["inputs"]["job_id"])

    # Marking dispatched deduplicates subsequent scheduler ticks within cooldown
    mark_job_dispatched(vid_cand["job_id"], dispatcher="github-actions-schedule")
    second_plan = collect_render_dispatch_plan(max_dispatches=5)
    assert all(c["job_id"] != vid_cand["job_id"] for c in second_plan["candidates"])
    assert any(
        s["job_id"] == vid_cand["job_id"] and s["reason"] == "dispatch_cooldown_active"
        for s in second_plan["skipped"]
    )

    # Active organic job can be claimed by GitHub Actions worker even while Affiliate global_pause=True
    claimed = claim_job_by_id(vid_cand["job_id"], worker_id="gha-vid-test")
    assert claimed is not None
    assert claimed.attempt_count == 1
    assert claimed.status == AutomationJob.Status.RUNNING

    # When Organic Mode is disabled, remaining queued organic jobs are NOT dispatched or claimed
    configure_organic_mode(ws, {"enabled": False}, actor_user=owner, actor_role="owner")
    paused_plan = collect_render_dispatch_plan(max_dispatches=5)
    assert all(c["workspace_id"] != str(ws.id) for c in paused_plan["candidates"])
    assert any(s["reason"] == "organic_mode_disabled" for s in paused_plan["skipped"])


@pytest.mark.django_db
def test_organic_retry_backoff_stale_recovery_and_separate_quotas():
    from datetime import timedelta
    from django.utils import timezone
    from apps.automation.models import AutomationJob
    from apps.automation.queue import (
        collect_render_dispatch_plan,
        record_job_failure,
        recover_stale_jobs,
    )

    ws, owner = _make_workspace_with_owner("org-retry", chat_id="666555444")
    ws.max_reels_per_day = 1
    ws.save(update_fields=["max_reels_per_day"])
    configure_organic_mode(ws, {"enabled": True, "max_reels_per_day": 2}, actor_user=owner, actor_role="owner")

    # Fill Affiliate daily Reel quota (1/1) — must NOT starve Organic Reel quota (0/2)
    AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_VIDEO,
        idempotency_key=f"aff-reel-{ws.id}",
        status=AutomationJob.Status.COMPLETED,
        payload={"project_id": "aff-proj-1"},
    )

    gen = generate_organic_post(ws, content_format="reel", language="ta", enqueue_render=True)
    org_job = AutomationJob.objects.get(id=gen["render_job_id"])
    plan = collect_render_dispatch_plan(max_dispatches=5)
    assert any(c["job_id"] == str(org_job.id) for c in plan["candidates"])

    # Simulate stale worker lease expiring -> automatic recovery re-queues with backoff
    org_job.status = AutomationJob.Status.RUNNING
    org_job.attempt_count = 1
    org_job.lease_expires_at = timezone.now() - timedelta(minutes=5)
    org_job.save(update_fields=["status", "attempt_count", "lease_expires_at"])

    assert recover_stale_jobs() == 1
    org_job.refresh_from_db()
    assert org_job.status == AutomationJob.Status.QUEUED
    assert org_job.scheduled_for > timezone.now()

    # Bounded backoff skips job until retry delay expires
    backoff_plan = collect_render_dispatch_plan(max_dispatches=5)
    assert any(
        s["job_id"] == str(org_job.id) and s["reason"] == "retry_backoff_or_future_schedule"
        for s in backoff_plan["skipped"]
    )

    # Exceeding max_retries transitions cleanly to FAILED
    org_job.attempt_count = org_job.max_retries
    record_job_failure(org_job, "FFmpegError", "Simulated failure")
    org_job.refresh_from_db()
    assert org_job.status == AutomationJob.Status.FAILED


@pytest.mark.django_db
@override_settings(
    WORKER_SERVICE_TOKEN="test-worker-service-token",
    GITHUB_ACTIONS_TOKEN="test-only-dispatch-token",
    GITHUB_REPOSITORY="owner/affiliatepilot",
    DRY_RUN=True,
    ALLOW_LIVE_PUBLISHING=False,
    ENABLE_SCHEDULED_LIVE_PUBLISHING=False,
    AUTOMATION_ENABLED=False,
)
@patch("apps.automation.queue.requests.post")
@patch("apps.automation.organic_service.send_workspace_telegram_message", return_value=True)
def test_worker_tick_dispatches_organic_reel_and_exposes_diagnostics(mock_tg, mock_gh_post):
    from rest_framework.test import APIClient
    from apps.automation.models import AutomationJob

    mock_gh_post.return_value = MagicMock(status_code=204)
    ws, owner = _make_workspace_with_owner("org-tick", chat_id="333222111")
    ws.global_pause = True
    ws.automation_enabled = False
    ws.save(update_fields=["global_pause", "automation_enabled"])

    configure_organic_mode(ws, {"enabled": True, "live_publishing_enabled": False}, actor_user=owner, actor_role="owner")
    gen = generate_organic_post(ws, content_format="reel", language="ta", enqueue_render=True)
    job = AutomationJob.objects.get(id=gen["render_job_id"])

    client = APIClient()
    resp = client.post(
        "/api/v1/automation/worker/tick/",
        {"worker_id": "github-actions-schedule", "execute_publishing_jobs": False},
        format="json",
        HTTP_X_WORKER_TOKEN="test-worker-service-token",
    )
    assert resp.status_code == 200
    body = resp.json()
    diag = body["scheduler_diagnostics"]
    assert diag["queued_organic_render_jobs"] >= 1
    assert diag["dispatch_attempts"] >= 1
    assert diag["successful_dispatches"] >= 1
    assert diag["github_dispatch_configured"] is True
    assert any(
        d["job_id"] == str(job.id) and d["workflow"] == "video-render.yml"
        for d in body["dispatched_render_jobs"]
    )
    # Telegram notified for rendering started & planned; no live Instagram publish occurred
    assert mock_tg.called
    assert OrganicContentPost.objects.filter(workspace=ws, status=OrganicContentPost.Status.PUBLISHED).count() == 0


@pytest.mark.django_db
@override_settings(
    DRY_RUN=False,
    ALLOW_LIVE_PUBLISHING=True,
    ENABLE_SCHEDULED_LIVE_PUBLISHING=True,
    AUTOMATION_ENABLED=True,
)
@patch("apps.automation.organic_service.send_workspace_telegram_message", return_value=True)
def test_delayed_scheduler_skips_expired_live_organic_post(mock_tg):
    from datetime import timedelta
    from django.utils import timezone
    from apps.automation.organic_service import run_organic_autopilot_tick

    ws, owner = _make_workspace_with_owner("org-expired", chat_id="111222333")
    configure_organic_mode(
        ws,
        {"enabled": True, "live_publishing_enabled": True, "confirmation_phrase": OrganicContentConfig.LIVE_CONFIRMATION_PHRASE},
        actor_user=owner,
        actor_role="owner",
    )
    post = generate_organic_post(
        ws,
        content_format="reel",
        language="en",
        scheduled_for=timezone.now() - timedelta(hours=4),
        enqueue_render=False,
    )["post"]
    post.is_dry_run = False
    post.status = OrganicContentPost.Status.READY
    post.media_urls = ["https://res.cloudinary.com/demo/video/upload/v1/reel.mp4"]
    post.save(update_fields=["is_dry_run", "status", "media_urls"])

    res = run_organic_autopilot_tick(workspace_id=str(ws.id))
    post.refresh_from_db()
    assert post.status == OrganicContentPost.Status.SKIPPED
    assert "expired" in post.last_error.lower()
    assert len(res["results"][0]["expired_skipped"]) == 1


@pytest.mark.django_db
@override_settings(
    WORKER_SERVICE_TOKEN="test-worker-token-500-fix",
    GITHUB_ACTIONS_TOKEN="test-only-gh-token-500-fix",
    GITHUB_REPOSITORY="owner/affiliatepilot",
    DRY_RUN=True,
    ALLOW_LIVE_PUBLISHING=False,
    ENABLE_SCHEDULED_LIVE_PUBLISHING=False,
    AUTOMATION_ENABLED=False,
)
@patch("apps.automation.queue.requests.post")
@patch("apps.automation.organic_service.send_workspace_telegram_message", return_value=True)
def test_worker_tick_dispatches_three_organic_jobs_dedupes_and_avoids_outer_join_lock(mock_tg, mock_gh_post):
    import json
    import uuid
    from rest_framework.test import APIClient
    from apps.automation.models import AutomationJob
    from apps.automation.queue import PUBLISHING_JOB_TYPES, claim_next_job

    mock_gh_post.return_value = MagicMock(status_code=204)
    ws, owner = _make_workspace_with_owner("org-3jobs", chat_id="444333222")
    ws.global_pause = True
    ws.automation_enabled = False
    ws.save(update_fields=["global_pause", "automation_enabled"])

    configure_organic_mode(ws, {"enabled": True, "live_publishing_enabled": False}, actor_user=owner, actor_role="owner")
    plan = ensure_daily_organic_plan(ws, target_date_ist=date(2027, 1, 20), enqueue_render=True)
    assert plan["planned_count"] == 3

    jobs = list(AutomationJob.objects.filter(workspace=ws, payload__mode="organic"))
    assert len(jobs) == 3
    assert sum(1 for j in jobs if j.job_type == AutomationJob.JobType.RENDER_IMAGE) == 1
    assert sum(1 for j in jobs if j.job_type == AutomationJob.JobType.RENDER_VIDEO) == 2
    assert all(j.attempt_count == 0 and not j.payload.get("project_id") for j in jobs)

    # Claiming publishing jobs must succeed cleanly without joining OrganicContentConfig
    assert claim_next_job("test-pub-worker", job_types=PUBLISHING_JOB_TYPES, include_future_manual_dry_run=True) is None

    # First authenticated tick dispatches all 3 organic jobs (1 image + 2 video without project_id)
    client = APIClient()
    resp1 = client.post(
        "/api/v1/automation/worker/tick/",
        {"worker_id": "github-actions-schedule", "run_daily_automation": False},
        format="json",
        HTTP_X_WORKER_TOKEN="test-worker-token-500-fix",
        HTTP_X_REQUEST_ID="req-3jobs-01",
    )
    assert resp1.status_code == 200
    body1 = resp1.json()
    json.dumps(body1)  # strictly JSON serializable
    assert body1["ok"] is True
    assert body1["request_id"] == "req-3jobs-01"
    diag1 = body1["scheduler_diagnostics"]
    assert diag1["queued_organic_render_jobs"] == 3
    assert diag1["successful_dispatches"] == 3
    assert diag1["failed_dispatches"] == 0
    for d in body1["dispatched_render_jobs"]:
        uuid.UUID(d["inputs"]["job_id"])
        assert "project_id" not in d["inputs"]

    # Immediate second tick prevents duplicate dispatches via cooldown
    resp2 = client.post(
        "/api/v1/automation/worker/tick/",
        {"worker_id": "github-actions-schedule", "run_daily_automation": False},
        format="json",
        HTTP_X_WORKER_TOKEN="test-worker-token-500-fix",
    )
    assert resp2.status_code == 200
    body2 = resp2.json()
    assert body2["scheduler_diagnostics"]["successful_dispatches"] == 0
    assert body2["scheduler_diagnostics"]["skipped_count"] >= 3
    assert any(s["reason"] == "dispatch_cooldown_active" for s in body2["scheduler_diagnostics"]["skipped_jobs"])


@pytest.mark.django_db
@override_settings(
    WORKER_SERVICE_TOKEN="test-worker-token-err",
    GITHUB_ACTIONS_TOKEN="test-only-gh-token-err",
    GITHUB_REPOSITORY="owner/affiliatepilot",
    DRY_RUN=True,
    STRICT_FREE_MODE=True,
)
@patch("apps.automation.organic_service.send_workspace_telegram_message", return_value=True)
def test_worker_tick_isolates_single_dispatch_failure_and_reports_fatal_stage_errors(mock_tg):
    from rest_framework.test import APIClient
    from apps.automation.models import AutomationJob

    ws, owner = _make_workspace_with_owner("org-err", chat_id="222111000")
    ws.global_pause = True
    ws.automation_enabled = False
    ws.save(update_fields=["global_pause", "automation_enabled"])

    configure_organic_mode(ws, {"enabled": True, "live_publishing_enabled": False}, actor_user=owner, actor_role="owner")
    ensure_daily_organic_plan(ws, target_date_ist=date(2027, 1, 21), enqueue_render=True)

    client = APIClient()
    # 1. Single failing dispatch candidate must not block remaining eligible jobs
    call_count = {"n": 0}

    def _flaky_dispatch(workflow, inputs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise RuntimeError("Transient timeout token=super_secret_val")
        return True, "dispatched"

    with patch("apps.automation.views.dispatch_github_workflow", side_effect=_flaky_dispatch):
        resp_partial = client.post(
            "/api/v1/automation/worker/tick/",
            {"worker_id": "github-actions-schedule", "run_daily_automation": False},
            format="json",
            HTTP_X_WORKER_TOKEN="test-worker-token-err",
        )
    assert resp_partial.status_code == 200
    body_partial = resp_partial.json()
    assert body_partial["scheduler_diagnostics"]["successful_dispatches"] == 2
    assert body_partial["scheduler_diagnostics"]["failed_dispatches"] == 1
    failed_entry = body_partial["dispatch_candidates"][0]
    assert "super_secret_val" not in failed_entry["reason"]
    assert "[REDACTED]" in failed_entry["reason"]

    # 2. Fatal scheduler stage exception returns HTTP 500 with safe redacted JSON diagnostics
    with patch(
        "apps.automation.views.collect_render_dispatch_plan",
        side_effect=RuntimeError("db error access_token=leak_attempt"),
    ):
        resp_500 = client.post(
            "/api/v1/automation/worker/tick/",
            {"worker_id": "github-actions-schedule", "run_daily_automation": False},
            format="json",
            HTTP_X_WORKER_TOKEN="test-worker-token-err",
            HTTP_X_REQUEST_ID="req-fatal-01",
        )
    assert resp_500.status_code == 500
    err_body = resp_500.json()
    assert err_body["ok"] is False
    assert err_body["request_id"] == "req-fatal-01"
    assert err_body["failed_stage"] == "collect_render_dispatch_plan"
    assert err_body["error_code"] == "RuntimeError"
    assert "leak_attempt" not in err_body["detail"]
    assert "[REDACTED]" in err_body["detail"]

    # 3. Non-serializable object in response payload fails loudly with serialize_response stage
    with patch(
        "apps.automation.campaign.run_due_daily_automation_ticks",
        return_value={"bad": object()},
    ):
        resp_ser = client.post(
            "/api/v1/automation/worker/tick/",
            {"worker_id": "github-actions-schedule", "execute_publishing_jobs": False, "dispatch_render_jobs": False},
            format="json",
            HTTP_X_WORKER_TOKEN="test-worker-token-err",
        )
    assert resp_ser.status_code == 500
    assert resp_ser.json()["failed_stage"] == "serialize_response"
    assert resp_ser.json()["error_code"] == "TypeError"

    # Existing jobs remain preserved safely in DB
    assert AutomationJob.objects.filter(workspace=ws, payload__mode="organic").count() == 3


@pytest.mark.django_db
def test_claim_next_job_uses_separate_organic_query_instead_of_outer_join():
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from apps.automation.queue import claim_next_job

    ws, owner = _make_workspace_with_owner("org-nojoin", chat_id="123456789")
    ws.global_pause = True
    ws.save(update_fields=["global_pause"])
    configure_organic_mode(ws, {"enabled": True, "live_publishing_enabled": False}, actor_user=owner, actor_role="owner")
    generate_organic_post(ws, content_format="reel", language="en", enqueue_render=True)

    with CaptureQueriesContext(connection) as ctx:
        claimed = claim_next_job("test-nojoin-worker")

    assert claimed is not None
    # Verify no SQL query locks or outer-joins organiccontentconfig alongside automationjob
    for q in ctx.captured_queries:
        sql_low = q["sql"].lower()
        if "automation_automationjob" in sql_low and "for update" in sql_low:
            assert "outer join" not in sql_low
            assert "organiccontentconfig" not in sql_low


def test_secret_sanitizing_log_filter_redacts_tokens():
    import logging
    from apps.core.logging_utils import SecretSanitizingFilter

    filt = SecretSanitizingFilter()
    rec = logging.LogRecord(
        name="apps.automation.views",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Failed bearer eyJhbGciOiJIUzI1NiJ9 token=abc123 api_key=xyz987",
        args=(),
        exc_info=None,
    )
    assert filt.filter(rec) is True
    assert "eyJhbGciOiJIUzI1NiJ9" not in rec.msg
    assert "abc123" not in rec.msg
    assert "xyz987" not in rec.msg
    assert "[REDACTED]" in rec.msg


@pytest.mark.django_db
@override_settings(
    DRY_RUN=True,
    ALLOW_LIVE_PUBLISHING=False,
    ENABLE_SCHEDULED_LIVE_PUBLISHING=False,
    AUTOMATION_ENABLED=False,
)
@patch("apps.automation.organic_service.send_workspace_telegram_message", return_value=True)
def test_twenty_consecutive_scheduler_ticks_send_only_one_combined_preview_per_post(mock_tg):
    from datetime import timedelta
    from django.utils import timezone
    from apps.analytics.models import Notification
    from apps.automation.models import OrganicNotificationDelivery
    from apps.automation.organic_service import run_organic_autopilot_tick

    ws, owner = _make_workspace_with_owner("org-20ticks", chat_id="888777666")
    _make_ig_connection(ws)
    configure_organic_mode(ws, {"enabled": True, "live_publishing_enabled": False}, actor_user=owner, actor_role="owner")

    # Pre-plan today's slots so planning notifications are isolated from our two READY posts
    ensure_daily_organic_plan(ws, target_date_ist=timezone.now().date(), enqueue_render=False)
    mock_tg.reset_mock()

    reel = generate_organic_post(
        ws,
        content_format="reel",
        language="ta",
        scheduled_for=timezone.now() - timedelta(minutes=10),
        enqueue_render=False,
    )["post"]
    reel.status = OrganicContentPost.Status.READY
    reel.media_urls = ["https://res.cloudinary.com/demo/video/upload/v1/reel_ta.mp4"]
    reel.save(update_fields=["status", "media_urls"])

    carousel = generate_organic_post(
        ws,
        content_format="carousel",
        language="en",
        scheduled_for=timezone.now() - timedelta(minutes=5),
        enqueue_render=False,
    )["post"]
    carousel.status = OrganicContentPost.Status.READY
    carousel.media_urls = [
        "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/c1.jpg",
        "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/c2.jpg",
    ]
    carousel.save(update_fields=["status", "media_urls"])

    for _ in range(20):
        run_organic_autopilot_tick(workspace_id=str(ws.id))

    # Exactly 1 combined preview Telegram notification per post (not 20, not 2x per post)
    preview_deliveries = OrganicNotificationDelivery.objects.filter(
        workspace=ws,
        event_type="render_completed_preview",
        delivered_telegram=True,
        suppressed=False,
    )
    assert preview_deliveries.count() == 2
    assert set(preview_deliveries.values_list("organic_post_id", flat=True)) == {reel.id, carousel.id}

    # No separate legacy "Ready (DRY_RUN)" spam alerts were sent
    assert not Notification.objects.filter(workspace=ws, title__contains="Ready (DRY_RUN)").exists()

    # Diagnostics notification markers survived all 20 publish_organic_post_to_instagram dry-run saves
    reel.refresh_from_db()
    carousel.refresh_from_db()
    assert reel.diagnostics.get("mode") == "dry_run"
    assert reel.diagnostics.get("notifications", {}).get("render_completed_preview")
    assert carousel.diagnostics.get("mode") == "dry_run"
    assert carousel.diagnostics.get("notifications", {}).get("render_completed_preview")

    # Confirm Telegram mock received only 1 preview message per post across all 20 ticks
    sent_bodies = [call.args[1] for call in mock_tg.call_args_list]
    assert sum(1 for b in sent_bodies if "reel_ta.mp4" in b) == 1
    assert sum(1 for b in sent_bodies if "c1.jpg" in b) == 1


@pytest.mark.django_db(transaction=True)
@patch("apps.automation.organic_service.send_workspace_telegram_message", return_value=True)
def test_concurrent_notification_claims_and_legacy_suppression(mock_tg):
    from concurrent.futures import ThreadPoolExecutor
    from django.db import IntegrityError, OperationalError, close_old_connections, connection, transaction
    from apps.analytics.models import Notification
    from apps.automation.models import OrganicNotificationDelivery
    from apps.automation.organic_service import _send_combined_preview_notification

    ws, _ = _make_workspace_with_owner("org-concurrent", chat_id="101010101")
    post_new = generate_organic_post(ws, content_format="reel", language="en", enqueue_render=False)["post"]
    post_new.status = OrganicContentPost.Status.READY
    post_new.media_urls = ["https://res.cloudinary.com/demo/video/upload/v1/new_reel.mp4"]
    post_new.save(update_fields=["status", "media_urls"])

    # Simulate concurrent workers attempting to emit the exact same notification
    def _attempt(_):
        close_old_connections()
        try:
            return _send_combined_preview_notification(ws, post_new)
        except OperationalError:
            return {"claimed": False, "delivered": False, "suppressed": True, "reason": "db_locked"}
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_attempt, range(6)))

    delivered_count = sum(1 for r in results if r.get("delivered"))
    assert delivered_count == 1
    assert mock_tg.call_count == 1
    assert OrganicNotificationDelivery.objects.filter(organic_post=post_new, event_type="render_completed_preview").count() == 1

    # Unique DB constraint strictly blocks duplicate dedupe_key rows
    existing = OrganicNotificationDelivery.objects.get(organic_post=post_new, event_type="render_completed_preview")
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            OrganicNotificationDelivery.objects.create(
                workspace=ws,
                organic_post=post_new,
                event_type="render_completed_preview",
                dedupe_key=existing.dedupe_key,
                title="Duplicate test",
            )

    # Pre-existing legacy Notification row suppresses replay on deploy without calling Telegram
    mock_tg.reset_mock()
    post_legacy = generate_organic_post(ws, content_format="reel", language="ta", enqueue_render=False)["post"]
    post_legacy.status = OrganicContentPost.Status.READY
    post_legacy.media_urls = ["https://res.cloudinary.com/demo/video/upload/v1/old_reel.mp4"]
    post_legacy.save(update_fields=["status", "media_urls"])
    Notification.objects.create(
        workspace=ws,
        event_type="organic.autopilot",
        severity="success",
        title="Organic Reel Render Completed",
        message=f"{post_legacy.topic_title} (TA)\nPreview: https://res.cloudinary.com/demo/video/upload/v1/old_reel.mp4",
        delivered_telegram=True,
    )

    suppressed_res = _send_combined_preview_notification(ws, post_legacy)
    assert suppressed_res["suppressed"] is True
    assert suppressed_res["delivered"] is False
    assert suppressed_res["reason"] == "legacy_already_delivered"
    assert mock_tg.call_count == 0
    ledger_legacy = OrganicNotificationDelivery.objects.get(organic_post=post_legacy, event_type="render_completed_preview")
    assert ledger_legacy.suppressed is True
    assert ledger_legacy.delivered_telegram is True

    # Re-rendering post_legacy with a brand-new media URL creates a new generation and sends once
    post_legacy.media_urls = ["https://res.cloudinary.com/demo/video/upload/v2/old_reel_rerendered.mp4"]
    post_legacy.save(update_fields=["media_urls"])
    rerender_res = _send_combined_preview_notification(ws, post_legacy)
    assert rerender_res["delivered"] is True
    assert mock_tg.call_count == 1


@pytest.mark.django_db
@patch("apps.automation.organic_service.send_workspace_telegram_message", return_value=True)
def test_telegram_notification_commands_and_mute_keeps_automation_running(mock_tg):
    from datetime import timedelta
    from django.utils import timezone
    from apps.automation.models import OrganicNotificationDelivery
    from apps.automation.organic_service import run_organic_autopilot_tick

    ws, owner = _make_workspace_with_owner("org-tg-notif", chat_id="515151515")
    viewer = User.objects.create_user(email="viewer-notif@example.com", password="pw")
    WorkspaceMember.objects.create(workspace=ws, user=viewer, role=WorkspaceMember.Role.VIEWER, is_active=True)
    configure_organic_mode(ws, {"enabled": True, "live_publishing_enabled": False}, actor_user=owner, actor_role="owner")

    # Viewer cannot mute or unmute organic notifications
    denied = handle_telegram_v4_command("515151515", "/notifications_off", actor_user=viewer)
    assert denied["ok"] is False and "Insufficient role" in denied["reply"]

    # Owner mutes organic notifications
    r_off = handle_telegram_v4_command("515151515", "/notifications_off", actor_user=owner)
    assert r_off["ok"] is True and r_off["notifications_enabled"] is False

    # Planning and autopilot tick still run normally while Telegram alerts remain muted
    post = generate_organic_post(
        ws,
        content_format="carousel",
        language="en",
        scheduled_for=timezone.now() - timedelta(minutes=2),
        enqueue_render=False,
    )["post"]
    post.status = OrganicContentPost.Status.READY
    post.media_urls = [
        "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/m1.jpg",
        "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/m2.jpg",
    ]
    post.save(update_fields=["status", "media_urls"])

    run_organic_autopilot_tick(workspace_id=str(ws.id))
    assert mock_tg.call_count == 0
    assert OrganicNotificationDelivery.objects.filter(workspace=ws, suppressed=True).exists()

    # Summary reports real counts and muted state (accessible to viewer+)
    r_sum_off = handle_telegram_v4_command("515151515", "/notifications_summary", actor_user=viewer)
    assert r_sum_off["ok"] is True
    assert "OFF (MUTED)" in r_sum_off["reply"]
    assert r_sum_off["summary"]["total_suppressed"] >= 1

    # Owner re-enables notifications
    r_on = handle_telegram_v4_command("515151515", "/notifications_on", actor_user=owner)
    assert r_on["ok"] is True and r_on["notifications_enabled"] is True

    r_sum_on = handle_telegram_v4_command("515151515", "/notifications_summary", actor_user=owner)
    assert r_sum_on["ok"] is True and "Alerts: ON" in r_sum_on["reply"]


@pytest.mark.django_db
def test_publish_organic_post_preserves_existing_notification_markers_even_with_stale_instance():
    ws, _ = _make_workspace_with_owner("org-stale-diag", chat_id="303030303")
    _make_ig_connection(ws)
    post = generate_organic_post(ws, content_format="carousel", language="en", enqueue_render=False)["post"]
    post.status = OrganicContentPost.Status.READY
    post.media_urls = [
        "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/s1.jpg",
        "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/s2.jpg",
    ]
    post.diagnostics = {}
    post.save(update_fields=["status", "media_urls", "diagnostics"])

    # Simulate another worker recording a notification marker in DB while caller holds stale `post`
    stale_post = OrganicContentPost.objects.get(pk=post.pk)
    OrganicContentPost.objects.filter(pk=post.pk).update(
        diagnostics={"notifications": {"render_completed_preview": "2027-01-01T00:00:00+00:00"}}
    )

    res = publish_organic_post_to_instagram(stale_post, dry_run_override=True)
    assert res["ok"] is True and res["dry_run"] is True

    post.refresh_from_db()
    assert post.diagnostics.get("mode") == "dry_run"
    assert post.diagnostics.get("notifications", {}).get("render_completed_preview") == "2027-01-01T00:00:00+00:00"


@pytest.mark.django_db
def test_organic_notification_delivery_indexes_match_migration_0004():
    from django.db import connection
    from django.db.migrations.autodetector import MigrationAutodetector
    from django.db.migrations.loader import MigrationLoader
    from django.db.migrations.state import ProjectState
    from apps.automation.models import OrganicNotificationDelivery

    idx_map = {tuple(idx.fields): idx.name for idx in OrganicNotificationDelivery._meta.indexes}
    assert idx_map[("workspace", "event_type", "created_at")] == "automation__ws_ev_cr_orgnotif"
    assert idx_map[("organic_post", "event_type")] == "automation__post_ev_orgnotif"

    loader = MigrationLoader(connection)
    autodetector = MigrationAutodetector(
        loader.project_state(),
        ProjectState.from_apps(OrganicNotificationDelivery._meta.apps),
    )
    changes = autodetector.changes(graph=loader.graph)
    assert "automation" not in changes, f"Unexpected pending automation migrations: {changes.get('automation')}"

