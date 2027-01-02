"""Regression tests for Organic V3 render dispatch blockage, quota separation, and latest-generation-wins."""
from __future__ import annotations

from datetime import timedelta
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.utils import timezone
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User, Workspace, WorkspaceMember
from apps.automation.models import (
    AutomationJob,
    OrganicContentConfig,
    OrganicContentPost,
)
from apps.automation.organic_planner import build_organic_post_draft, ORGANIC_TOPIC_LIBRARY
from apps.automation.organic_service import (
    ensure_daily_organic_plan,
    generate_organic_post,
    regenerate_organic_post,
)
from apps.automation.queue import (
    claim_job_by_id,
    claim_next_job,
    collect_render_dispatch_plan,
    evaluate_daily_render_quota,
)
from apps.media_pipeline.worker import StaleGenerationSupersededError, _execute_organic_render_job


def _make_workspace_with_owner(slug: str) -> tuple[Workspace, User]:
    owner = User.objects.create_user(email=f"{slug}@example.com", password="pw")
    ws = Workspace.objects.create(
        name=f"WS {slug}",
        slug=slug,
        owner=owner,
        max_images_per_day=6,
        max_reels_per_day=2,
        global_pause=False,
    )
    WorkspaceMember.objects.create(workspace=ws, user=owner, role=WorkspaceMember.Role.OWNER)
    OrganicContentConfig.objects.create(
        workspace=ws,
        enabled=True,
        live_publishing_enabled=False,
        max_posts_per_day=3,
        max_reels_per_day=2,
        preferences={"renderer_version": "organic-v3"},
    )
    return ws, owner


def _make_carousel_post(ws: Workspace, *, suffix: str = "1") -> OrganicContentPost:
    draft = build_organic_post_draft(
        topic=ORGANIC_TOPIC_LIBRARY[0],
        language="en",
        content_format="carousel",
        v3_format="tip_carousel",
        variation_index=0,
    )
    return OrganicContentPost.objects.create(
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
        diagnostics={
            "requested_renderer_version": "organic-v3",
            "regeneration_count": 6,
            "media_history": [{"media_urls": ["https://res.cloudinary.com/demo/image/upload/v2_old.jpg"]}],
        },
        idempotency_key=f"org-post-{ws.slug}-{suffix}",
        status=OrganicContentPost.Status.PREVIEW,
        is_dry_run=True,
    )


@pytest.mark.django_db
@override_settings(
    WORKER_SERVICE_TOKEN="test-worker-token-v3-blockage",
    GITHUB_ACTIONS_TOKEN="test-only-gh-token-v3",
    GITHUB_REPOSITORY="owner/affiliatepilot",
    DRY_RUN=True,
    ALLOW_LIVE_PUBLISHING=False,
    ENABLE_SCHEDULED_LIVE_PUBLISHING=False,
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
)
@patch("apps.automation.queue.requests.post")
@patch("apps.automation.organic_service.send_workspace_telegram_message", return_value=True)
def test_recovers_pending_gen6_supersedes_gen5_and_unblocks_dry_run_regen_past_pub_quota(mock_tg, mock_gh_post):
    mock_gh_post.return_value = MagicMock(status_code=204)
    ws, _ = _make_workspace_with_owner("v3-neon-recovery")
    post = _make_carousel_post(ws, suffix="a3f9dcf5")

    # Simulate 3 completed organic scheduled image jobs today (exhausting max_posts_per_day=3)
    for i in range(3):
        AutomationJob.objects.create(
            workspace=ws,
            job_type=AutomationJob.JobType.RENDER_IMAGE,
            status=AutomationJob.Status.COMPLETED,
            idempotency_key=f"completed-slot-{i}",
            payload={
                "mode": "organic",
                "organic_post_id": f"slot-post-{i}",
                "renderer_version": "organic-v3",
            },
        )

    # Simulate exact Neon state: legacy queued Gen #5 and Gen #6 WITHOUT manual_render flag
    gen5 = AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        status=AutomationJob.Status.QUEUED,
        idempotency_key=f"organic_regen:{post.id}:062b5932",
        payload={
            "mode": "organic",
            "organic_post_id": str(post.id),
            "content_format": "carousel",
            "renderer_version": "organic-v3",
            "regenerate": True,
            "regeneration_count": 5,
            "retry_reason": "regeneration",
        },
    )
    gen6 = AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        status=AutomationJob.Status.QUEUED,
        idempotency_key=f"organic_regen:{post.id}:030b3592",
        payload={
            "mode": "organic",
            "organic_post_id": str(post.id),
            "content_format": "carousel",
            "renderer_version": "organic-v3",
            "regenerate": True,
            "regeneration_count": 6,
            "retry_reason": "regeneration",
        },
    )

    # Automatically recovers pending Gen #6 on next scheduler tick without another /regenerate
    client = APIClient()
    resp = client.post(
        "/api/v1/automation/worker/tick/",
        {"worker_id": "github-actions-schedule", "run_daily_automation": False},
        format="json",
        HTTP_X_WORKER_TOKEN="test-worker-token-v3-blockage",
    )
    assert resp.status_code == 200
    body = resp.json()
    diag = body["scheduler_diagnostics"]

    assert diag["queued_render_jobs"] == 1
    assert diag["queued_organic_render_jobs"] == 1
    assert diag["dispatch_attempts"] == 1
    assert diag["successful_dispatches"] == 1
    assert diag["failed_dispatches"] == 0
    assert diag["superseded_count"] == 1

    dispatched_ids = [d["job_id"] for d in body["dispatched_render_jobs"]]
    assert dispatched_ids == [str(gen6.id)]
    assert body["dispatched_render_jobs"][0]["renderer_version"] == "organic-v3"
    assert body["dispatched_render_jobs"][0]["generation_number"] == 6

    gen5.refresh_from_db()
    assert gen5.status == AutomationJob.Status.CANCELLED
    assert gen5.payload["superseded_by_job_id"] == str(gen6.id)
    assert gen5.payload["skip_reason"] == "superseded_by_newer_generation"

    gen6.refresh_from_db()
    assert gen6.status == AutomationJob.Status.QUEUED
    assert gen6.payload["last_dispatch_result"] == "dispatched"
    assert gen6.next_eligible_at is None

    # Per-job diagnostics expose both superseded Gen #5 and dispatched Gen #6
    jobs_map = {item["job_id"]: item for item in diag["jobs"]}
    assert jobs_map[str(gen5.id)]["dispatch_result"] == "superseded_cancelled"
    assert jobs_map[str(gen5.id)]["generation_number"] == 5
    assert jobs_map[str(gen5.id)]["skip_reason"] == "superseded_by_newer_generation"
    assert jobs_map[str(gen6.id)]["dispatch_result"] == "dispatched"
    assert jobs_map[str(gen6.id)]["generation_number"] == 6
    assert jobs_map[str(gen6.id)]["renderer_version"] == "organic-v3"
    assert jobs_map[str(gen6.id)]["quota_scope"] == "organic_preview_regeneration"
    assert mock_tg.called


@pytest.mark.django_db
@override_settings(
    ORGANIC_DAILY_PREVIEW_IMAGE_RENDER_LIMIT=2,
    ORGANIC_DAILY_PREVIEW_VIDEO_RENDER_LIMIT=2,
    DRY_RUN=True,
    ALLOW_LIVE_PUBLISHING=False,
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
)
def test_separates_publishing_vs_preview_regen_quotas_and_persists_skip_next_eligible_at():
    ws, _ = _make_workspace_with_owner("v3-quota-sep")
    post_sched = _make_carousel_post(ws, suffix="sched")
    post_regen = _make_carousel_post(ws, suffix="regen")

    # Fill 3 scheduled organic posts for today -> publishing render quota is 3/3
    for i in range(3):
        AutomationJob.objects.create(
            workspace=ws,
            job_type=AutomationJob.JobType.RENDER_IMAGE,
            status=AutomationJob.Status.COMPLETED,
            idempotency_key=f"pub-slot-{i}",
            payload={"mode": "organic", "organic_post_id": f"pub-{i}", "renderer_version": "organic-v3"},
        )

    # A 4th scheduled (non-regeneration) render job MUST be skipped with persisted skip metadata & next_eligible_at
    sched_extra = AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        status=AutomationJob.Status.QUEUED,
        idempotency_key="pub-slot-extra",
        payload={"mode": "organic", "organic_post_id": str(post_sched.id), "renderer_version": "organic-v3"},
    )
    # A DRY_RUN regeneration MUST still be allowed (0/2 used in preview quota)
    regen_job_1 = AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        status=AutomationJob.Status.QUEUED,
        idempotency_key="regen-preview-1",
        payload={
            "mode": "organic",
            "organic_post_id": str(post_regen.id),
            "renderer_version": "organic-v3",
            "regenerate": True,
            "regeneration_count": 1,
            "is_dry_run_regeneration": True,
        },
    )

    plan = collect_render_dispatch_plan(max_dispatches=5)
    assert [c["job_id"] for c in plan["candidates"]] == [str(regen_job_1.id)]
    assert any(
        s["job_id"] == str(sched_extra.id)
        and s["skip_reason"] == "daily_render_quota_reached"
        and s["quota_used"] == 3
        and s["quota_limit"] == 3
        and s["next_eligible_at"] is not None
        for s in plan["skipped"]
    )
    sched_extra.refresh_from_db()
    assert sched_extra.next_eligible_at is not None
    assert sched_extra.payload["last_skip_reason"] == "daily_render_quota_reached"
    assert sched_extra.payload["quota_used"] == 3
    assert sched_extra.payload["quota_limit"] == 3

    # Manual DRY_RUN regenerations must NOT consume scheduled publishing slots
    for j in range(2):
        AutomationJob.objects.create(
            workspace=ws,
            job_type=AutomationJob.JobType.RENDER_IMAGE,
            status=AutomationJob.Status.COMPLETED,
            idempotency_key=f"regen-done-{j}",
            payload={
                "mode": "organic",
                "organic_post_id": f"regen-post-{j}",
                "regenerate": True,
                "regeneration_count": 1,
                "is_dry_run_regeneration": True,
            },
        )
    # Preview cap (2/2) is now bounded and blocks a 3rd preview regen safely
    q_preview = evaluate_daily_render_quota(
        ws, AutomationJob.JobType.RENDER_IMAGE, is_organic=True, is_regeneration=True
    )
    assert q_preview["allowed"] is False
    assert q_preview["used"] == 2
    assert q_preview["limit"] == 2

    # Meanwhile if a fresh workspace only ran regenerations, scheduled plan slots are NOT consumed by regenerations
    ws2, _ = _make_workspace_with_owner("v3-no-slot-leak")
    for k in range(2):
        AutomationJob.objects.create(
            workspace=ws2,
            job_type=AutomationJob.JobType.RENDER_IMAGE,
            status=AutomationJob.Status.COMPLETED,
            idempotency_key=f"ws2-regen-{k}",
            payload={"mode": "organic", "organic_post_id": f"p-{k}", "regenerate": True, "regeneration_count": k + 1},
        )
    q_sched = evaluate_daily_render_quota(
        ws2, AutomationJob.JobType.RENDER_IMAGE, is_organic=True, is_regeneration=False
    )
    assert q_sched["used"] == 0
    assert q_sched["allowed"] is True
    day_plan = ensure_daily_organic_plan(ws2, enqueue_render=False)
    assert day_plan["planned_count"] >= 1


@pytest.mark.django_db
@override_settings(
    FREE_GH_ACTIONS_MONTHLY_MINUTES_LIMIT=60,
    FREE_QUOTA_PAUSE_PCT=80,
    DRY_RUN=True,
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
)
def test_dry_run_regeneration_still_respects_free_tier_budget_guard():
    ws, _ = _make_workspace_with_owner("v3-free-guard")
    post = _make_carousel_post(ws, suffix="free-guard")

    for i in range(12):
        AutomationJob.objects.create(
            workspace=ws,
            job_type=AutomationJob.JobType.RENDER_VIDEO,
            status=AutomationJob.Status.COMPLETED,
            idempotency_key=f"gha-free-{i}",
            scheduled_for=timezone.now(),
            payload={"execution_seconds": 198},
        )

    regen = AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        status=AutomationJob.Status.QUEUED,
        idempotency_key="regen-blocked-by-free-tier",
        payload={
            "mode": "organic",
            "organic_post_id": str(post.id),
            "renderer_version": "organic-v3",
            "regenerate": True,
            "regeneration_count": 1,
        },
    )
    with patch("apps.automation.free_tier.send_workspace_telegram_message", return_value=False):
        plan = collect_render_dispatch_plan(max_dispatches=5)
    assert plan["candidates"] == []
    assert any(
        s["job_id"] == str(regen.id) and s["skip_reason"] == "free_tier_quota_reached"
        for s in plan["skipped"]
    )
    regen.refresh_from_db()
    assert regen.status == AutomationJob.Status.WAITING_FOR_QUOTA
    assert regen.next_eligible_at is not None


@pytest.mark.django_db
@override_settings(DRY_RUN=True, STRICT_FREE_MODE=True, MONTHLY_PAID_API_BUDGET_INR=0)
def test_regenerate_supersedes_queued_job_and_blocks_stale_claiming_and_overwrite():
    ws, owner = _make_workspace_with_owner("v3-stale-worker")
    created = generate_organic_post(ws, content_format="carousel", language="en", enqueue_render=False)
    post: OrganicContentPost = created["post"]
    post.media_urls = ["https://res.cloudinary.com/demo/image/upload/gen0.jpg"]
    post.status = OrganicContentPost.Status.READY
    post.save(update_fields=["media_urls", "status", "updated_at"])

    res1 = regenerate_organic_post(ws, str(post.id), actor=owner)
    job1 = AutomationJob.objects.get(id=res1["render_job_id"])
    assert job1.status == AutomationJob.Status.QUEUED

    res2 = regenerate_organic_post(ws, str(post.id), actor=owner)
    job2 = AutomationJob.objects.get(id=res2["render_job_id"])
    assert res2["superseded_jobs_count"] == 1
    assert res2["regeneration_count"] == 2

    job1.refresh_from_db()
    assert job1.status == AutomationJob.Status.CANCELLED
    assert job1.payload["superseded_by_job_id"] == str(job2.id)

    # Simulate an older stale job remaining QUEUED (legacy pre-fix state) and test claiming + worker overwrite guard
    stale_job = AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        status=AutomationJob.Status.QUEUED,
        scheduled_for=timezone.now() - timedelta(minutes=10),
        idempotency_key=f"stale-manual-{post.id}",
        payload={
            "mode": "organic",
            "organic_post_id": str(post.id),
            "renderer_version": "organic-v3",
            "regenerate": True,
            "regeneration_count": 1,
        },
    )
    assert claim_job_by_id(str(stale_job.id), worker_id="old-worker") is None
    stale_job.refresh_from_db()
    assert stale_job.status == AutomationJob.Status.CANCELLED

    # claim_next_job skips stale job and claims job2 (Gen #2)
    stale_job.status = AutomationJob.Status.QUEUED
    stale_job.save(update_fields=["status", "updated_at"])
    claimed = claim_next_job("new-worker")
    assert claimed is not None
    assert str(claimed.id) == str(job2.id)
    stale_job.refresh_from_db()
    assert stale_job.status == AutomationJob.Status.CANCELLED

    # Even if an old worker had already claimed Gen #1 before Gen #2 existed, _execute_organic_render_job aborts cleanly
    running_old = AutomationJob.objects.create(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        status=AutomationJob.Status.RUNNING,
        idempotency_key=f"running-old-{post.id}",
        payload={
            "mode": "organic",
            "organic_post_id": str(post.id),
            "renderer_version": "organic-v3",
            "regenerate": True,
            "regeneration_count": 1,
        },
    )
    post.refresh_from_db()
    post.media_urls = ["https://res.cloudinary.com/demo/image/upload/newer_gen2.jpg"]
    post.status = OrganicContentPost.Status.READY
    post.save(update_fields=["media_urls", "status", "updated_at"])

    with pytest.raises(StaleGenerationSupersededError):
        _execute_organic_render_job(running_old, worker_id="late-worker-1")

    post.refresh_from_db()
    assert post.media_urls == ["https://res.cloudinary.com/demo/image/upload/newer_gen2.jpg"]
    assert post.status == OrganicContentPost.Status.READY
    assert len(post.diagnostics.get("media_history") or []) >= 1


def test_scheduled_publish_workflow_prints_sanitized_per_job_diagnostics(tmp_path: Path):
    workflow_text = Path("/app/applet/.github/workflows/scheduled-publish.yml")
    if not workflow_text.exists():
        workflow_text = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "scheduled-publish.yml"
    raw = workflow_text.read_text(encoding="utf-8")
    marker = "python3 - \"$RESP_FILE\" \"$HTTP_CODE\" <<'PY'\n"
    script_body = raw.split(marker, 1)[1].split("\n          PY", 1)[0]
    dedented = "\n".join(line[10:] if line.startswith(" " * 10) else line for line in script_body.splitlines())

    sample_json = {
        "ok": True,
        "request_id": "req-diag-1",
        "recovered_stale_jobs": 0,
        "scheduler_heartbeat": {"last_tick_ist": "2027-01-02T12:00:00+05:30"},
        "scheduler_diagnostics": {
            "request_id": "req-diag-1",
            "queued_render_jobs": 1,
            "queued_organic_render_jobs": 1,
            "dispatch_attempts": 1,
            "successful_dispatches": 1,
            "failed_dispatches": 0,
            "skipped_count": 0,
            "superseded_count": 1,
            "github_dispatch_configured": True,
            "jobs": [
                {
                    "job_id": "030b3592-0000-0000-0000-000000000006",
                    "renderer_version": "organic-v3",
                    "generation_number": 6,
                    "skip_reason": "",
                    "quota_used": 3,
                    "quota_limit": 12,
                    "quota_scope": "organic_preview_regeneration",
                    "next_eligible_at": None,
                    "dispatch_result": "dispatched",
                },
                {
                    "job_id": "062b5932-0000-0000-0000-000000000005",
                    "renderer_version": "organic-v3",
                    "generation_number": 5,
                    "skip_reason": "superseded_by_newer_generation token=secret_should_redact",
                    "quota_used": 3,
                    "quota_limit": 12,
                    "quota_scope": "organic_preview_regeneration",
                    "next_eligible_at": None,
                    "dispatch_result": "superseded_cancelled",
                },
            ],
        },
    }
    resp_file = tmp_path / "resp.json"
    resp_file.write_text(json.dumps(sample_json), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, "-c", dedented, str(resp_file), "200"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = proc.stdout
    assert "030b3592-0000-0000-0000-000000000006" in out
    assert "renderer_version=organic-v3" in out
    assert "generation_number=6" in out
    assert "dispatch_result=dispatched" in out
    assert "superseded_by_newer_generation" in out
    assert "secret_should_redact" not in out
    assert "[REDACTED]" in out
