"""Scheduled publishing preparation, dry-run simulation, and safeguarded Meta publishing executors.

Safeguards:
- Never calls Meta media creation or publish endpoints during DRY_RUN execution.
- Never creates fake Instagram post IDs, URLs, or synthetic PublishedPost records in DRY_RUN.
- Double-gates live publishing behind DRY_RUN, ALLOW_LIVE_PUBLISHING, ENABLE_SCHEDULED_LIVE_PUBLISHING,
  AUTOMATION_ENABLED, workspace.automation_enabled, workspace.global_pause, and post.is_dry_run.
- Enforces atomic claims, leases, heartbeats, idempotency, workspace isolation, and reconciliation.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import timezone
import requests

from apps.accounts.models import AuditLog
from apps.analytics.models import Notification
from apps.analytics.services import send_workspace_telegram_message
from apps.content.models import ContentDraft, MediaAsset
from apps.core.security import sanitize_error_message
from apps.publishing.models import SocialAccountConnection
from .models import AutomationJob, PublishedPost, ScheduledPost
from .queue import (
    PUBLISHING_JOB_TYPES,
    claim_job_by_id,
    claim_next_job,
    complete_job,
    enqueue_job,
    heartbeat_job,
    is_live_publishing_allowed,
    record_job_failure,
)

IST = ZoneInfo("Asia/Kolkata")
DRY_RUN_SIMULATED_PREFIX = "DRY_RUN_SIMULATED:"


def is_effective_dry_run(scheduled_post: ScheduledPost | None = None, force_dry_run: bool = False) -> bool:
    """Return True whenever ANY dry-run or live-publishing safety gate is active."""
    if force_dry_run:
        return True
    if getattr(settings, "DRY_RUN", True):
        return True
    if not getattr(settings, "ALLOW_LIVE_PUBLISHING", False):
        return True
    if not getattr(settings, "ENABLE_SCHEDULED_LIVE_PUBLISHING", False):
        return True
    if not getattr(settings, "AUTOMATION_ENABLED", False):
        return True
    if scheduled_post is not None:
        if scheduled_post.is_dry_run:
            return True
        ws = scheduled_post.workspace
        if ws.preview_mode or not ws.automation_enabled or ws.global_pause:
            return True
    return False


def _compose_caption_with_disclosure(draft: ContentDraft) -> str:
    base = (draft.short_caption or draft.reel_narration or "").strip()
    disclosure = (draft.affiliate_disclosure or "").strip()
    hashtags = " ".join(
        h if str(h).startswith("#") else f"#{h}"
        for h in (draft.hashtags or [])
        if str(h).strip()
    )
    parts = [p for p in [base, hashtags] if p]
    text = "\n\n".join(parts)
    if disclosure and disclosure.lower() not in text.lower():
        text = f"{text}\n\n{disclosure}" if text else disclosure
    return text.strip()


def _check_post_daily_quota(post: ScheduledPost) -> tuple[bool, int, int]:
    """Check IST daily publishing quota excluding SKIPPED posts and this post itself."""
    ref = post.scheduled_for.astimezone(IST)
    start_ist = ref.replace(hour=0, minute=0, second=0, microsecond=0)
    end_ist = start_ist + timedelta(days=1)

    count = (
        ScheduledPost.objects.filter(
            workspace=post.workspace,
            content_kind=post.content_kind,
            scheduled_for__gte=start_ist,
            scheduled_for__lt=end_ist,
        )
        .exclude(status=ScheduledPost.Status.SKIPPED)
        .exclude(id=post.id)
        .count()
    )
    limit = (
        post.workspace.max_reels_per_day
        if post.content_kind == "reel"
        else post.workspace.max_images_per_day
    )
    return count < limit, count + 1, limit


def _check_social_connection_readiness(workspace, channel: str) -> dict[str, Any]:
    """Verify workspace-scoped Instagram/Facebook connection readiness without calling Meta APIs."""
    provider = (
        SocialAccountConnection.Provider.FACEBOOK_PAGE
        if channel == "facebook_page"
        else SocialAccountConnection.Provider.INSTAGRAM
    )
    accounts = list(
        SocialAccountConnection.objects.filter(workspace=workspace, provider=provider)
        .exclude(status=SocialAccountConnection.Status.DISCONNECTED)
        .order_by("-is_selected", "-last_verified_at")
    )
    selected = next((a for a in accounts if a.is_selected), None)
    if not selected:
        if accounts:
            return {
                "ready": False,
                "provider": provider,
                "status": "selection_required",
                "can_publish": False,
                "account_id": "",
                "account_label": "",
                "reason": f"Multiple authorized {provider} accounts found; select one in Integrations.",
            }
        return {
            "ready": False,
            "provider": provider,
            "status": "not_connected",
            "can_publish": False,
            "account_id": "",
            "account_label": "",
            "reason": f"No connected {provider} account found for this workspace.",
        }

    label = f"@{selected.username}" if selected.username else (selected.account_name or selected.external_account_id)
    if not selected.encrypted_access_token:
        return {
            "ready": False,
            "provider": provider,
            "status": "missing_token",
            "can_publish": False,
            "account_id": selected.external_account_id,
            "account_label": label,
            "reason": f"Selected {provider} account ({label}) is missing an access token.",
        }
    if selected.is_token_expired:
        return {
            "ready": False,
            "provider": provider,
            "status": "token_expired",
            "can_publish": False,
            "account_id": selected.external_account_id,
            "account_label": label,
            "reason": f"Access token for {provider} account ({label}) has expired.",
        }
    if selected.status != SocialAccountConnection.Status.CONNECTED:
        return {
            "ready": False,
            "provider": provider,
            "status": selected.status,
            "can_publish": False,
            "account_id": selected.external_account_id,
            "account_label": label,
            "reason": f"Selected {provider} account ({label}) is in '{selected.status}' status.",
        }
    if not selected.can_publish:
        missing = ", ".join(selected.missing_permissions or [])
        suffix = f" Missing: {missing}." if missing else ""
        return {
            "ready": False,
            "provider": provider,
            "status": "permission_missing",
            "can_publish": False,
            "account_id": selected.external_account_id,
            "account_label": label,
            "reason": f"Selected {provider} account ({label}) lacks publishing permission.{suffix}",
        }
    return {
        "ready": True,
        "provider": provider,
        "status": "connected",
        "can_publish": True,
        "account_id": selected.external_account_id,
        "account_label": label,
        "reason": f"{provider} account ({label}) is connected and ready.",
    }


def _resolve_candidate_media_asset(post: ScheduledPost) -> MediaAsset | None:
    """Resolve an existing completed, compatible rendered asset for preparation jobs."""
    if post.media_asset_id:
        return post.media_asset
    required_type = MediaAsset.AssetType.VIDEO if post.content_kind == "reel" else MediaAsset.AssetType.IMAGE

    if post.draft and isinstance(post.draft.advantages_limitations, dict):
        linked_id = post.draft.advantages_limitations.get("media_asset_id")
        if linked_id:
            asset = MediaAsset.objects.filter(
                id=linked_id,
                workspace=post.workspace,
                asset_type=required_type,
            ).first()
            if asset and (asset.codec_info or {}).get("kind") != "product_media":
                return asset

    return (
        MediaAsset.objects.filter(
            workspace=post.workspace,
            product=post.product,
            asset_type=required_type,
        )
        .exclude(storage_url="")
        .exclude(codec_info__kind="product_media")
        .order_by("-created_at")
        .first()
    )


def _validate_media_asset(asset: MediaAsset | None, post: ScheduledPost) -> list[str]:
    errors: list[str] = []
    if not asset:
        label = "video (MP4)" if post.content_kind == "reel" else "image (PNG)"
        return [f"No completed {label} media asset is attached to this scheduled post."]
    if asset.workspace_id != post.workspace_id:
        errors.append("Media asset does not belong to this workspace.")
    if asset.product_id and asset.product_id != post.product_id:
        errors.append("Media asset does not match the scheduled product.")
    if (asset.codec_info or {}).get("kind") == "product_media":
        errors.append("Raw product source media cannot be published; render a promotional image or Reel first.")
    expected_type = MediaAsset.AssetType.VIDEO if post.content_kind == "reel" else MediaAsset.AssetType.IMAGE
    if asset.asset_type != expected_type:
        errors.append(f"Expected a {expected_type} media asset for content_kind='{post.content_kind}'.")
    url = (asset.storage_url or "").strip()
    if not url or not (url.startswith("https://") or url.startswith("http://")):
        errors.append("Media asset is missing a valid HTTPS storage URL.")
    codec = asset.codec_info or {}
    if post.workspace.block_render_without_media_rights and codec.get("rights_verified") is False:
        errors.append("Media asset rights are unverified and workspace policy blocks publishing.")
    return errors


def validate_scheduled_post_for_execution(
    post: ScheduledPost,
    *,
    require_media: bool = True,
) -> dict[str, Any]:
    """Run all pre-execution safety checks against a ScheduledPost without external network calls."""
    errors: list[str] = []
    checks: dict[str, Any] = {}

    # 1. Workspace & product match
    ws_product_ok = post.product_id is not None and post.product.workspace_id == post.workspace_id
    checks["workspace_and_product"] = ws_product_ok
    if not ws_product_ok:
        errors.append("Scheduled post product does not belong to the post workspace.")

    # 2. Approved ContentDraft + workspace/product match + caption/disclosure + Tamil check
    draft = post.draft
    draft_ok = False
    caption_ok = False
    disclosure_ok = False
    tamil_ok = True
    if not draft:
        errors.append("An approved ContentDraft must be attached before publishing.")
    else:
        if draft.workspace_id != post.workspace_id:
            errors.append("ContentDraft does not belong to this workspace.")
        elif draft.product_id != post.product_id:
            errors.append("ContentDraft does not match the scheduled product.")
        elif draft.approval_status != ContentDraft.ApprovalStatus.APPROVED:
            errors.append(f"ContentDraft is '{draft.approval_status}'; owner/admin approval is required.")
        else:
            draft_ok = True

        body = (draft.short_caption or draft.reel_narration or "").strip()
        caption_ok = bool(body)
        if not caption_ok:
            errors.append("ContentDraft caption/narration is empty.")

        disclosure_ok = bool((draft.affiliate_disclosure or "").strip())
        if not disclosure_ok:
            errors.append("Affiliate disclosure is missing from the ContentDraft.")

        if draft.language == "ta" and not draft.script_validation_passed:
            tamil_ok = False
            errors.append("Tamil script validation failed for this ContentDraft.")

    checks["approved_draft"] = draft_ok
    checks["affiliate_caption"] = caption_ok
    checks["affiliate_disclosure"] = disclosure_ok
    checks["tamil_script_valid"] = tamil_ok

    # 3. Completed authorized media asset
    if require_media:
        media_errors = _validate_media_asset(post.media_asset, post)
        checks["media_asset"] = len(media_errors) == 0
        errors.extend(media_errors)
    else:
        checks["media_asset"] = bool(post.media_asset_id)

    # 4. Scheduled timestamp & IST daily quota
    schedule_ok = post.scheduled_for is not None
    checks["scheduled_timestamp"] = schedule_ok
    if not schedule_ok:
        errors.append("scheduled_for timestamp is missing.")
        checks["daily_quota"] = False
    else:
        quota_ok, slot_num, limit = _check_post_daily_quota(post)
        checks["daily_quota"] = quota_ok
        checks["daily_quota_detail"] = f"{slot_num}/{limit} {post.content_kind}(s) on {post.scheduled_for.astimezone(IST).date().isoformat()} IST"
        if not quota_ok:
            errors.append(
                f"Daily {post.content_kind} limit exceeded ({slot_num}/{limit}) for "
                f"{post.scheduled_for.astimezone(IST).date().isoformat()} IST."
            )

    # 5. Instagram / Facebook connection readiness (strictly local DB check, no Meta API calls)
    connection_info = _check_social_connection_readiness(post.workspace, post.channel)
    checks["social_connection"] = connection_info
    if not connection_info["ready"]:
        errors.append(connection_info["reason"])

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "checks": checks,
        "caption_snapshot": _compose_caption_with_disclosure(draft) if draft else "",
        "connection": connection_info,
    }


def _notify_publishing_event(
    workspace,
    *,
    event_type: str,
    severity: str,
    title: str,
    message: str,
    send_telegram: bool = True,
) -> bool:
    """Persist workspace notification and optionally deliver a Telegram status update safely."""
    delivered = False
    if send_telegram:
        try:
            delivered = bool(send_workspace_telegram_message(workspace, f"{title}\n{message}"))
        except Exception:
            delivered = False
    Notification.objects.create(
        workspace=workspace,
        event_type=event_type,
        severity=severity,
        title=title[:180],
        message=message,
        delivered_telegram=delivered,
    )
    return delivered


def _publish_to_meta(
    post: ScheduledPost,
    connection: SocialAccountConnection,
    caption: str,
) -> dict[str, Any]:
    """Live Meta Graph publishing boundary — strictly blocked unless ALL live gates are open.

    Raises PermissionError if any dry-run or live-publishing safeguard is still active.
    Never called during DRY_RUN execution.
    """
    live_ok, reason = is_live_publishing_allowed(post.workspace)
    if not live_ok or post.is_dry_run:
        raise PermissionError(f"Live Meta publishing blocked: {reason}")

    token = connection.get_access_token()
    if not token:
        raise ValueError("Missing decrypted access token for live Meta publishing.")

    version = getattr(settings, "META_GRAPH_API_VERSION", "v22.0")
    base = f"https://graph.facebook.com/{version}/{connection.external_account_id}"
    media_url = post.media_asset.storage_url

    create_payload: dict[str, Any] = {
        "caption": caption,
        "access_token": token,
    }
    if post.content_kind == "reel":
        create_payload["media_type"] = "REELS"
        create_payload["video_url"] = media_url
    else:
        create_payload["image_url"] = media_url

    create_resp = requests.post(f"{base}/media", data=create_payload, timeout=45)
    if create_resp.status_code >= 400:
        raise RuntimeError(f"Meta container creation failed with HTTP {create_resp.status_code}.")
    creation_id = str(create_resp.json().get("id", "")).strip()
    if not creation_id:
        raise RuntimeError("Meta container creation returned no creation_id.")

    # After this request begins, any timeout/5xx is uncertain and MUST trigger manual reconciliation.
    pub_resp = requests.post(
        f"{base}/media_publish",
        data={"creation_id": creation_id, "access_token": token},
        timeout=45,
    )
    if pub_resp.status_code >= 400:
        raise ConnectionError(f"Meta media_publish returned HTTP {pub_resp.status_code}.")
    platform_post_id = str(pub_resp.json().get("id", "")).strip()
    if not platform_post_id:
        raise ConnectionError("Meta media_publish returned empty post id; reconciliation required.")

    permalink = ""
    try:
        meta_resp = requests.get(
            f"https://graph.facebook.com/{version}/{platform_post_id}",
            params={"fields": "permalink", "access_token": token},
            timeout=20,
        )
        if meta_resp.status_code == 200:
            permalink = str(meta_resp.json().get("permalink", "")).strip()
    except Exception:
        permalink = ""

    return {
        "platform_post_id": platform_post_id,
        "published_url": permalink,
        "creation_id": creation_id,
    }


def _load_scheduled_post_for_job(job: AutomationJob) -> ScheduledPost | None:
    payload = job.payload or {}
    sp_id = payload.get("scheduled_post_id")
    if not sp_id:
        return None
    return (
        ScheduledPost.objects.select_related("workspace", "product", "draft", "media_asset")
        .filter(id=sp_id, workspace=job.workspace)
        .first()
    )


def execute_prepare_publishing_job(job: AutomationJob, worker_id: str) -> dict[str, Any]:
    """Execute a claimed PREPARE_PUBLISHING job safely with atomic lease & heartbeat updates."""
    heartbeat_job(str(job.id), worker_id=worker_id, progress_pct=20, stage="validating_schedule")
    post = _load_scheduled_post_for_job(job)
    if not post:
        record_job_failure(
            job,
            "ScheduledPostNotFound",
            "Linked ScheduledPost not found in this workspace.",
            non_retryable=True,
        )
        return {"job_id": str(job.id), "job_type": job.job_type, "ok": False, "status": "failed"}

    if post.status in (ScheduledPost.Status.PUBLISHED, ScheduledPost.Status.SKIPPED):
        complete_job(
            str(job.id),
            worker_id=worker_id,
            result_payload={"skipped": True, "reason": f"ScheduledPost already in '{post.status}' status."},
        )
        return {"job_id": str(job.id), "job_type": job.job_type, "ok": True, "status": "completed", "skipped": True}

    effective_dry_run = is_effective_dry_run(
        post, force_dry_run=bool((job.payload or {}).get("manual_dry_run"))
    )

    post.status = ScheduledPost.Status.PREPARING
    post.save(update_fields=["status", "updated_at"])

    # Attempt to attach a completed rendered asset if none was linked at scheduling time.
    candidate_asset = _resolve_candidate_media_asset(post)
    if candidate_asset and post.media_asset_id != candidate_asset.id:
        post.media_asset = candidate_asset
        post.save(update_fields=["media_asset", "updated_at"])

    validation = validate_scheduled_post_for_execution(post, require_media=True)
    if not validation["valid"]:
        summary = "; ".join(validation["errors"])[:380]
        post.status = ScheduledPost.Status.FAILED
        post.skip_reason = sanitize_error_message(summary)[:300]
        post.save(update_fields=["status", "skip_reason", "updated_at"])
        record_job_failure(job, "PreparationValidationFailed", summary, non_retryable=True)
        AuditLog.objects.create(
            workspace=post.workspace,
            action="automation.publish.prepare_failed",
            resource_type="ScheduledPost",
            resource_id=str(post.id),
            summary=f"Preparation failed for {post.content_kind} ({post.channel}): {summary[:160]}",
            metadata={"job_id": str(job.id), "errors": validation["errors"]},
        )
        _notify_publishing_event(
            post.workspace,
            event_type="publishing.prepare_failed",
            severity=Notification.Severity.WARNING,
            title="Scheduled post preparation failed",
            message=f"{post.product.title[:80]} ({post.content_kind} · {post.channel}): {summary[:220]}",
            send_telegram=True,
        )
        return {
            "job_id": str(job.id),
            "job_type": job.job_type,
            "scheduled_post_id": str(post.id),
            "ok": False,
            "status": "failed",
            "dry_run": effective_dry_run,
            "errors": validation["errors"],
        }

    heartbeat_job(str(job.id), worker_id=worker_id, progress_pct=75, stage="enqueuing_publish")
    is_manual_dry_run = bool((job.payload or {}).get("manual_dry_run"))
    publish_payload = {
        "scheduled_post_id": str(post.id),
        "product_id": str(post.product_id),
        "product_title": post.product.title[:120],
        "draft_id": str(post.draft_id) if post.draft_id else None,
        "media_asset_id": str(post.media_asset_id) if post.media_asset_id else None,
        "output_url": post.media_asset.storage_url if post.media_asset else None,
        "channel": post.channel,
        "content_kind": post.content_kind,
        "is_dry_run": effective_dry_run,
        "manual_dry_run": is_manual_dry_run,
        "scheduled_for_ist": post.scheduled_for.astimezone(IST).isoformat(),
        "stage": "ready",
        "progress_pct": 100,
    }
    publish_job, created_pub = enqueue_job(
        post.workspace,
        AutomationJob.JobType.PUBLISH_POST,
        idempotency_key=f"publish_post:{post.id}",
        scheduled_for=timezone.now() if is_manual_dry_run else post.scheduled_for,
        payload=publish_payload,
    )

    with transaction.atomic():
        post.status = ScheduledPost.Status.READY
        post.is_dry_run = effective_dry_run
        post.skip_reason = ""
        post.save(update_fields=["status", "is_dry_run", "skip_reason", "updated_at"])
        complete_job(
            str(job.id),
            worker_id=worker_id,
            result_payload={
                "prepared": True,
                "dry_run": effective_dry_run,
                "publish_job_id": str(publish_job.id),
                "publish_job_created": created_pub,
                "media_asset_id": str(post.media_asset_id) if post.media_asset_id else None,
                "checks": validation["checks"],
            },
        )
        AuditLog.objects.create(
            workspace=post.workspace,
            action="automation.publish.prepared",
            resource_type="ScheduledPost",
            resource_id=str(post.id),
            summary=(
                f"Prepared {post.content_kind} for {post.channel} "
                f"(dry_run={effective_dry_run}, publish_job={publish_job.id})."
            ),
            metadata={"job_id": str(job.id), "publish_job_id": str(publish_job.id)},
        )

    return {
        "job_id": str(job.id),
        "job_type": job.job_type,
        "scheduled_post_id": str(post.id),
        "publish_job_id": str(publish_job.id),
        "ok": True,
        "status": "completed",
        "dry_run": effective_dry_run,
    }


def execute_publish_post_job(
    job: AutomationJob,
    worker_id: str,
    *,
    force_dry_run: bool = False,
) -> dict[str, Any]:
    """Execute a claimed PUBLISH_POST job with strict DRY_RUN safety and live reconciliation."""
    heartbeat_job(str(job.id), worker_id=worker_id, progress_pct=20, stage="validating_publish")
    post = _load_scheduled_post_for_job(job)
    if not post:
        record_job_failure(
            job,
            "ScheduledPostNotFound",
            "Linked ScheduledPost not found in this workspace.",
            non_retryable=True,
        )
        return {"job_id": str(job.id), "job_type": job.job_type, "ok": False, "status": "failed"}

    # Duplicate prevention for already-published live posts
    existing_live = PublishedPost.objects.filter(scheduled_post=post, is_dry_run=False).first()
    if post.status == ScheduledPost.Status.PUBLISHED and existing_live:
        complete_job(
            str(job.id),
            worker_id=worker_id,
            result_payload={
                "duplicate_prevented": True,
                "published_post_id": str(existing_live.id),
                "platform_post_id": existing_live.platform_post_id,
                "simulated": False,
                "published_to_meta": True,
            },
        )
        return {
            "job_id": str(job.id),
            "job_type": job.job_type,
            "scheduled_post_id": str(post.id),
            "ok": True,
            "status": "completed",
            "duplicate_prevented": True,
            "dry_run": False,
        }

    is_manual_dry_run = bool((job.payload or {}).get("manual_dry_run"))
    effective_dry_run = is_effective_dry_run(post, force_dry_run=force_dry_run or is_manual_dry_run)

    # Duplicate prevention for already-simulated dry-run posts (unless explicitly re-triggered)
    if effective_dry_run and not force_dry_run and post.skip_reason.startswith(DRY_RUN_SIMULATED_PREFIX):
        complete_job(
            str(job.id),
            worker_id=worker_id,
            result_payload={
                "duplicate_prevented": True,
                "dry_run": True,
                "simulated": True,
                "published_to_meta": False,
                "platform_post_id": None,
                "published_url": None,
            },
        )
        return {
            "job_id": str(job.id),
            "job_type": job.job_type,
            "scheduled_post_id": str(post.id),
            "ok": True,
            "status": "completed",
            "duplicate_prevented": True,
            "dry_run": True,
        }

    validation = validate_scheduled_post_for_execution(post, require_media=True)
    if not validation["valid"]:
        summary = "; ".join(validation["errors"])[:380]
        post.status = ScheduledPost.Status.FAILED
        post.skip_reason = sanitize_error_message(summary)[:300]
        post.save(update_fields=["status", "skip_reason", "updated_at"])
        record_job_failure(job, "ValidationFailed", summary, non_retryable=True)
        AuditLog.objects.create(
            workspace=post.workspace,
            action="automation.publish.validation_failed",
            resource_type="ScheduledPost",
            resource_id=str(post.id),
            summary=f"Blocked publish for {post.content_kind} ({post.channel}): {summary[:160]}",
            metadata={"job_id": str(job.id), "dry_run": effective_dry_run, "errors": validation["errors"]},
        )
        _notify_publishing_event(
            post.workspace,
            event_type="publishing.validation_failed",
            severity=Notification.Severity.WARNING,
            title="Scheduled publish blocked (validation failed)",
            message=f"{post.product.title[:80]} ({post.content_kind} · {post.channel}): {summary[:220]}",
            send_telegram=True,
        )
        return {
            "job_id": str(job.id),
            "job_type": job.job_type,
            "scheduled_post_id": str(post.id),
            "ok": False,
            "status": "failed",
            "dry_run": effective_dry_run,
            "errors": validation["errors"],
            "checks": validation["checks"],
        }

    post.status = ScheduledPost.Status.PUBLISHING
    post.save(update_fields=["status", "updated_at"])

    if effective_dry_run:
        heartbeat_job(str(job.id), worker_id=worker_id, progress_pct=65, stage="dry_run_simulating")
        now_ist_label = timezone.now().astimezone(IST).strftime("%Y-%m-%d %H:%M IST")
        sim_note = (
            f"{DRY_RUN_SIMULATED_PREFIX} All checks passed at {now_ist_label}. "
            f"No Meta API calls made; no post created on {post.channel}."
        )
        telegram_delivered = _notify_publishing_event(
            post.workspace,
            event_type="publishing.dry_run",
            severity=Notification.Severity.INFO,
            title=f"DRY_RUN simulation completed ({post.content_kind} · {post.channel})",
            message=(
                f"Product: {post.product.title[:80]}\n"
                f"Account: {validation['connection']['account_label']}\n"
                f"Scheduled: {post.scheduled_for.astimezone(IST).strftime('%Y-%m-%d %H:%M IST')}\n"
                f"Manual dry-run: {'yes' if is_manual_dry_run else 'no'}\n"
                f"Meta API called: NO (simulated safely)"
            ),
            send_telegram=True,
        )
        with transaction.atomic():
            # Keep status=READY & is_dry_run=True so IST daily quota continues to count this slot
            # and NEVER insert a fake PublishedPost or fake Instagram post ID/URL.
            post.status = ScheduledPost.Status.READY
            post.is_dry_run = True
            post.skip_reason = sim_note[:300]
            post.save(update_fields=["status", "is_dry_run", "skip_reason", "updated_at"])
            complete_job(
                str(job.id),
                worker_id=worker_id,
                result_payload={
                    "dry_run": True,
                    "simulated": True,
                    "simulation_completed_at": timezone.now().isoformat(),
                    "published_to_meta": False,
                    "platform_post_id": None,
                    "published_url": None,
                    "channel": post.channel,
                    "content_kind": post.content_kind,
                    "account_label": validation["connection"]["account_label"],
                    "telegram_notified": telegram_delivered,
                    "manual_dry_run": is_manual_dry_run,
                    "checks": validation["checks"],
                },
            )
            AuditLog.objects.create(
                workspace=post.workspace,
                action="automation.publish.dry_run_completed",
                resource_type="ScheduledPost",
                resource_id=str(post.id),
                summary=(
                    f"DRY_RUN simulated {post.content_kind} for {post.channel} "
                    f"(manual={is_manual_dry_run}, meta_called=False)."
                ),
                metadata={
                    "job_id": str(job.id),
                    "telegram_notified": telegram_delivered,
                    "checks": validation["checks"],
                },
            )
        return {
            "job_id": str(job.id),
            "job_type": job.job_type,
            "scheduled_post_id": str(post.id),
            "ok": True,
            "status": "completed",
            "dry_run": True,
            "simulated": True,
            "published_to_meta": False,
            "telegram_notified": telegram_delivered,
            "checks": validation["checks"],
        }

    # --- LIVE PUBLISHING PATH (only reachable when ALL global & post gates are explicitly enabled) ---
    heartbeat_job(str(job.id), worker_id=worker_id, progress_pct=55, stage="publishing_live")
    provider = (
        SocialAccountConnection.Provider.FACEBOOK_PAGE
        if post.channel == "facebook_page"
        else SocialAccountConnection.Provider.INSTAGRAM
    )
    connection = SocialAccountConnection.objects.filter(
        workspace=post.workspace,
        provider=provider,
        is_selected=True,
        status=SocialAccountConnection.Status.CONNECTED,
    ).first()
    if not connection:
        post.status = ScheduledPost.Status.FAILED
        post.skip_reason = "Selected social connection disappeared before live publish."
        post.save(update_fields=["status", "skip_reason", "updated_at"])
        record_job_failure(job, "ConnectionMissing", post.skip_reason, non_retryable=True)
        return {"job_id": str(job.id), "job_type": job.job_type, "ok": False, "status": "failed", "dry_run": False}

    try:
        meta_res = _publish_to_meta(post, connection, validation["caption_snapshot"])
    except PermissionError as exc:
        post.status = ScheduledPost.Status.READY
        post.is_dry_run = True
        post.skip_reason = sanitize_error_message(str(exc))[:300]
        post.save(update_fields=["status", "is_dry_run", "skip_reason", "updated_at"])
        record_job_failure(job, "LivePublishingBlocked", str(exc), non_retryable=True)
        return {"job_id": str(job.id), "job_type": job.job_type, "ok": False, "status": "failed", "dry_run": True}
    except (ConnectionError, requests.Timeout) as exc:
        # Uncertain outcome after sending media_publish: flag for manual reconciliation to prevent duplicate posts.
        post.status = ScheduledPost.Status.RECONCILING
        post.skip_reason = sanitize_error_message(str(exc))[:300]
        post.save(update_fields=["status", "skip_reason", "updated_at"])
        record_job_failure(job, "UncertainLivePublish", str(exc), uncertain_publish=True)
        _notify_publishing_event(
            post.workspace,
            event_type="publishing.reconciliation_required",
            severity=Notification.Severity.ERROR,
            title="Live publish requires manual reconciliation",
            message=f"{post.product.title[:80]} ({post.channel}): {sanitize_error_message(str(exc))}",
            send_telegram=True,
        )
        return {
            "job_id": str(job.id),
            "job_type": job.job_type,
            "scheduled_post_id": str(post.id),
            "ok": False,
            "status": "awaiting_review",
            "requires_reconciliation": True,
            "dry_run": False,
        }
    except Exception as exc:
        post.status = ScheduledPost.Status.FAILED
        post.skip_reason = sanitize_error_message(str(exc))[:300]
        post.save(update_fields=["status", "skip_reason", "updated_at"])
        record_job_failure(job, type(exc).__name__, str(exc))
        return {
            "job_id": str(job.id),
            "job_type": job.job_type,
            "scheduled_post_id": str(post.id),
            "ok": False,
            "status": "failed",
            "dry_run": False,
        }

    with transaction.atomic():
        pub = PublishedPost.objects.create(
            workspace=post.workspace,
            scheduled_post=post,
            product=post.product,
            channel=post.channel,
            platform_post_id=meta_res["platform_post_id"],
            published_url=meta_res.get("published_url", ""),
            published_at=timezone.now(),
            caption_snapshot=validation["caption_snapshot"],
            is_dry_run=False,
        )
        post.status = ScheduledPost.Status.PUBLISHED
        post.skip_reason = ""
        post.save(update_fields=["status", "skip_reason", "updated_at"])
        complete_job(
            str(job.id),
            worker_id=worker_id,
            result_payload={
                "dry_run": False,
                "simulated": False,
                "published_to_meta": True,
                "published_post_id": str(pub.id),
                "platform_post_id": pub.platform_post_id,
                "published_url": pub.published_url,
            },
        )
        AuditLog.objects.create(
            workspace=post.workspace,
            action="automation.publish.live_completed",
            resource_type="PublishedPost",
            resource_id=str(pub.id),
            summary=f"Published {post.content_kind} live to {post.channel} (platform_id={pub.platform_post_id}).",
            metadata={"job_id": str(job.id), "scheduled_post_id": str(post.id)},
        )

    _notify_publishing_event(
        post.workspace,
        event_type="publishing.live_completed",
        severity=Notification.Severity.SUCCESS,
        title=f"Published live to {post.channel}",
        message=f"{post.product.title[:80]} ({post.content_kind}) · ID: {pub.platform_post_id}",
        send_telegram=True,
    )
    return {
        "job_id": str(job.id),
        "job_type": job.job_type,
        "scheduled_post_id": str(post.id),
        "published_post_id": str(pub.id),
        "ok": True,
        "status": "completed",
        "dry_run": False,
        "simulated": False,
        "published_to_meta": True,
    }


def execute_due_publishing_jobs(worker_id: str, max_jobs: int = 5) -> list[dict[str, Any]]:
    """Atomically claim and execute due PREPARE_PUBLISHING and PUBLISH_POST jobs."""
    results: list[dict[str, Any]] = []
    for _ in range(max(1, min(int(max_jobs), 20))):
        job = claim_next_job(
            worker_id=worker_id,
            lease_seconds=180,
            job_types=PUBLISHING_JOB_TYPES,
            include_future_manual_dry_run=True,
        )
        if not job:
            break
        if job.job_type == AutomationJob.JobType.PREPARE_PUBLISHING:
            results.append(execute_prepare_publishing_job(job, worker_id=worker_id))
        elif job.job_type == AutomationJob.JobType.PUBLISH_POST:
            results.append(execute_publish_post_job(job, worker_id=worker_id))
    return results


def run_manual_dry_run_for_scheduled_post(
    post: ScheduledPost,
    actor,
    worker_id: str = "manual-dry-run",
) -> dict[str, Any]:
    """Explicit owner/admin dry-run for a single scheduled post WITHOUT unpausing automation."""
    if post.status == ScheduledPost.Status.PUBLISHED:
        return {
            "ok": False,
            "error": "Already published live; cannot run dry-run simulation on a published post.",
            "status_code": 409,
        }
    if post.status == ScheduledPost.Status.RECONCILING:
        return {
            "ok": False,
            "error": "Post is flagged for manual reconciliation and cannot be re-run.",
            "status_code": 409,
        }

    job_type = (
        AutomationJob.JobType.PUBLISH_POST
        if post.media_asset_id
        else AutomationJob.JobType.PREPARE_PUBLISHING
    )
    existing_job = (
        AutomationJob.objects.filter(
            workspace=post.workspace,
            job_type__in=PUBLISHING_JOB_TYPES,
            payload__scheduled_post_id=str(post.id),
        )
        .order_by("-created_at")
        .first()
    )
    if existing_job and existing_job.requires_reconciliation:
        return {
            "ok": False,
            "error": "Linked publishing job requires manual reconciliation before running again.",
            "status_code": 409,
        }
    if existing_job and existing_job.status == AutomationJob.Status.RUNNING:
        return {
            "ok": False,
            "error": "A publishing job for this post is already running.",
            "status_code": 409,
        }

    now = timezone.now()
    if existing_job and existing_job.job_type == job_type and existing_job.status in (
        AutomationJob.Status.QUEUED,
        AutomationJob.Status.FAILED,
        AutomationJob.Status.CANCELLED,
        AutomationJob.Status.COMPLETED,
    ):
        payload = dict(existing_job.payload or {})
        payload["manual_dry_run"] = True
        payload["manual_dry_run_by"] = getattr(actor, "email", str(actor))
        payload["manual_dry_run_at"] = now.isoformat()
        payload["is_dry_run"] = True
        payload["stage"] = "queued"
        payload["progress_pct"] = 0
        existing_job.job_type = job_type
        existing_job.status = AutomationJob.Status.QUEUED
        existing_job.scheduled_for = now
        existing_job.worker_id = ""
        existing_job.lease_expires_at = None
        existing_job.error_class = ""
        existing_job.failure_reason = ""
        existing_job.payload = payload
        if existing_job.attempt_count >= existing_job.max_retries:
            existing_job.max_retries = existing_job.attempt_count + 1
        existing_job.save()
        job = existing_job
    else:
        job, _ = enqueue_job(
            post.workspace,
            job_type,
            idempotency_key=f"manual_dry_run:{post.id}:{now.strftime('%Y%m%d%H%M%S%f')}",
            scheduled_for=now,
            payload={
                "scheduled_post_id": str(post.id),
                "product_id": str(post.product_id),
                "product_title": post.product.title[:120],
                "draft_id": str(post.draft_id) if post.draft_id else None,
                "media_asset_id": str(post.media_asset_id) if post.media_asset_id else None,
                "output_url": post.media_asset.storage_url if post.media_asset else None,
                "channel": post.channel,
                "content_kind": post.content_kind,
                "is_dry_run": True,
                "manual_dry_run": True,
                "manual_dry_run_by": getattr(actor, "email", str(actor)),
                "scheduled_for_ist": post.scheduled_for.astimezone(IST).isoformat(),
            },
        )

    claimed = claim_job_by_id(str(job.id), worker_id=worker_id, lease_seconds=180)
    if not claimed:
        return {
            "ok": False,
            "error": "Unable to claim dry-run job atomically; retry shortly.",
            "status_code": 409,
        }

    AuditLog.objects.create(
        workspace=post.workspace,
        actor=actor,
        action="automation.publish.manual_dry_run_triggered",
        resource_type="ScheduledPost",
        resource_id=str(post.id),
        summary=f"Manual DRY_RUN triggered while global_pause={post.workspace.global_pause}.",
        metadata={"job_id": str(claimed.id), "job_type": claimed.job_type},
    )

    if claimed.job_type == AutomationJob.JobType.PREPARE_PUBLISHING:
        result = execute_prepare_publishing_job(claimed, worker_id=worker_id)
        # If preparation succeeded and created/queued a PUBLISH_POST job, execute its dry-run immediately too.
        if result.get("ok") and result.get("publish_job_id"):
            pub_claimed = claim_job_by_id(
                result["publish_job_id"], worker_id=worker_id, lease_seconds=180
            )
            if pub_claimed:
                pub_result = execute_publish_post_job(pub_claimed, worker_id=worker_id, force_dry_run=True)
                result["publish_result"] = pub_result
                result["ok"] = pub_result.get("ok", False)
                result["status"] = pub_result.get("status", result.get("status"))
                result["dry_run"] = True
                result["simulated"] = pub_result.get("simulated", False)
                result["published_to_meta"] = False
    else:
        result = execute_publish_post_job(claimed, worker_id=worker_id, force_dry_run=True)

    return {
        **result,
        "global_pause_unchanged": post.workspace.global_pause,
        "status_code": 200,
    }
