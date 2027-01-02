"""Atomic persistent job queue with leases, backoff, stale recovery, quotas, render dispatch, and reconciliation."""
from __future__ import annotations

from datetime import time, timedelta, timezone as dt_timezone
import hashlib
import logging
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone
import requests

from apps.core.security import sanitize_error_message
from .models import AutomationJob, PublishingSlot, ScheduledPost

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
RENDER_JOB_TYPES = (AutomationJob.JobType.RENDER_IMAGE, AutomationJob.JobType.RENDER_VIDEO)
PUBLISHING_JOB_TYPES = (AutomationJob.JobType.PREPARE_PUBLISHING, AutomationJob.JobType.PUBLISH_POST)
DISPATCH_COOLDOWN_SECONDS = 300
MAX_IDEMPOTENCY_KEY_LENGTH = 180


def _apply_job_row_lock(qs):
    """Apply row-level lock to AutomationJob rows only, avoiding PostgreSQL outer-join errors."""
    if connection.features.has_select_for_update_skip_locked:
        if getattr(connection.features, "has_select_for_update_of", False):
            return qs.select_for_update(skip_locked=True, of=("self",))
        return qs.select_for_update(skip_locked=True)
    return qs.select_for_update()


def build_bounded_idempotency_key(
    prefix: str,
    dedupe_key: str,
    *,
    nonce: str | None = None,
    max_length: int = MAX_IDEMPOTENCY_KEY_LENGTH,
) -> str:
    """Return an idempotency_key guaranteed to fit within AutomationJob.idempotency_key (180 chars).

    Full human-readable dedupe_key remains stored in AutomationJob.payload["dedupe_key"] so
    duplicate-job matching continues unchanged while preventing PostgreSQL varchar(180) DataError.
    """
    clean_prefix = str(prefix or "job").strip(":")[:32] or "job"
    clean_dedupe = str(dedupe_key or "").strip()
    clean_nonce = str(nonce or "").strip(":")[:24]
    candidate = f"{clean_dedupe}:{clean_nonce}" if clean_nonce else clean_dedupe
    if len(candidate) <= max_length:
        return candidate

    digest = hashlib.sha256(clean_dedupe.encode("utf-8")).hexdigest()[:32]
    parts = [clean_prefix, digest]
    if clean_nonce:
        parts.append(clean_nonce)
    hashed = ":".join(parts)
    if len(hashed) <= max_length:
        return hashed
    return hashed[:max_length]

DEFAULT_IST_SCHEDULE = [
    (time(8, 0), "Morning product spotlight", PublishingSlot.ContentKind.IMAGE, "en"),
    (time(10, 0), "Mid-morning featured deal", PublishingSlot.ContentKind.IMAGE, "ta"),
    (time(12, 0), "Midday Product Showcase Reel", PublishingSlot.ContentKind.REEL, "ta"),
    (time(13, 0), "Afternoon curated pick", PublishingSlot.ContentKind.IMAGE, "en"),
    (time(15, 0), "Afternoon value offer", PublishingSlot.ContentKind.IMAGE, "ta"),
    (time(17, 0), "Evening product recommendation", PublishingSlot.ContentKind.IMAGE, "en"),
    (time(19, 0), "Prime Time Showcase Reel", PublishingSlot.ContentKind.REEL, "en"),
    (time(20, 0), "Night highlight post", PublishingSlot.ContentKind.IMAGE, "ta"),
]


def seed_default_schedule(workspace, *, sync_defaults: bool = False) -> list[PublishingSlot]:
    existing = list(PublishingSlot.objects.filter(workspace=workspace).order_by("time_ist", "id"))
    if existing and not sync_defaults:
        return existing

    created = []
    for t, label, kind, lang in DEFAULT_IST_SCHEDULE:
        defaults = {
            "label": label,
            "content_kind": kind,
            "language": lang,
            "is_active": True,
            "prep_lead_minutes": settings.DEFAULT_PREP_LEAD_MINUTES,
        }
        if sync_defaults:
            slot, _ = PublishingSlot.objects.update_or_create(
                workspace=workspace,
                time_ist=t,
                defaults=defaults,
            )
        else:
            slot, _ = PublishingSlot.objects.get_or_create(
                workspace=workspace,
                time_ist=t,
                defaults=defaults,
            )
        created.append(slot)
    return created


def enqueue_job(
    workspace,
    job_type: str,
    idempotency_key: str,
    payload: dict | None = None,
    scheduled_for=None,
    max_retries: int | None = None,
) -> tuple[AutomationJob, bool]:
    """Create a job idempotently, preventing duplicates across concurrent cron dispatches."""
    safe_key = build_bounded_idempotency_key(job_type, idempotency_key)
    defaults: dict[str, Any] = {
        "workspace": workspace,
        "job_type": job_type,
        "payload": payload or {},
        "scheduled_for": scheduled_for or timezone.now(),
        "status": AutomationJob.Status.QUEUED,
    }
    if max_retries is not None:
        defaults["max_retries"] = max(1, int(max_retries))
    job, created = AutomationJob.objects.get_or_create(
        idempotency_key=safe_key,
        defaults=defaults,
    )
    return job, created


def find_duplicate_active_render_job(workspace, job_type: str, dedupe_key: str) -> AutomationJob | None:
    """Return an existing queued/running render job matching workspace, job_type, and dedupe_key."""
    candidates = AutomationJob.objects.filter(
        workspace=workspace,
        job_type=job_type,
        status__in=[AutomationJob.Status.QUEUED, AutomationJob.Status.RUNNING],
    ).order_by("-created_at")
    for job in candidates[:50]:
        if (job.payload or {}).get("dedupe_key") == dedupe_key:
            return job
    return None


def claim_next_job(
    worker_id: str,
    lease_seconds: int = 180,
    job_types: tuple[str, ...] | None = None,
    include_future_manual_dry_run: bool = False,
) -> AutomationJob | None:
    """Atomically claim the next eligible queued job while honoring global pause, manual renders, and manual dry-runs."""
    now = timezone.now()
    with transaction.atomic():
        qs = AutomationJob.objects.filter(
            status=AutomationJob.Status.QUEUED,
        )
        if job_types:
            qs = qs.filter(job_type__in=job_types)
        if include_future_manual_dry_run:
            qs = qs.filter(
                Q(scheduled_for__lte=now)
                | Q(job_type__in=PUBLISHING_JOB_TYPES, payload__manual_dry_run=True)
            )
        else:
            qs = qs.filter(scheduled_for__lte=now)

        visibility_q = (
            Q(workspace__global_pause=False)
            | Q(job_type__in=RENDER_JOB_TYPES, payload__manual_render=True)
            | Q(job_type__in=PUBLISHING_JOB_TYPES, payload__manual_dry_run=True)
        )
        # Pre-fetch enabled organic workspace IDs separately so PostgreSQL never
        # performs FOR UPDATE across a LEFT OUTER JOIN on OrganicContentConfig.
        if not job_types or any(jt in RENDER_JOB_TYPES for jt in job_types):
            from .models import OrganicContentConfig

            enabled_organic_ws_ids = list(
                OrganicContentConfig.objects.filter(enabled=True).values_list("workspace_id", flat=True)
            )
            if enabled_organic_ws_ids:
                visibility_q |= Q(
                    job_type__in=RENDER_JOB_TYPES,
                    payload__mode="organic",
                    workspace_id__in=enabled_organic_ws_ids,
                )

        qs = qs.filter(visibility_q).order_by("scheduled_for", "created_at")
        qs = _apply_job_row_lock(qs)

        job = qs.first()
        if not job:
            return None

        payload = dict(job.payload or {})
        payload["stage"] = "claimed"
        payload["progress_pct"] = max(int(payload.get("progress_pct", 0) or 0), 5)

        job.status = AutomationJob.Status.RUNNING
        job.worker_id = worker_id
        job.attempt_count += 1
        job.heartbeat_at = now
        job.lease_expires_at = now + timedelta(seconds=lease_seconds)
        job.payload = payload
        job.save(
            update_fields=[
                "status",
                "worker_id",
                "attempt_count",
                "heartbeat_at",
                "lease_expires_at",
                "payload",
                "updated_at",
            ]
        )
        return job


def claim_job_by_id(job_id: str, worker_id: str, lease_seconds: int = 300) -> AutomationJob | None:
    """Atomically claim a specific QUEUED job (used by GitHub Actions workflow_dispatch workers)."""
    now = timezone.now()
    with transaction.atomic():
        qs = AutomationJob.objects.filter(
            id=job_id,
            status=AutomationJob.Status.QUEUED,
        )
        qs = _apply_job_row_lock(qs)
        job = qs.select_related("workspace").first()
        if not job:
            return None

        is_manual_render = bool(
            job.job_type in RENDER_JOB_TYPES and (job.payload or {}).get("manual_render") is True
        )
        is_manual_dry_run = bool(
            job.job_type in PUBLISHING_JOB_TYPES and (job.payload or {}).get("manual_dry_run") is True
        )
        is_organic_render = False
        if job.job_type in RENDER_JOB_TYPES and (job.payload or {}).get("mode") == "organic":
            from .models import OrganicContentConfig

            is_organic_render = OrganicContentConfig.objects.filter(
                workspace_id=job.workspace_id, enabled=True
            ).exists()
        if job.workspace.global_pause and not is_manual_render and not is_manual_dry_run and not is_organic_render:
            return None

        payload = dict(job.payload or {})
        payload["stage"] = "claimed"
        payload["progress_pct"] = max(int(payload.get("progress_pct", 0) or 0), 5)

        job.status = AutomationJob.Status.RUNNING
        job.worker_id = worker_id
        job.attempt_count += 1
        job.heartbeat_at = now
        job.lease_expires_at = now + timedelta(seconds=lease_seconds)
        job.payload = payload
        job.error_class = ""
        job.failure_reason = ""
        job.save(
            update_fields=[
                "status",
                "worker_id",
                "attempt_count",
                "heartbeat_at",
                "lease_expires_at",
                "payload",
                "error_class",
                "failure_reason",
                "updated_at",
            ]
        )
        return job


def heartbeat_job(
    job_id: str,
    worker_id: str,
    lease_seconds: int = 300,
    progress_pct: int | None = None,
    stage: str | None = None,
) -> AutomationJob | None:
    """Renew lease and update render progress only when caller owns the active lease."""
    now = timezone.now()
    with transaction.atomic():
        job = (
            AutomationJob.objects.select_for_update()
            .filter(id=job_id, status=AutomationJob.Status.RUNNING, worker_id=worker_id)
            .first()
        )
        if not job:
            return None
        job.heartbeat_at = now
        job.lease_expires_at = now + timedelta(seconds=lease_seconds)
        update_fields = ["heartbeat_at", "lease_expires_at", "updated_at"]
        if progress_pct is not None or stage is not None:
            payload = dict(job.payload or {})
            if progress_pct is not None:
                payload["progress_pct"] = max(0, min(100, int(progress_pct)))
            if stage is not None:
                payload["stage"] = str(stage)[:64]
            job.payload = payload
            update_fields.append("payload")
        job.save(update_fields=update_fields)
        return job


def complete_job(job_id: str, worker_id: str, result_payload: dict[str, Any] | None = None) -> AutomationJob | None:
    """Finalize a RUNNING job owned by worker_id, persisting output metadata and clearing the lease."""
    now = timezone.now()
    with transaction.atomic():
        job = (
            AutomationJob.objects.select_for_update()
            .filter(id=job_id, status=AutomationJob.Status.RUNNING, worker_id=worker_id)
            .first()
        )
        if not job:
            return None
        payload = dict(job.payload or {})
        if isinstance(result_payload, dict):
            payload.update(result_payload)
        payload["progress_pct"] = 100
        payload["stage"] = "completed"
        payload["completed_at"] = now.isoformat()

        job.status = AutomationJob.Status.COMPLETED
        job.worker_id = ""
        job.lease_expires_at = None
        job.heartbeat_at = now
        job.error_class = ""
        job.failure_reason = ""
        job.payload = payload
        job.save(
            update_fields=[
                "status",
                "worker_id",
                "lease_expires_at",
                "heartbeat_at",
                "error_class",
                "failure_reason",
                "payload",
                "updated_at",
            ]
        )

    if job.job_type in (AutomationJob.JobType.RENDER_IMAGE, AutomationJob.JobType.RENDER_VIDEO):
        try:
            from .autopilot_v6 import (
                finalize_autopilot_v6_rendered_creative,
                is_autopilot_v6_enabled,
            )
            from apps.content.models import ContentDraft, MediaAsset
            from .models import ScheduledPost

            jpay = dict(job.payload or {})
            asset_id = jpay.get("media_asset_id")
            if asset_id and is_autopilot_v6_enabled(job.workspace) and not jpay.get("autopilot_v6_finalized"):
                asset_obj = MediaAsset.objects.select_related("product").filter(
                    id=asset_id, workspace=job.workspace
                ).first()
                if asset_obj:
                    draft_obj = (
                        ContentDraft.objects.select_related("product")
                        .filter(id=jpay["draft_id"], workspace=job.workspace)
                        .first()
                        if jpay.get("draft_id")
                        else None
                    )
                    post_obj = (
                        ScheduledPost.objects.select_related("workspace", "product", "draft", "media_asset")
                        .filter(id=jpay["scheduled_post_id"], workspace=job.workspace)
                        .first()
                        if jpay.get("scheduled_post_id")
                        else None
                    )
                    finalize_autopilot_v6_rendered_creative(
                        job.workspace,
                        asset=asset_obj,
                        draft=draft_obj,
                        scheduled_post=post_obj,
                        job=job,
                    )
                    job.refresh_from_db()
        except Exception:
            pass
    return job


def classify_failure(
    error_class: str,
    reason: str,
    *,
    uncertain_publish: bool = False,
    non_retryable: bool = False,
) -> tuple[str, str]:
    """Classify job/post failures into actionable V7 operational taxonomy + next_action."""
    low = f"{error_class or ''} {reason or ''}".lower()
    if uncertain_publish:
        return "owner_action_required", "Verify Meta post state before retrying or reconciling."
    if any(tok in low for tok in ("429", "rate_limited", "rate limit", "cooldown", "retry-after", "throttl")):
        return "rate_limited", "Wait until provider cooldown expires; job auto-resumes with cached progress."
    if any(tok in low for tok in ("quota", "free_tier", "monthly_limit", "budget", "pause_at_pct")):
        return "quota_exhausted", "Automatic resume scheduled when daily/monthly free-tier quota resets."
    if any(tok in low for tok in ("not configured", "missing credential", "token expired", "oauth", "api_key", "missing")):
        if "token" in low or "oauth" in low or "credential" in low or "not configured" in low:
            return "config_required", "Update missing integration credentials in Integrations."
    if any(tok in low for tok in ("unapproved", "not approved", "approval required", "awaiting review")):
        return "approval_required", "Approve the item in Review Queue or Telegram (/approve confirm)."
    if any(tok in low for tok in ("license", "rights", "commercial", "missing authorized", "watermark")):
        return "rights_unavailable", "Add verified workspace photography or wait for clean CC0/PD source."
    if non_retryable or any(tok in low for tok in ("validation", "invalid", "corrupt", "unsafe", "blocked")):
        return "permanent", "Inspect diagnostics/quality errors and Regenerate or update input."
    return "temporary", "Automatic retry scheduled with exponential backoff."


def record_job_failure(
    job: AutomationJob,
    error_class: str,
    reason: str,
    uncertain_publish: bool = False,
    non_retryable: bool = False,
    *,
    provider_next_eligible_at=None,
    quota_next_eligible_at=None,
) -> AutomationJob:
    """Apply backoff retries, defer 429/quota cleanly without wasting retries, or require reconciliation."""
    classification, next_action = classify_failure(
        error_class,
        reason,
        uncertain_publish=uncertain_publish,
        non_retryable=non_retryable,
    )
    payload = dict(job.payload or {})
    payload["last_failed_at"] = timezone.now().isoformat()
    payload["failure_classification"] = classification
    payload["next_action"] = next_action

    job.error_class = error_class[:80]
    job.failure_classification = classification
    job.failure_reason = sanitize_error_message(reason)
    job.lease_expires_at = None
    job.worker_id = ""

    if uncertain_publish:
        payload["stage"] = "reconciliation_required"
        job.status = AutomationJob.Status.AWAITING_REVIEW
        job.requires_reconciliation = True
    elif classification == "rate_limited" and provider_next_eligible_at is not None:
        payload["stage"] = "waiting_for_provider"
        job.status = AutomationJob.Status.WAITING_FOR_PROVIDER
        job.next_eligible_at = provider_next_eligible_at
        job.scheduled_for = provider_next_eligible_at
    elif classification == "quota_exhausted" and quota_next_eligible_at is not None:
        payload["stage"] = "waiting_for_quota"
        job.status = AutomationJob.Status.WAITING_FOR_QUOTA
        job.next_eligible_at = quota_next_eligible_at
        job.scheduled_for = quota_next_eligible_at
    elif non_retryable:
        payload["stage"] = "failed"
        job.status = AutomationJob.Status.FAILED
    elif job.attempt_count < job.max_retries:
        backoff_minutes = 2 ** job.attempt_count
        next_try = timezone.now() + timedelta(minutes=backoff_minutes)
        payload["stage"] = "queued"
        job.status = AutomationJob.Status.QUEUED
        job.scheduled_for = next_try
        job.next_eligible_at = next_try
    else:
        payload["stage"] = "failed"
        job.status = AutomationJob.Status.FAILED

    job.payload = payload
    job.save()
    return job


def defer_job_for_provider(
    job: AutomationJob,
    *,
    next_eligible_at,
    reason: str,
    error_class: str = "ProviderRateLimited",
    payload_updates: dict[str, Any] | None = None,
) -> AutomationJob:
    """Pause a job until provider HTTP 429 cooldown expires without burning max_retries."""
    now = timezone.now()
    safe_next = next_eligible_at or (now + timedelta(minutes=5))
    with transaction.atomic():
        locked = AutomationJob.objects.select_for_update().get(id=job.id)
        payload = dict(locked.payload or {})
        if isinstance(payload_updates, dict):
            payload.update(payload_updates)
        payload["stage"] = "waiting_for_provider"
        payload["failure_classification"] = "rate_limited"
        payload["next_action"] = f"Auto-resumes after {safe_next.isoformat()}."
        locked.status = AutomationJob.Status.WAITING_FOR_PROVIDER
        locked.failure_classification = "rate_limited"
        locked.error_class = error_class[:80]
        locked.failure_reason = sanitize_error_message(reason)
        locked.next_eligible_at = safe_next
        locked.scheduled_for = safe_next
        locked.worker_id = ""
        locked.lease_expires_at = None
        locked.attempt_count = max(0, int(locked.attempt_count or 1) - 1)
        locked.payload = payload
        locked.save()
        return locked


def defer_job_for_quota(
    job: AutomationJob,
    *,
    next_eligible_at,
    reason: str,
    payload_updates: dict[str, Any] | None = None,
) -> AutomationJob:
    """Defer a job cleanly until free-tier quota window resets without permanent failure."""
    now = timezone.now()
    safe_next = next_eligible_at or (now + timedelta(hours=1))
    with transaction.atomic():
        locked = AutomationJob.objects.select_for_update().get(id=job.id)
        payload = dict(locked.payload or {})
        if isinstance(payload_updates, dict):
            payload.update(payload_updates)
        payload["stage"] = "waiting_for_quota"
        payload["failure_classification"] = "quota_exhausted"
        payload["next_action"] = f"Auto-resumes when free quota resets ({safe_next.isoformat()})."
        locked.status = AutomationJob.Status.WAITING_FOR_QUOTA
        locked.failure_classification = "quota_exhausted"
        locked.error_class = "QuotaGuardPaused"
        locked.failure_reason = sanitize_error_message(reason)
        locked.next_eligible_at = safe_next
        locked.scheduled_for = safe_next
        locked.worker_id = ""
        locked.lease_expires_at = None
        locked.payload = payload
        locked.save()
        return locked


def resume_waiting_jobs(workspace=None, now=None) -> dict[str, int]:
    """Re-queue WAITING_FOR_PROVIDER and WAITING_FOR_QUOTA jobs whose cooldown/quota window is now clear."""
    from .free_tier import check_free_tier_quota_for_generation

    ref = now or timezone.now()
    qs = AutomationJob.objects.filter(
        status__in=[AutomationJob.Status.WAITING_FOR_PROVIDER, AutomationJob.Status.WAITING_FOR_QUOTA]
    ).filter(Q(next_eligible_at__isnull=True) | Q(next_eligible_at__lte=ref))
    if workspace is not None:
        qs = qs.filter(workspace=workspace)

    resumed_provider = 0
    resumed_quota = 0
    quota_cache: dict[str, bool] = {}

    for job in list(qs.select_related("workspace")[:40]):
        if job.status == AutomationJob.Status.WAITING_FOR_QUOTA:
            ws_id = str(job.workspace_id)
            if ws_id not in quota_cache:
                qres = check_free_tier_quota_for_generation(job.workspace, resource_scope="render", record_alert=False)
                quota_cache[ws_id] = bool(qres.get("allowed"))
            if not quota_cache[ws_id]:
                continue
            resumed_quota += 1
        else:
            resumed_provider += 1

        payload = dict(job.payload or {})
        payload["stage"] = "resumed_from_wait"
        payload["resumed_at"] = ref.isoformat()
        job.status = AutomationJob.Status.QUEUED
        job.scheduled_for = ref
        job.next_eligible_at = None
        job.payload = payload
        job.save(update_fields=["status", "scheduled_for", "next_eligible_at", "payload", "updated_at"])

    return {"resumed_provider": resumed_provider, "resumed_quota": resumed_quota}


def defer_publishing_job(
    job: AutomationJob,
    *,
    delay_seconds: int = 30,
    payload_updates: dict[str, Any] | None = None,
    stage: str = "awaiting_container_ready",
) -> AutomationJob:
    """Safely defer a RUNNING publishing job to a future scheduler tick while keeping container state intact."""
    now = timezone.now()
    safe_delay = max(5, min(int(delay_seconds), 600))
    with transaction.atomic():
        locked = AutomationJob.objects.select_for_update().get(id=job.id)
        payload = dict(locked.payload or {})
        if isinstance(payload_updates, dict):
            payload.update(payload_updates)
        payload["stage"] = str(stage)[:64]
        payload["deferred_at"] = now.isoformat()
        payload["next_poll_after"] = (now + timedelta(seconds=safe_delay)).isoformat()

        locked.status = AutomationJob.Status.QUEUED
        locked.scheduled_for = now + timedelta(seconds=safe_delay)
        locked.worker_id = ""
        locked.lease_expires_at = None
        locked.heartbeat_at = now
        locked.error_class = ""
        locked.failure_reason = ""
        locked.requires_reconciliation = False
        locked.payload = payload
        locked.save(
            update_fields=[
                "status",
                "scheduled_for",
                "worker_id",
                "lease_expires_at",
                "heartbeat_at",
                "error_class",
                "failure_reason",
                "requires_reconciliation",
                "payload",
                "updated_at",
            ]
        )
        return locked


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


def _parse_iso_dt(raw: Any):
    if not raw or not isinstance(raw, str):
        return None
    from django.utils.dateparse import parse_datetime

    dt = parse_datetime(raw.strip())
    if dt is not None and timezone.is_naive(dt):
        dt = timezone.make_aware(dt, dt_timezone.utc)
    return dt


def _check_daily_render_quota(workspace, job_type: str, *, is_organic: bool = False) -> bool:
    """Enforce workspace daily render limits in IST separately for organic vs affiliate jobs."""
    ref = timezone.now().astimezone(IST)
    start_ist = ref.replace(hour=0, minute=0, second=0, microsecond=0)
    end_ist = start_ist + timedelta(days=1)
    qs = AutomationJob.objects.filter(
        workspace=workspace,
        job_type=job_type,
        created_at__gte=start_ist,
        created_at__lt=end_ist,
        status__in=[AutomationJob.Status.RUNNING, AutomationJob.Status.COMPLETED],
    ).only("id", "payload")
    jobs = list(qs)
    if is_organic:
        from .models import OrganicContentConfig

        count = sum(1 for j in jobs if isinstance(j.payload, dict) and j.payload.get("mode") == "organic")
        cfg = OrganicContentConfig.objects.filter(workspace=workspace).first()
        if job_type == AutomationJob.JobType.RENDER_VIDEO:
            limit = int(cfg.max_reels_per_day) if cfg else 2
        else:
            limit = int(cfg.max_posts_per_day) if cfg else 3
    else:
        count = sum(1 for j in jobs if not (isinstance(j.payload, dict) and j.payload.get("mode") == "organic"))
        limit = (
            workspace.max_reels_per_day
            if job_type == AutomationJob.JobType.RENDER_VIDEO
            else workspace.max_images_per_day
        )
    return count < max(0, limit)


def collect_render_dispatch_plan(
    max_dispatches: int = 5,
    cooldown_seconds: int = DISPATCH_COOLDOWN_SECONDS,
) -> dict[str, Any]:
    """Discover eligible queued affiliate + organic render jobs and return full skip diagnostics."""
    from .free_tier import check_free_tier_quota_for_generation

    now = timezone.now()
    resume_summary = resume_waiting_jobs(now=now)
    cooldown_cutoff = now - timedelta(seconds=cooldown_seconds)
    queued_all = list(
        AutomationJob.objects.filter(
            status=AutomationJob.Status.QUEUED,
            job_type__in=RENDER_JOB_TYPES,
        )
        .select_related("workspace")
        .order_by("scheduled_for", "created_at")[: max(10, max_dispatches * 8)]
    )

    from .models import OrganicContentConfig

    enabled_organic_ws_ids = {
        str(ws_id)
        for ws_id in OrganicContentConfig.objects.filter(enabled=True).values_list("workspace_id", flat=True)
    }

    quota_cache: dict[str, dict[str, Any]] = {}
    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    organic_queued_count = 0

    for job in queued_all:
        ws_id = str(job.workspace_id)
        payload = job.payload if isinstance(job.payload, dict) else {}
        is_organic = payload.get("mode") == "organic"
        is_manual = bool(payload.get("manual_render", False))
        mode = "organic" if is_organic else ("manual" if is_manual else "affiliate")
        if is_organic:
            organic_queued_count += 1

        def _skip(reason: str, *, error_class: str = "", detail: str = "") -> None:
            entry: dict[str, Any] = {
                "job_id": str(job.id),
                "workspace_id": ws_id,
                "job_type": job.job_type,
                "mode": mode,
                "reason": reason,
            }
            if error_class:
                entry["error_class"] = error_class[:80]
            if detail:
                entry["detail"] = sanitize_error_message(detail, max_length=200)
            skipped.append(entry)

        try:
            # Eligibility gate (independent for Organic Content Mode)
            if is_organic:
                if not is_manual and ws_id not in enabled_organic_ws_ids:
                    _skip("organic_mode_disabled")
                    continue
            elif not is_manual:
                if job.workspace.global_pause:
                    _skip("workspace_global_pause")
                    continue
                if not job.workspace.automation_enabled:
                    _skip("workspace_automation_disabled")
                    continue

            # Backoff / scheduled_for gate
            if job.scheduled_for and job.scheduled_for > now:
                _skip("retry_backoff_or_future_schedule")
                continue

            # Bounded retry gate
            if job.attempt_count >= job.max_retries:
                _skip("max_retries_exceeded")
                continue

            # Free-tier quota gate (STRICT_FREE_MODE / ₹0 budget protection)
            if ws_id not in quota_cache:
                quota_cache[ws_id] = check_free_tier_quota_for_generation(
                    job.workspace,
                    resource_scope="render",
                    record_alert=True,
                )
            if not quota_cache[ws_id]["allowed"]:
                defer_job_for_quota(
                    job,
                    next_eligible_at=now + timedelta(hours=2),
                    reason="; ".join(quota_cache[ws_id].get("pause_reasons") or ["Free-tier quota limit reached."]),
                )
                _skip("free_tier_quota_reached")
                continue

            # Separate daily render quota (never starves organic Reels behind affiliate Reels)
            if not is_manual and not _check_daily_render_quota(job.workspace, job.job_type, is_organic=is_organic):
                _skip("daily_render_quota_reached")
                continue

            # Dispatch deduplication cooldown
            last_dispatched = _parse_iso_dt(payload.get("dispatched_at"))
            if last_dispatched and last_dispatched > cooldown_cutoff:
                _skip("dispatch_cooldown_active")
                continue
            last_err_at = _parse_iso_dt(payload.get("last_dispatch_error_at"))
            if last_err_at and last_err_at > cooldown_cutoff:
                _skip("dispatch_error_cooldown_active")
                continue

            if len(candidates) >= max_dispatches:
                _skip("max_dispatches_per_tick_reached")
                continue

            workflow = (
                "image-render.yml"
                if job.job_type == AutomationJob.JobType.RENDER_IMAGE
                else "video-render.yml"
            )
            inputs: dict[str, str] = {"job_id": str(job.id)}
            if job.job_type == AutomationJob.JobType.RENDER_VIDEO and payload.get("project_id"):
                inputs["project_id"] = str(payload["project_id"])

            candidates.append(
                {
                    "job_id": str(job.id),
                    "workspace_id": ws_id,
                    "job_type": job.job_type,
                    "mode": mode,
                    "organic_post_id": str(payload.get("organic_post_id") or "") if is_organic else "",
                    "workflow": workflow,
                    "inputs": inputs,
                    "manual_render": is_manual,
                    "attempt_count": int(job.attempt_count or 0),
                    "max_retries": int(job.max_retries or 3),
                }
            )
        except Exception as exc:
            logger.exception(
                "scheduler.dispatch_plan.job_error job_id=%s workspace_id=%s error_class=%s",
                job.id,
                ws_id,
                type(exc).__name__,
            )
            _skip("evaluation_error", error_class=type(exc).__name__, detail=str(exc))

    return {
        "queued_render_jobs": len(queued_all),
        "queued_organic_render_jobs": organic_queued_count,
        "candidates": candidates,
        "skipped": skipped,
    }


def get_render_dispatch_candidates(
    max_dispatches: int = 5,
    cooldown_seconds: int = DISPATCH_COOLDOWN_SECONDS,
) -> list[dict[str, Any]]:
    """List eligible queued render jobs (affiliate + independent organic + manual)."""
    plan = collect_render_dispatch_plan(max_dispatches=max_dispatches, cooldown_seconds=cooldown_seconds)
    return plan["candidates"]


def mark_job_dispatched(job_id: str, dispatcher: str = "scheduler", error: str = "") -> bool:
    """Atomically record dispatch timestamp/error to prevent duplicate workflow dispatches."""
    now = timezone.now()
    with transaction.atomic():
        job = AutomationJob.objects.select_for_update().filter(id=job_id).first()
        if not job:
            return False
        payload = dict(job.payload or {})
        if error:
            payload["last_dispatch_error"] = sanitize_error_message(error)
            payload["last_dispatch_error_at"] = now.isoformat()
        else:
            payload["dispatched_at"] = now.isoformat()
            payload["dispatched_by"] = dispatcher[:64]
            payload["dispatch_count"] = int(payload.get("dispatch_count", 0) or 0) + 1
            payload.pop("last_dispatch_error", None)
            payload.pop("last_dispatch_error_at", None)
        job.payload = payload
        job.save(update_fields=["payload", "updated_at"])
        return True


def dispatch_github_workflow(workflow_file: str, inputs: dict[str, str], ref: str | None = None) -> tuple[bool, str]:
    """Trigger GitHub Actions workflow_dispatch safely when server credentials are configured."""
    token = (getattr(settings, "GITHUB_ACTIONS_TOKEN", "") or "").strip()
    repo = (getattr(settings, "GITHUB_REPOSITORY", "") or "").strip()
    target_ref = (ref or getattr(settings, "GITHUB_ACTIONS_REF", "") or "main").strip() or "main"
    if not token or not repo:
        return False, "GitHub Actions dispatch credentials not configured on server."
    url = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow_file}/dispatches"
    try:
        resp = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={"ref": target_ref, "inputs": inputs},
            timeout=15,
        )
        if resp.status_code in (200, 201, 204):
            return True, "dispatched"
        return False, sanitize_error_message(f"GitHub API returned HTTP {resp.status_code}")
    except Exception as exc:
        return False, sanitize_error_message(str(exc))


def _extract_scheduled_post_id_from_job(job: AutomationJob) -> str | None:
    payload = job.payload if isinstance(job.payload, dict) else {}
    raw = payload.get("scheduled_post_id")
    if raw:
        return str(raw)
    idem = str(job.idempotency_key or "")
    for prefix in ("publish_post:", "prepare_publishing:"):
        if idem.startswith(prefix):
            return idem[len(prefix):]
    return None


def get_cancelled_post_ids_for_workspace(workspace, post_ids: list[str] | None = None) -> set[str]:
    """Return ScheduledPost IDs whose latest publishing job is CANCELLED.

    Ensures previously cancelled dry-run jobs do not keep consuming daily quota
    even if an older linked ScheduledPost row remained in planned/ready status.
    """
    target_set = {str(pid) for pid in post_ids} if post_ids is not None else None
    if target_set is not None and not target_set:
        return set()

    jobs = (
        AutomationJob.objects.filter(
            workspace=workspace,
            job_type__in=PUBLISHING_JOB_TYPES,
        )
        .order_by("updated_at", "created_at")
        .only("id", "status", "idempotency_key", "payload", "updated_at", "created_at")
    )
    latest_status_by_post: dict[str, str] = {}
    for job in jobs:
        pid = _extract_scheduled_post_id_from_job(job)
        if not pid:
            continue
        if target_set is not None and pid not in target_set:
            continue
        latest_status_by_post[pid] = job.status

    return {
        pid
        for pid, latest_status in latest_status_by_post.items()
        if latest_status == AutomationJob.Status.CANCELLED
    }


def find_publishing_jobs_for_post(post: ScheduledPost):
    """Return publishing AutomationJobs linked to a ScheduledPost by payload or idempotency key."""
    pid = str(post.id)
    return AutomationJob.objects.filter(
        workspace_id=post.workspace_id,
        job_type__in=PUBLISHING_JOB_TYPES,
    ).filter(
        Q(payload__scheduled_post_id=pid)
        | Q(idempotency_key=f"publish_post:{pid}")
        | Q(idempotency_key=f"prepare_publishing:{pid}")
    )


def sync_cancelled_post_for_job(job: AutomationJob, reason: str = "Cancelled: automation job cancelled.") -> ScheduledPost | None:
    """Mark the linked non-published ScheduledPost as SKIPPED when its publishing job is cancelled."""
    if job.job_type not in PUBLISHING_JOB_TYPES:
        return None
    pid = _extract_scheduled_post_id_from_job(job)
    if not pid:
        return None
    post = ScheduledPost.objects.filter(id=pid, workspace_id=job.workspace_id).first()
    if not post:
        return None
    if post.status == ScheduledPost.Status.PUBLISHED or hasattr(post, "publication"):
        return None

    has_other_active = (
        find_publishing_jobs_for_post(post)
        .exclude(id=job.id)
        .filter(status__in=[AutomationJob.Status.QUEUED, AutomationJob.Status.RUNNING])
        .exists()
    )
    if has_other_active:
        return None

    clean_reason = (reason or "Cancelled: automation job cancelled.").strip()[:300]
    if post.status != ScheduledPost.Status.SKIPPED or post.skip_reason != clean_reason:
        post.status = ScheduledPost.Status.SKIPPED
        post.skip_reason = clean_reason
        post.save(update_fields=["status", "skip_reason", "updated_at"])
    return post


def sync_cancelled_jobs_for_post(post: ScheduledPost, reason: str = "Cancelled: scheduled post cancelled.") -> int:
    """Cancel linked queued/failed/awaiting publishing jobs when a ScheduledPost is cancelled or deleted."""
    jobs = list(
        find_publishing_jobs_for_post(post).filter(
            status__in=[
                AutomationJob.Status.QUEUED,
                AutomationJob.Status.FAILED,
                AutomationJob.Status.AWAITING_REVIEW,
            ]
        )
    )
    clean_reason = (reason or "Cancelled: scheduled post cancelled.").strip()[:300]
    cancelled_count = 0
    for job in jobs:
        payload = dict(job.payload or {})
        payload["cancelled_reason"] = clean_reason
        payload["stage"] = "cancelled"
        job.status = AutomationJob.Status.CANCELLED
        job.lease_expires_at = None
        job.worker_id = ""
        job.payload = payload
        job.save(update_fields=["status", "lease_expires_at", "worker_id", "payload", "updated_at"])
        cancelled_count += 1
    return cancelled_count


def count_active_scheduled_posts(workspace, content_kind: str, target_dt=None, *, exclude_post_id=None) -> int:
    """Count scheduled posts in Asia/Kolkata IST day that legitimately consume daily quota."""
    ref = (target_dt or timezone.now()).astimezone(IST)
    start_ist = ref.replace(hour=0, minute=0, second=0, microsecond=0)
    end_ist = start_ist + timedelta(days=1)

    qs = (
        ScheduledPost.objects.filter(
            workspace=workspace,
            content_kind=content_kind,
            scheduled_for__gte=start_ist,
            scheduled_for__lt=end_ist,
        )
        .exclude(status=ScheduledPost.Status.SKIPPED)
    )
    if exclude_post_id is not None:
        qs = qs.exclude(id=exclude_post_id)

    rows = list(qs.values_list("id", "status"))
    if not rows:
        return 0

    non_published_ids = [str(pid) for pid, st in rows if st != ScheduledPost.Status.PUBLISHED]
    cancelled_ids = get_cancelled_post_ids_for_workspace(workspace, non_published_ids)

    return sum(
        1
        for pid, st in rows
        if st == ScheduledPost.Status.PUBLISHED or str(pid) not in cancelled_ids
    )


def check_daily_quota(workspace, content_kind: str, target_dt=None) -> tuple[bool, int, int]:
    """Enforce daily image (default 6) and Reel (default 2) limits in Asia/Kolkata."""
    count = count_active_scheduled_posts(workspace, content_kind, target_dt=target_dt)
    limit = workspace.max_reels_per_day if content_kind == "reel" else workspace.max_images_per_day
    return count < limit, count, limit


def get_workspace_publishing_safeguards(workspace) -> dict[str, Any]:
    """Return authoritative server + workspace publishing safeguard gates and live-readiness blockers."""
    server_dry_run = bool(getattr(settings, "DRY_RUN", True))
    server_allow_live = bool(getattr(settings, "ALLOW_LIVE_PUBLISHING", False))
    server_scheduled_live = bool(getattr(settings, "ENABLE_SCHEDULED_LIVE_PUBLISHING", False))
    server_automation = bool(getattr(settings, "AUTOMATION_ENABLED", False))

    ws_preview_mode = bool(getattr(workspace, "preview_mode", True))
    ws_automation_enabled = bool(getattr(workspace, "automation_enabled", False))
    ws_global_pause = bool(getattr(workspace, "global_pause", True))

    blockers: list[str] = []
    if server_dry_run:
        blockers.append("Server DRY_RUN is enabled.")
    if not server_allow_live:
        blockers.append("Server ALLOW_LIVE_PUBLISHING is disabled.")
    if not server_scheduled_live:
        blockers.append("Server ENABLE_SCHEDULED_LIVE_PUBLISHING is disabled.")
    if not server_automation:
        blockers.append("Server AUTOMATION_ENABLED is disabled.")
    if ws_preview_mode:
        blockers.append("Workspace preview mode is enabled.")
    if not ws_automation_enabled:
        blockers.append("Workspace automation is disabled.")
    if ws_global_pause:
        blockers.append("Workspace is paused (global pause is active).")

    live_allowed = len(blockers) == 0
    return {
        "server": {
            "dry_run": server_dry_run,
            "allow_live_publishing": server_allow_live,
            "enable_scheduled_live_publishing": server_scheduled_live,
            "automation_enabled": server_automation,
        },
        "workspace": {
            "preview_mode": ws_preview_mode,
            "automation_enabled": ws_automation_enabled,
            "global_pause": ws_global_pause,
        },
        "live_publishing_allowed": live_allowed,
        "effective_mode": "live_permitted" if live_allowed else "dry_run_only",
        "blockers": blockers,
        "reason": blockers[0] if blockers else "Live publishing permitted.",
    }


def is_live_publishing_allowed(workspace) -> tuple[bool, str]:
    """Double-gated publishing safeguard checking server env flags and workspace state."""
    safeguards = get_workspace_publishing_safeguards(workspace)
    return bool(safeguards["live_publishing_allowed"]), str(safeguards["reason"])
