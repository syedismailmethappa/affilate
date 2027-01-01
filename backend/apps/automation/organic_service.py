"""Orchestration service for independent Instagram Organic Content Mode.

Runs completely independently of Amazon API approval, Cuelinks verification, or affiliate products.
Enforces Strict Free Mode (₹0 budget), duplicate prevention, Asia/Kolkata scheduling slots,
owner-only live authorization, safe retries, Telegram notifications, and real analytics.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
import logging
import re
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from apps.accounts.models import AuditLog, Workspace
from apps.analytics.models import Notification
from apps.analytics.services import send_workspace_telegram_message
from .models import (
    AutomationJob,
    OrganicContentConfig,
    OrganicContentPost,
    _default_organic_schedule_slots,
)
from .organic_planner import (
    build_organic_post_draft,
    evaluate_organic_quality_gate,
    select_next_organic_topic,
)
from .publisher import fetch_organic_post_insights, publish_organic_post_to_instagram
from .queue import enqueue_job

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
ADVANCE_PREP_HOUR_IST = 18
MAX_PUBLISH_DELAY_MINUTES = 120


def _get_ist_now() -> datetime:
    return timezone.now().astimezone(IST)


def _get_server_live_gates() -> dict[str, Any]:
    dry_run = bool(getattr(settings, "DRY_RUN", True))
    allow_live = bool(getattr(settings, "ALLOW_LIVE_PUBLISHING", False))
    sched_live = bool(getattr(settings, "ENABLE_SCHEDULED_LIVE_PUBLISHING", False))
    auto_enabled = bool(getattr(settings, "AUTOMATION_ENABLED", False))
    strict_free = bool(getattr(settings, "STRICT_FREE_MODE", True))
    budget = int(getattr(settings, "MONTHLY_PAID_API_BUDGET_INR", 0) or 0)
    return {
        "strict_free_mode": strict_free,
        "monthly_paid_api_budget_inr": budget,
        "server_dry_run": dry_run,
        "allow_live_publishing": allow_live,
        "enable_scheduled_live_publishing": sched_live,
        "automation_enabled": auto_enabled,
        "server_live_ready": (not dry_run) and allow_live and sched_live and auto_enabled,
    }


def get_or_create_organic_config(workspace: Workspace) -> OrganicContentConfig:
    cfg, _ = OrganicContentConfig.objects.get_or_create(
        workspace=workspace,
        defaults={
            "enabled": False,
            "live_publishing_enabled": False,
            "timezone": "Asia/Kolkata",
            "brand_name": "ISMAA",
            "instagram_handle": "ismaa_products24l7",
            "schedule_slots": _default_organic_schedule_slots(),
            "languages": ["en", "ta"],
            "max_posts_per_day": 3,
            "max_reels_per_day": 2,
        },
    )
    return cfg


def _sanitize_schedule_slots(raw_slots: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_slots, list) or not raw_slots:
        return _default_organic_schedule_slots()
    cleaned: list[dict[str, Any]] = []
    seen_times: set[str] = set()
    for item in raw_slots[:6]:
        if not isinstance(item, dict):
            continue
        t_raw = str(item.get("time_ist") or "").strip()
        if not _HHMM_RE.match(t_raw) or t_raw in seen_times:
            continue
        fmt = str(item.get("content_format") or "carousel").strip().lower()
        if fmt not in ("image", "carousel", "reel"):
            fmt = "carousel"
        lang = str(item.get("language") or "en").strip().lower()
        if lang not in ("en", "ta", "bilingual"):
            lang = "en"
        seen_times.add(t_raw)
        cleaned.append(
            {
                "time_ist": t_raw,
                "content_format": fmt,
                "language": lang,
                "label": str(item.get("label") or f"{fmt.title()} {t_raw} IST").strip()[:80],
                "enabled": bool(item.get("enabled", True)),
            }
        )
    return sorted(cleaned, key=lambda s: s["time_ist"]) if cleaned else _default_organic_schedule_slots()


def configure_organic_mode(
    workspace: Workspace,
    data: dict[str, Any],
    *,
    actor_user=None,
    actor_role: str = "",
) -> dict[str, Any]:
    """Update Organic Content Mode configuration safely with owner-only live authorization."""
    cfg = get_or_create_organic_config(workspace)
    update_fields: list[str] = ["updated_at"]

    if "enabled" in data:
        cfg.enabled = bool(data["enabled"])
        update_fields.append("enabled")

    if "brand_name" in data and str(data["brand_name"]).strip():
        cfg.brand_name = str(data["brand_name"]).strip()[:60]
        update_fields.append("brand_name")

    if "instagram_handle" in data and str(data["instagram_handle"]).strip():
        cfg.instagram_handle = str(data["instagram_handle"]).strip().lstrip("@")[:80]
        update_fields.append("instagram_handle")

    if "schedule_slots" in data:
        cfg.schedule_slots = _sanitize_schedule_slots(data["schedule_slots"])
        update_fields.append("schedule_slots")

    if "languages" in data and isinstance(data["languages"], list):
        langs = [str(l).strip().lower() for l in data["languages"] if str(l).strip().lower() in ("en", "ta", "bilingual")]
        if langs:
            cfg.languages = list(dict.fromkeys(langs))
            update_fields.append("languages")

    if "max_posts_per_day" in data:
        cfg.max_posts_per_day = max(1, min(5, int(data["max_posts_per_day"])))
        update_fields.append("max_posts_per_day")

    if "max_reels_per_day" in data:
        cfg.max_reels_per_day = max(0, min(3, int(data["max_reels_per_day"])))
        update_fields.append("max_reels_per_day")

    if "live_publishing_enabled" in data:
        wants_live = bool(data["live_publishing_enabled"])
        if wants_live:
            if actor_role != "owner":
                return {
                    "ok": False,
                    "error": "Only the workspace owner can authorize live Organic Instagram publishing.",
                }
            phrase = str(data.get("confirmation_phrase") or "").strip().upper()
            if phrase != OrganicContentConfig.LIVE_CONFIRMATION_PHRASE:
                return {
                    "ok": False,
                    "error": f"Explicit confirmation phrase required: '{OrganicContentConfig.LIVE_CONFIRMATION_PHRASE}'.",
                }
            cfg.live_publishing_enabled = True
            cfg.live_authorized_by = str(getattr(actor_user, "email", None) or "owner")[:160]
            cfg.live_authorized_at = timezone.now()
            update_fields.extend(["live_publishing_enabled", "live_authorized_by", "live_authorized_at"])
        else:
            cfg.live_publishing_enabled = False
            update_fields.append("live_publishing_enabled")

    cfg.save(update_fields=list(dict.fromkeys(update_fields)))
    AuditLog.objects.create(
        workspace=workspace,
        actor=actor_user if actor_user is not None and getattr(actor_user, "is_authenticated", False) else None,
        action="automation.organic.configured",
        resource_type="OrganicContentConfig",
        resource_id=str(cfg.id),
        summary=f"Organic mode enabled={cfg.enabled}, live={cfg.live_publishing_enabled}",
        metadata={
            "enabled": cfg.enabled,
            "live_publishing_enabled": cfg.live_publishing_enabled,
            "slots": cfg.schedule_slots,
        },
    )
    return {"ok": True, "config": serialize_organic_config(cfg)}


def _mark_organic_notification_sent(post: OrganicContentPost, key: str) -> None:
    diag = dict(post.diagnostics) if isinstance(post.diagnostics, dict) else {}
    notified = dict(diag.get("notifications") or {})
    notified[key] = timezone.now().isoformat()
    diag["notifications"] = notified
    post.diagnostics = diag
    post.save(update_fields=["diagnostics", "updated_at"])


def _was_organic_notification_sent(post: OrganicContentPost, key: str) -> bool:
    diag = post.diagnostics if isinstance(post.diagnostics, dict) else {}
    notified = diag.get("notifications") if isinstance(diag.get("notifications"), dict) else {}
    return bool(notified.get(key))


def notify_organic_render_started(
    workspace_id: str,
    organic_post_id: str,
    job_id: str,
    workflow: str,
) -> bool:
    """Send deduplicated Telegram notification when an organic render workflow is dispatched."""
    post = OrganicContentPost.objects.select_related("workspace").filter(
        id=organic_post_id, workspace_id=workspace_id
    ).first()
    if not post:
        return False
    notif_key = f"render_started:{job_id}"
    if _was_organic_notification_sent(post, notif_key):
        return False
    delivered = _notify_organic_event(
        post.workspace,
        f"Organic {post.content_format.title()} Rendering Started",
        (
            f"{post.topic_title} ({post.language.upper()})\n"
            f"Workflow: {workflow}\n"
            f"Job ID: {job_id}"
        ),
    )
    _mark_organic_notification_sent(post, notif_key)
    return delivered


def _queue_organic_render_job(post: OrganicContentPost, *, allow_retry_suffix: bool = False) -> AutomationJob | None:
    job_type = (
        AutomationJob.JobType.RENDER_VIDEO
        if post.content_format == OrganicContentPost.Format.REEL
        else AutomationJob.JobType.RENDER_IMAGE
    )
    existing_active = AutomationJob.objects.filter(
        workspace=post.workspace,
        job_type=job_type,
        status__in=[AutomationJob.Status.QUEUED, AutomationJob.Status.RUNNING],
        payload__organic_post_id=str(post.id),
    ).order_by("-created_at").first()
    if existing_active:
        return existing_active

    idem_key = f"organic_render:{post.id}"
    if allow_retry_suffix and post.retry_count > 0:
        idem_key = f"organic_render:{post.id}:r{post.retry_count}"
    job, _ = enqueue_job(
        workspace=post.workspace,
        job_type=job_type,
        idempotency_key=idem_key,
        payload={
            "mode": "organic",
            "organic_post_id": str(post.id),
            "content_format": post.content_format,
            "language": post.language,
            "category": post.category,
        },
        max_retries=3,
    )
    # If an old failed/cancelled job matched the exact same idempotency_key, re-queue only if within retry bounds.
    if (
        job.status == AutomationJob.Status.FAILED
        and int(job.attempt_count or 0) < int(job.max_retries or 3)
        and allow_retry_suffix
    ):
        job.status = AutomationJob.Status.QUEUED
        job.scheduled_for = timezone.now() + timedelta(minutes=2 ** max(1, int(job.attempt_count or 1)))
        job.worker_id = ""
        job.lease_expires_at = None
        job.save(update_fields=["status", "scheduled_for", "worker_id", "lease_expires_at", "updated_at"])
    return job


def generate_organic_post(
    workspace: Workspace,
    *,
    content_format: str = "carousel",
    language: str = "en",
    preferred_category: str | None = None,
    scheduled_for: datetime | None = None,
    slot_time_ist: str = "",
    idempotency_key: str | None = None,
    enqueue_render: bool = False,
) -> dict[str, Any]:
    """Generate a single original, duplicate-checked OrganicContentPost."""
    cfg = get_or_create_organic_config(workspace)

    if idempotency_key:
        existing = OrganicContentPost.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return {"ok": True, "created": False, "post": existing}

    recent_qs = OrganicContentPost.objects.filter(workspace=workspace).order_by("-created_at")[:40]
    used_keys = {p.topic_key for p in recent_qs if p.topic_key}
    recent_captions = [p.caption for p in recent_qs if p.caption]
    recent_hashes = {p.caption_hash for p in recent_qs if p.caption_hash}

    topic = select_next_organic_topic(
        used_topic_keys=used_keys,
        preferred_category=preferred_category,
        recent_captions=recent_captions,
    )
    draft = build_organic_post_draft(
        topic=topic,
        language=language,
        content_format=content_format,
        brand_name=cfg.brand_name,
        instagram_handle=cfg.instagram_handle,
        used_topic_keys=used_keys,
        recent_captions=recent_captions,
        variation_index=len(used_keys),
    )

    if draft["caption_hash"] in recent_hashes:
        draft = build_organic_post_draft(
            topic=topic,
            language=language,
            content_format=content_format,
            brand_name=cfg.brand_name,
            instagram_handle=cfg.instagram_handle,
            used_topic_keys=used_keys,
            recent_captions=recent_captions,
            variation_index=len(used_keys) + 1,
        )

    final_idem = idempotency_key or f"organic:{workspace.id}:{draft['topic_key']}:{timezone.now().strftime('%Y%m%d%H%M%S%f')}"
    gates = _get_server_live_gates()
    is_dry = not (cfg.live_publishing_enabled and gates["server_live_ready"] and not workspace.global_pause)

    post = OrganicContentPost.objects.create(
        workspace=workspace,
        topic_key=draft["topic_key"],
        topic_title=draft["topic_title"],
        category=draft["category"],
        language=draft["language"],
        content_format=draft["content_format"],
        hook=draft["hook"],
        script_slides=draft["script_slides"],
        caption=draft["caption"],
        caption_hash=draft["caption_hash"],
        hashtags=draft["hashtags"],
        cta_text=draft["cta_text"],
        quality_passed=draft["quality_passed"],
        quality_errors=draft["quality_errors"],
        quality_score=draft["quality_score"],
        scheduled_for=scheduled_for,
        slot_time_ist=slot_time_ist,
        idempotency_key=final_idem,
        status=OrganicContentPost.Status.PREVIEW if draft["quality_passed"] else OrganicContentPost.Status.DRAFT,
        is_dry_run=is_dry,
    )

    render_job = None
    if enqueue_render and post.quality_passed:
        render_job = _queue_organic_render_job(post)

    return {
        "ok": True,
        "created": True,
        "post": post,
        "render_job_id": str(render_job.id) if render_job else None,
    }


def ensure_daily_organic_plan(
    workspace: Workspace,
    *,
    target_date_ist: date | None = None,
    enqueue_render: bool = True,
) -> dict[str, Any]:
    """Idempotently plan daily Organic Content slots in Asia/Kolkata without exceeding daily quotas."""
    cfg = get_or_create_organic_config(workspace)
    now_ist = _get_ist_now()
    day = target_date_ist or now_ist.date()

    day_start = datetime.combine(day, time(0, 0), tzinfo=IST)
    day_end = day_start + timedelta(days=1)

    existing_day = list(
        OrganicContentPost.objects.filter(
            workspace=workspace,
            scheduled_for__gte=day_start,
            scheduled_for__lt=day_end,
        ).exclude(status=OrganicContentPost.Status.SKIPPED)
    )
    total_count = len(existing_day)
    reel_count = sum(1 for p in existing_day if p.content_format == OrganicContentPost.Format.REEL)

    planned: list[dict[str, Any]] = []
    skipped_slots: list[dict[str, Any]] = []

    for slot in (cfg.schedule_slots or _default_organic_schedule_slots()):
        if not slot.get("enabled", True):
            continue
        t_str = str(slot.get("time_ist") or "").strip()
        if not _HHMM_RE.match(t_str):
            continue
        fmt = str(slot.get("content_format") or "carousel").strip().lower()
        lang = str(slot.get("language") or "en").strip().lower()
        hh, mm = int(t_str[:2]), int(t_str[3:5])
        slot_dt = datetime.combine(day, time(hh, mm), tzinfo=IST)
        idem = f"organic_slot:{workspace.id}:{day.isoformat()}:{t_str}"

        if OrganicContentPost.objects.filter(idempotency_key=idem).exists():
            skipped_slots.append({"time_ist": t_str, "reason": "already_planned"})
            continue
        if total_count >= int(cfg.max_posts_per_day or 3):
            skipped_slots.append({"time_ist": t_str, "reason": "max_posts_per_day_reached"})
            continue
        if fmt == "reel" and reel_count >= int(cfg.max_reels_per_day or 2):
            skipped_slots.append({"time_ist": t_str, "reason": "max_reels_per_day_reached"})
            continue

        res = generate_organic_post(
            workspace,
            content_format=fmt,
            language=lang,
            scheduled_for=slot_dt,
            slot_time_ist=t_str,
            idempotency_key=idem,
            enqueue_render=enqueue_render,
        )
        if res.get("created") and res.get("post"):
            p = res["post"]
            total_count += 1
            if p.content_format == OrganicContentPost.Format.REEL:
                reel_count += 1
            planned.append(
                {
                    "id": str(p.id),
                    "time_ist": t_str,
                    "content_format": p.content_format,
                    "language": p.language,
                    "topic_title": p.topic_title,
                    "quality_passed": p.quality_passed,
                }
            )

    if planned:
        summary_lines = [
            f"- {item['time_ist']} IST | {item['content_format']} ({item['language']}) | {item['topic_title'][:50]}"
            for item in planned
        ]
        _notify_organic_event(
            workspace,
            f"Organic Content Planned ({day.isoformat()} IST)",
            "\n".join(summary_lines),
        )

    cfg.last_planned_date_ist = day
    cfg.last_run_at = timezone.now()
    cfg.save(update_fields=["last_planned_date_ist", "last_run_at", "updated_at"])
    return {
        "date_ist": day.isoformat(),
        "planned_count": len(planned),
        "planned": planned,
        "skipped": skipped_slots,
    }


def recover_missing_organic_render_jobs(workspace: Workspace) -> dict[str, Any]:
    """Ensure eligible organic posts without media have an active queued/running render job."""
    pending_posts = list(
        OrganicContentPost.objects.filter(
            workspace=workspace,
            quality_passed=True,
            status__in=[
                OrganicContentPost.Status.PREVIEW,
                OrganicContentPost.Status.DRAFT,
                OrganicContentPost.Status.RENDERING,
            ],
        ).order_by("scheduled_for", "created_at")[:10]
    )
    requeued: list[str] = []
    skipped: list[dict[str, str]] = []
    for post in pending_posts:
        if post.media_urls:
            continue
        if int(post.retry_count or 0) >= int(post.max_retries or 3):
            skipped.append({"post_id": str(post.id), "reason": "max_retries_exceeded"})
            continue
        job_type = (
            AutomationJob.JobType.RENDER_VIDEO
            if post.content_format == OrganicContentPost.Format.REEL
            else AutomationJob.JobType.RENDER_IMAGE
        )
        has_active = AutomationJob.objects.filter(
            workspace=workspace,
            job_type=job_type,
            status__in=[AutomationJob.Status.QUEUED, AutomationJob.Status.RUNNING],
            payload__organic_post_id=str(post.id),
        ).exists()
        if has_active:
            continue
        # Reset stuck RENDERING status if no active worker job exists anymore.
        if post.status == OrganicContentPost.Status.RENDERING:
            post.status = OrganicContentPost.Status.PREVIEW
            post.save(update_fields=["status", "updated_at"])
        job = _queue_organic_render_job(post, allow_retry_suffix=True)
        if job and job.status == AutomationJob.Status.QUEUED:
            requeued.append(str(job.id))
    return {"requeued_count": len(requeued), "requeued_job_ids": requeued, "skipped": skipped}


def _emit_pending_organic_render_notifications(workspace: Workspace) -> int:
    """Deliver deduplicated Telegram notifications for completed/failed organic renders."""
    sent = 0
    recent_posts = list(
        OrganicContentPost.objects.filter(
            workspace=workspace,
            status__in=[OrganicContentPost.Status.READY, OrganicContentPost.Status.FAILED],
            updated_at__gte=timezone.now() - timedelta(days=2),
        ).order_by("-updated_at")[:15]
    )
    for post in recent_posts:
        if post.status == OrganicContentPost.Status.READY and post.media_urls:
            if not _was_organic_notification_sent(post, "render_completed"):
                preview_url = str(post.media_urls[0])
                _notify_organic_event(
                    workspace,
                    f"Organic {post.content_format.title()} Render Completed",
                    f"{post.topic_title} ({post.language.upper()})\nPreview: {preview_url}",
                    severity="success",
                )
                _mark_organic_notification_sent(post, "render_completed")
                sent += 1
        elif post.status == OrganicContentPost.Status.FAILED and post.last_error:
            err_key = f"render_failed:{post.retry_count}"
            if not _was_organic_notification_sent(post, err_key):
                _notify_organic_event(
                    workspace,
                    f"Organic {post.content_format.title()} Render Failed",
                    f"{post.topic_title}\nReason: {post.last_error}",
                    severity="warning",
                )
                _mark_organic_notification_sent(post, err_key)
                sent += 1
    return sent


def _notify_organic_event(workspace: Workspace, title: str, message: str, severity: str = "info") -> bool:
    delivered = False
    try:
        delivered = bool(send_workspace_telegram_message(workspace, f"{title}\n{message}"))
    except Exception:
        delivered = False
    Notification.objects.create(
        workspace=workspace,
        event_type="organic.autopilot",
        severity=severity,
        title=title[:180],
        message=message,
        delivered_telegram=delivered,
    )
    return delivered


def run_organic_autopilot_tick(*, worker_id: str = "scheduler", workspace_id: str | None = None) -> dict[str, Any]:
    """Run independent Organic Content Mode cycle for enabled workspaces (called by 30-min cron).

    DRY_RUN planning, rendering, Cloudinary uploads, and preview notifications run independently
    even if Affiliate Mode's global_pause=True. Live Instagram publishing remains strictly blocked
    unless ALL owner and server live gates are open AND global_pause is False.
    """
    qs = OrganicContentConfig.objects.filter(enabled=True).select_related("workspace")
    if workspace_id:
        qs = qs.filter(workspace_id=workspace_id)

    now = timezone.now()
    now_ist = now.astimezone(IST)
    today_ist = now_ist.date()
    tomorrow_ist = today_ist + timedelta(days=1)
    results: list[dict[str, Any]] = []

    for cfg in qs:
        ws = cfg.workspace
        ws_res: dict[str, Any] = {
            "workspace_id": str(ws.id),
            "planned": {},
            "planned_tomorrow": {},
            "recovered_render_jobs": {},
            "render_notifications_sent": 0,
            "published": [],
            "dry_run": [],
            "expired_skipped": [],
        }
        try:
            # 1. Plan today's IST slots (and tomorrow's slots after 18:00 IST so media renders ahead of time).
            plan_res = ensure_daily_organic_plan(ws, target_date_ist=today_ist, enqueue_render=True)
            ws_res["planned"] = plan_res
            if now_ist.hour >= ADVANCE_PREP_HOUR_IST:
                ws_res["planned_tomorrow"] = ensure_daily_organic_plan(
                    ws, target_date_ist=tomorrow_ist, enqueue_render=True
                )

            # 2. Recover any pending/orphaned organic render jobs safely.
            ws_res["recovered_render_jobs"] = recover_missing_organic_render_jobs(ws)

            # 3. Emit deduplicated Telegram notifications for completed/failed renders.
            ws_res["render_notifications_sent"] = _emit_pending_organic_render_notifications(ws)

            # 4. Process due ready posts with delayed-window safety protection.
            due_posts = list(
                OrganicContentPost.objects.filter(
                    workspace=ws,
                    status=OrganicContentPost.Status.READY,
                    scheduled_for__lte=now,
                ).order_by("scheduled_for")[:3]
            )
            expiry_cutoff = now - timedelta(minutes=MAX_PUBLISH_DELAY_MINUTES)
            for post in due_posts:
                is_expired = bool(post.scheduled_for and post.scheduled_for < expiry_cutoff)
                if is_expired and not post.is_dry_run and cfg.live_publishing_enabled:
                    post.status = OrganicContentPost.Status.SKIPPED
                    post.last_error = f"Skipped expired slot (> {MAX_PUBLISH_DELAY_MINUTES}m past scheduled time)."
                    post.save(update_fields=["status", "last_error", "updated_at"])
                    ws_res["expired_skipped"].append({"id": str(post.id), "reason": post.last_error})
                    _notify_organic_event(
                        ws,
                        f"Organic {post.content_format.title()} Slot Expired",
                        f"{post.topic_title}\n{post.last_error}",
                        severity="warning",
                    )
                    continue

                if ws.global_pause:
                    # Never live-publish while workspace global_pause=True; validate DRY_RUN only.
                    pub_res = publish_organic_post_to_instagram(post, dry_run_override=True)
                else:
                    pub_res = publish_organic_post_to_instagram(post)

                if pub_res.get("dry_run"):
                    ws_res["dry_run"].append(
                        {"id": str(post.id), "ok": pub_res.get("ok"), "reason": pub_res.get("live_gate_reason")}
                    )
                    if not _was_organic_notification_sent(post, "dry_run_ready"):
                        _notify_organic_event(
                            ws,
                            f"Organic {post.content_format.title()} Ready (DRY_RUN)",
                            (
                                f"{post.topic_title}\n"
                                f"Preview verified (not published to Instagram).\n"
                                f"{(post.media_urls or [''])[0]}"
                            ),
                        )
                        _mark_organic_notification_sent(post, "dry_run_ready")
                else:
                    ws_res["published"].append(
                        {"id": str(post.id), "ok": pub_res.get("ok"), "platform_post_id": pub_res.get("platform_post_id")}
                    )
                    if pub_res.get("ok") and not post.telegram_notified:
                        _notify_organic_event(
                            ws,
                            f"Organic {post.content_format.title()} Published",
                            f"{post.topic_title}\nIG ID: {post.platform_post_id}\n{post.published_url}",
                            severity="success",
                        )
                        post.telegram_notified = True
                        post.save(update_fields=["telegram_notified", "updated_at"])
                    elif not pub_res.get("ok") and not pub_res.get("deferred"):
                        _notify_organic_event(
                            ws,
                            f"Organic {post.content_format.title()} Publish Failed",
                            f"{post.topic_title}\nError: {pub_res.get('error', '')}",
                            severity="warning",
                        )

            # 5. Refresh real insights for live posts published in last 7 days.
            insight_candidates = list(
                OrganicContentPost.objects.filter(
                    workspace=ws,
                    status=OrganicContentPost.Status.PUBLISHED,
                    is_dry_run=False,
                    published_at__gte=now - timedelta(days=7),
                ).exclude(platform_post_id="")[:5]
            )
            for ip in insight_candidates:
                if not ip.metrics_updated_at or (now - ip.metrics_updated_at) >= timedelta(hours=6):
                    try:
                        fetch_organic_post_insights(ip)
                    except Exception:
                        pass

            cfg.last_error = ""
            cfg.last_run_at = now
            cfg.save(update_fields=["last_error", "last_run_at", "updated_at"])
        except Exception as exc:
            from apps.core.security import sanitize_error_message

            cfg.last_error = sanitize_error_message(str(exc), max_length=400)
            cfg.save(update_fields=["last_error", "updated_at"])
            ws_res["error"] = cfg.last_error
            logger.exception(
                "organic.autopilot_tick.workspace_failed workspace_id=%s error_class=%s",
                ws.id,
                type(exc).__name__,
            )
        results.append(ws_res)

    return {"ok": True, "processed": len(results), "results": results}


def retry_organic_post(workspace: Workspace, id_or_prefix: str) -> dict[str, Any]:
    token = (id_or_prefix or "").strip().lower()
    if not token:
        return {"ok": False, "error": "Provide a post ID or prefix."}
    matches = [
        p
        for p in OrganicContentPost.objects.filter(workspace=workspace).order_by("-created_at")[:100]
        if str(p.id).lower().startswith(token)
    ]
    if not matches:
        return {"ok": False, "error": f"No organic post found matching '{id_or_prefix}'."}
    post = matches[0]
    if post.status == OrganicContentPost.Status.PUBLISHED and post.platform_post_id:
        return {"ok": False, "error": "Post is already published to Instagram."}
    if not post.media_urls:
        gate = evaluate_organic_quality_gate(post, require_media=False)
        post.quality_passed = gate["passed"]
        post.quality_errors = gate["errors"]
        post.quality_score = gate["score"]
        post.status = OrganicContentPost.Status.PREVIEW if gate["passed"] else OrganicContentPost.Status.DRAFT
        post.last_error = ""
        post.save(update_fields=["quality_passed", "quality_errors", "quality_score", "status", "last_error", "updated_at"])
        job = _queue_organic_render_job(post) if gate["passed"] else None
        return {"ok": True, "action": "requeued_render", "post_id": str(post.id), "render_job_id": str(job.id) if job else None}

    post.status = OrganicContentPost.Status.READY
    post.last_error = ""
    post.save(update_fields=["status", "last_error", "updated_at"])
    pub_res = publish_organic_post_to_instagram(post)
    return {"ok": bool(pub_res.get("ok")), "action": "retry_publish", "post_id": str(post.id), **pub_res}


def serialize_organic_config(cfg: OrganicContentConfig) -> dict[str, Any]:
    gates = _get_server_live_gates()
    return {
        "id": str(cfg.id),
        "workspace_id": str(cfg.workspace_id),
        "enabled": cfg.enabled,
        "live_publishing_enabled": cfg.live_publishing_enabled,
        "live_authorized_by": cfg.live_authorized_by,
        "live_authorized_at": cfg.live_authorized_at.isoformat() if cfg.live_authorized_at else None,
        "confirmation_phrase_required": OrganicContentConfig.LIVE_CONFIRMATION_PHRASE,
        "effective_mode": "LIVE" if (cfg.live_publishing_enabled and gates["server_live_ready"] and not cfg.workspace.global_pause) else "DRY_RUN",
        "timezone": cfg.timezone,
        "brand_name": cfg.brand_name,
        "instagram_handle": cfg.instagram_handle,
        "schedule_slots": cfg.schedule_slots or _default_organic_schedule_slots(),
        "languages": cfg.languages or ["en", "ta"],
        "max_posts_per_day": cfg.max_posts_per_day,
        "max_reels_per_day": cfg.max_reels_per_day,
        "last_planned_date_ist": cfg.last_planned_date_ist.isoformat() if cfg.last_planned_date_ist else None,
        "last_run_at": cfg.last_run_at.isoformat() if cfg.last_run_at else None,
        "last_error": cfg.last_error,
        "server_gates": gates,
    }


def serialize_organic_post(post: OrganicContentPost) -> dict[str, Any]:
    return {
        "id": str(post.id),
        "short_id": str(post.id)[:8],
        "topic_key": post.topic_key,
        "topic_title": post.topic_title,
        "category": post.category,
        "language": post.language,
        "content_format": post.content_format,
        "hook": post.hook,
        "script_slides": post.script_slides or [],
        "caption": post.caption,
        "hashtags": post.hashtags or [],
        "cta_text": post.cta_text,
        "media_urls": post.media_urls or [],
        "media_format": post.media_format,
        "media_width": post.media_width,
        "media_height": post.media_height,
        "duration_seconds": post.duration_seconds,
        "quality_passed": post.quality_passed,
        "quality_errors": post.quality_errors or [],
        "quality_score": post.quality_score,
        "scheduled_for": post.scheduled_for.isoformat() if post.scheduled_for else None,
        "slot_time_ist": post.slot_time_ist,
        "status": post.status,
        "is_dry_run": post.is_dry_run,
        "retry_count": post.retry_count,
        "meta_creation_id": post.meta_creation_id,
        "meta_container_status": post.meta_container_status,
        "platform_post_id": post.platform_post_id,
        "published_url": post.published_url,
        "published_at": post.published_at.isoformat() if post.published_at else None,
        "last_error": post.last_error,
        "diagnostics": post.diagnostics or {},
        "impressions": post.impressions,
        "reach": post.reach,
        "likes": post.likes,
        "comments": post.comments,
        "saves": post.saves,
        "shares": post.shares,
        "metrics_updated_at": post.metrics_updated_at.isoformat() if post.metrics_updated_at else None,
        "created_at": post.created_at.isoformat(),
    }


def get_organic_status_summary(workspace: Workspace) -> dict[str, Any]:
    cfg = get_or_create_organic_config(workspace)
    now_ist = _get_ist_now()
    day_start = datetime.combine(now_ist.date(), time(0, 0), tzinfo=IST)
    day_end = day_start + timedelta(days=1)

    all_posts = OrganicContentPost.objects.filter(workspace=workspace)
    today_posts = all_posts.filter(scheduled_for__gte=day_start, scheduled_for__lt=day_end)
    return {
        "config": serialize_organic_config(cfg),
        "counts": {
            "total": all_posts.count(),
            "today": today_posts.count(),
            "preview": all_posts.filter(status=OrganicContentPost.Status.PREVIEW).count(),
            "ready": all_posts.filter(status=OrganicContentPost.Status.READY).count(),
            "published": all_posts.filter(status=OrganicContentPost.Status.PUBLISHED, is_dry_run=False).count(),
            "failed": all_posts.filter(status=OrganicContentPost.Status.FAILED).count(),
            "reconciling": all_posts.filter(status=OrganicContentPost.Status.RECONCILING).count(),
        },
        "today_posts": [serialize_organic_post(p) for p in today_posts.order_by("scheduled_for")[:10]],
    }


def get_organic_queue(workspace: Workspace, *, limit: int = 30) -> list[dict[str, Any]]:
    posts = (
        OrganicContentPost.objects.filter(workspace=workspace)
        .exclude(status__in=[OrganicContentPost.Status.PUBLISHED, OrganicContentPost.Status.SKIPPED])
        .order_by("scheduled_for", "-created_at")[:limit]
    )
    return [serialize_organic_post(p) for p in posts]


def get_organic_analytics(workspace: Workspace) -> dict[str, Any]:
    live_posts = list(
        OrganicContentPost.objects.filter(
            workspace=workspace,
            status=OrganicContentPost.Status.PUBLISHED,
            is_dry_run=False,
        ).order_by("-published_at")[:50]
    )

    def _sum_nullable(field: str) -> int | None:
        vals = [getattr(p, field) for p in live_posts if isinstance(getattr(p, field), int)]
        return sum(vals) if vals else None

    return {
        "live_published_count": len(live_posts),
        "impressions": _sum_nullable("impressions"),
        "reach": _sum_nullable("reach"),
        "likes": _sum_nullable("likes"),
        "comments": _sum_nullable("comments"),
        "saves": _sum_nullable("saves"),
        "shares": _sum_nullable("shares"),
        "recent_posts": [
            {
                "id": str(p.id),
                "short_id": str(p.id)[:8],
                "topic_title": p.topic_title,
                "content_format": p.content_format,
                "platform_post_id": p.platform_post_id,
                "published_url": p.published_url,
                "published_at": p.published_at.isoformat() if p.published_at else None,
                "impressions": p.impressions,
                "reach": p.reach,
                "likes": p.likes,
                "comments": p.comments,
                "saves": p.saves,
                "shares": p.shares,
            }
            for p in live_posts[:10]
        ],
    }
