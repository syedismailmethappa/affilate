"""Atomic persistent job queue with leases, backoff, stale recovery, quotas, and reconciliation."""
from __future__ import annotations

from datetime import time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from apps.core.security import sanitize_error_message
from .models import AutomationJob, PublishingSlot, ScheduledPost

IST = ZoneInfo("Asia/Kolkata")

DEFAULT_IST_SCHEDULE = [
    (time(8, 0), "Morning product recommendation", "image", "en"),
    (time(10, 0), "Morning Product Reel", "reel", "ta"),
    (time(12, 0), "Budget product post", "image", "en"),
    (time(14, 0), "Featured product post", "image", "ta"),
    (time(16, 0), "New offer alert", "image", "en"),
    (time(18, 0), "Evening promotion", "image", "ta"),
    (time(20, 0), "Evening Product Reel", "reel", "en"),
    (time(22, 0), "Daily analytics report", "report", "en"),
]


def seed_default_schedule(workspace) -> list[PublishingSlot]:
    created = []
    for t, label, kind, lang in DEFAULT_IST_SCHEDULE:
        slot, _ = PublishingSlot.objects.get_or_create(
            workspace=workspace,
            time_ist=t,
            defaults={
                "label": label,
                "content_kind": kind,
                "language": lang,
                "prep_lead_minutes": settings.DEFAULT_PREP_LEAD_MINUTES,
            },
        )
        created.append(slot)
    return created


def enqueue_job(workspace, job_type: str, idempotency_key: str, payload: dict | None = None, scheduled_for=None) -> tuple[AutomationJob, bool]:
    """Create a job idempotently, preventing duplicates across concurrent cron dispatches."""
    job, created = AutomationJob.objects.get_or_create(
        idempotency_key=idempotency_key,
        defaults={
            "workspace": workspace,
            "job_type": job_type,
            "payload": payload or {},
            "scheduled_for": scheduled_for or timezone.now(),
            "status": AutomationJob.Status.QUEUED,
        },
    )
    return job, created


def claim_next_job(worker_id: str, lease_seconds: int = 180) -> AutomationJob | None:
    """Atomically claim the next eligible queued job while honoring global pause and workspace gates."""
    now = timezone.now()
    with transaction.atomic():
        qs = AutomationJob.objects.filter(
            status=AutomationJob.Status.QUEUED,
            scheduled_for__lte=now,
            workspace__global_pause=False,
        ).order_by("scheduled_for", "created_at")

        if connection.features.has_select_for_update_skip_locked:
            qs = qs.select_for_update(skip_locked=True)
        else:
            qs = qs.select_for_update()

        job = qs.first()
        if not job:
            return None

        job.status = AutomationJob.Status.RUNNING
        job.worker_id = worker_id
        job.attempt_count += 1
        job.heartbeat_at = now
        job.lease_expires_at = now + timedelta(seconds=lease_seconds)
        job.save(
            update_fields=[
                "status",
                "worker_id",
                "attempt_count",
                "heartbeat_at",
                "lease_expires_at",
                "updated_at",
            ]
        )
        return job


def record_job_failure(job: AutomationJob, error_class: str, reason: str, uncertain_publish: bool = False) -> AutomationJob:
    """Apply exponential backoff retries, or halt for manual reconciliation on uncertain social publishes."""
    job.error_class = error_class[:80]
    job.failure_reason = sanitize_error_message(reason)
    job.lease_expires_at = None
    job.worker_id = ""

    if uncertain_publish or job.job_type == AutomationJob.JobType.PUBLISH_POST and uncertain_publish:
        job.status = AutomationJob.Status.AWAITING_REVIEW
        job.requires_reconciliation = True
    elif job.attempt_count < job.max_retries:
        backoff_minutes = 2 ** job.attempt_count
        job.status = AutomationJob.Status.QUEUED
        job.scheduled_for = timezone.now() + timedelta(minutes=backoff_minutes)
    else:
        job.status = AutomationJob.Status.FAILED

    job.save()
    return job


def recover_stale_jobs() -> int:
    """Recover running jobs whose worker lease has expired without silently retrying uncertain publishes."""
    now = timezone.now()
    stale = AutomationJob.objects.filter(
        status=AutomationJob.Status.RUNNING,
        lease_expires_at__lt=now,
    )
    recovered = 0
    for job in stale:
        if job.job_type == AutomationJob.JobType.PUBLISH_POST:
            record_job_failure(
                job,
                "LeaseExpiredPublishUncertain",
                "Worker lease expired during publish. Reconciliation required before retry.",
                uncertain_publish=True,
            )
        else:
            record_job_failure(job, "LeaseExpired", "Worker lease expired; re-queued safely.")
        recovered += 1
    return recovered


def check_daily_quota(workspace, content_kind: str, target_dt=None) -> tuple[bool, int, int]:
    """Enforce daily image (default 6) and Reel (default 2) limits in Asia/Kolkata."""
    ref = (target_dt or timezone.now()).astimezone(IST)
    start_ist = ref.replace(hour=0, minute=0, second=0, microsecond=0)
    end_ist = start_ist + timedelta(days=1)

    count = ScheduledPost.objects.filter(
        workspace=workspace,
        content_kind=content_kind,
        scheduled_for__gte=start_ist,
        scheduled_for__lt=end_ist,
    ).exclude(status=ScheduledPost.Status.SKIPPED).count()

    limit = workspace.max_reels_per_day if content_kind == "reel" else workspace.max_images_per_day
    return count < limit, count, limit


def is_live_publishing_allowed(workspace) -> tuple[bool, str]:
    """Double-gated publishing safeguard checking both server env and workspace state."""
    if settings.DRY_RUN:
        return False, "DRY_RUN is enabled globally."
    if not settings.ALLOW_LIVE_PUBLISHING:
        return False, "ALLOW_LIVE_PUBLISHING is disabled."
    if not settings.AUTOMATION_ENABLED or not workspace.automation_enabled:
        return False, "Automation is paused."
    if workspace.global_pause:
        return False, "Workspace global pause is active."
    return True, "Live publishing permitted."
