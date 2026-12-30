from datetime import timedelta
import pytest
from django.utils import timezone

from apps.automation.models import AutomationJob
from apps.automation.queue import (
    check_daily_quota,
    claim_next_job,
    enqueue_job,
    is_live_publishing_allowed,
    record_job_failure,
    recover_stale_jobs,
    seed_default_schedule,
)


@pytest.mark.django_db
def test_idempotent_job_creation_prevents_duplicates(workspace_a):
    j1, created1 = enqueue_job(workspace_a, AutomationJob.JobType.VERIFY_PRICES, "verify-2026-12-29")
    j2, created2 = enqueue_job(workspace_a, AutomationJob.JobType.VERIFY_PRICES, "verify-2026-12-29")
    assert created1 is True
    assert created2 is False
    assert j1.id == j2.id


@pytest.mark.django_db
def test_claim_retry_and_stale_recovery_protects_uncertain_publish(workspace_a):
    job, _ = enqueue_job(workspace_a, AutomationJob.JobType.PUBLISH_POST, "pub-unique-1")
    claimed = claim_next_job("worker-1", lease_seconds=60)
    assert claimed is not None and claimed.id == job.id
    assert claimed.status == AutomationJob.Status.RUNNING

    # Force expired lease
    claimed.lease_expires_at = timezone.now() - timedelta(seconds=10)
    claimed.save()
    recovered = recover_stale_jobs()
    assert recovered == 1

    claimed.refresh_from_db()
    assert claimed.status == AutomationJob.Status.AWAITING_REVIEW
    assert claimed.requires_reconciliation is True


@pytest.mark.django_db
def test_non_publish_job_retries_with_backoff(workspace_a):
    job, _ = enqueue_job(workspace_a, AutomationJob.JobType.SYNC_PRODUCTS, "sync-1")
    claimed = claim_next_job("worker-2")
    record_job_failure(claimed, "TimeoutError", "Upstream timed out")
    claimed.refresh_from_db()
    assert claimed.status == AutomationJob.Status.QUEUED
    assert claimed.scheduled_for > timezone.now()


@pytest.mark.django_db
def test_default_schedule_and_safeguards(workspace_a):
    slots = seed_default_schedule(workspace_a)
    assert len(slots) == 8
    allowed, count, limit = check_daily_quota(workspace_a, "reel")
    assert allowed is True and count == 0 and limit == 2
    live_ok, reason = is_live_publishing_allowed(workspace_a)
    assert live_ok is False
    assert "DRY_RUN" in reason
