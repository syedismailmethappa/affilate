"""Scheduled publishing preparation, dry-run simulation, and safeguarded Meta publishing executors.

Safeguards:
- Never calls Meta media creation or publish endpoints during DRY_RUN execution.
- Never creates fake Instagram post IDs, URLs, or synthetic PublishedPost records in DRY_RUN.
- Double-gates live publishing behind DRY_RUN, ALLOW_LIVE_PUBLISHING, ENABLE_SCHEDULED_LIVE_PUBLISHING,
  AUTOMATION_ENABLED, workspace.automation_enabled, workspace.global_pause, and post.is_dry_run.
- Enforces atomic claims, leases, heartbeats, idempotency, workspace isolation, and reconciliation.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone
import re
import time
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
import requests

from apps.accounts.models import AuditLog
from apps.analytics.models import Notification
from apps.analytics.services import send_workspace_telegram_message
from apps.content.models import ContentDraft, MediaAsset
from apps.core.security import sanitize_error_message, validate_safe_external_url
from apps.publishing.models import SocialAccountConnection
from .models import AutomationJob, OrganicContentConfig, OrganicContentPost, PublishedPost, ScheduledPost
from .queue import (
    PUBLISHING_JOB_TYPES,
    claim_job_by_id,
    claim_next_job,
    complete_job,
    defer_publishing_job,
    enqueue_job,
    heartbeat_job,
    is_live_publishing_allowed,
    record_job_failure,
)

IST = ZoneInfo("Asia/Kolkata")
DRY_RUN_SIMULATED_PREFIX = "DRY_RUN_SIMULATED:"

META_GRAPH_HOST = "graph.facebook.com"
ALLOWED_META_TOKEN_TYPES = {"USER", "SYSTEM_USER", "PAGE"}
ALLOWED_CLOUDINARY_HOSTS = {"res.cloudinary.com"}
CONTAINER_POLL_INTERVAL_SECONDS = 5
CONTAINER_MAX_POLL_ATTEMPTS = 6
CONTAINER_MAX_DEFER_ATTEMPTS = 12
CONTAINER_DEFER_SECONDS = 30
CONTAINER_PROCESSING_TIMEOUT_SECONDS = 900
WORKER_LEASE_SECONDS = 180
MAX_WORKER_POLL_BUDGET_SECONDS = 40


class ContainerProcessingDeferred(Exception):
    """Raised internally when a Meta container is still IN_PROGRESS after bounded polling."""

    def __init__(self, creation_id: str, status_code: str, status_detail: str, payload_updates: dict[str, Any]):
        super().__init__(f"Meta container {creation_id} is {status_code}; deferring publish.")
        self.creation_id = creation_id
        self.status_code = status_code
        self.status_detail = status_detail
        self.payload_updates = payload_updates


class MetaGraphError(RuntimeError):
    """Structured, token-sanitized Meta Graph API error with stage and uncertainty flags."""

    def __init__(
        self,
        stage: str,
        diagnostics: dict[str, Any],
        *,
        uncertain: bool = False,
        retryable: bool = False,
    ):
        self.stage = stage
        self.diagnostics = diagnostics
        self.uncertain = uncertain
        self.retryable = retryable
        super().__init__(format_meta_diagnostic_summary(diagnostics))


def _scrub_secret_value(val: Any, *, access_token: str = "", max_len: int = 320) -> str:
    text = "" if val is None else str(val)
    if access_token:
        text = text.replace(access_token, "[REDACTED]")
    return sanitize_error_message(text, max_length=max_len)


def _validated_meta_numeric_code(val: Any) -> int | None:
    """Validate numeric Meta Graph error codes/subcodes so strings cannot smuggle secrets."""
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    text = str(val).strip()
    if re.fullmatch(r"-?\d{1,10}", text):
        return int(text)
    return None


def parse_meta_error_response(resp, stage: str, *, access_token: str = "") -> dict[str, Any]:
    """Parse Meta Graph JSON error responses into sanitized, actionable diagnostics without leaking tokens."""
    http_status = getattr(resp, "status_code", None)
    raw_body: dict[str, Any] = {}
    try:
        parsed = resp.json() if getattr(resp, "content", None) else {}
        if isinstance(parsed, dict):
            raw_body = parsed
    except Exception:
        raw_body = {}

    err = raw_body.get("error") if isinstance(raw_body.get("error"), dict) else {}
    raw_message = err.get("message") or (
        raw_body.get("message") if isinstance(raw_body.get("message"), str) else ""
    )
    if not raw_message:
        raw_text = str(getattr(resp, "text", "") or "").strip()
        raw_message = raw_text[:240] if raw_text and not raw_text.startswith("<") else f"HTTP {http_status}"

    return {
        "stage": stage,
        "http_status": http_status,
        "message": _scrub_secret_value(raw_message, access_token=access_token, max_len=320),
        "code": _validated_meta_numeric_code(err.get("code")),
        "error_subcode": _validated_meta_numeric_code(err.get("error_subcode")),
        "type": _scrub_secret_value(err.get("type"), access_token=access_token, max_len=80)
        if err.get("type")
        else None,
        "fbtrace_id": _scrub_secret_value(err.get("fbtrace_id"), access_token=access_token, max_len=120)
        if err.get("fbtrace_id")
        else None,
        "error_user_title": _scrub_secret_value(err.get("error_user_title"), access_token=access_token, max_len=120)
        if err.get("error_user_title")
        else None,
        "error_user_msg": _scrub_secret_value(err.get("error_user_msg"), access_token=access_token, max_len=240)
        if err.get("error_user_msg")
        else None,
        "recorded_at": timezone.now().isoformat(),
    }


def format_meta_diagnostic_summary(diag: dict[str, Any]) -> str:
    """Format a concise, actionable, sanitized diagnostic summary for DB, UI, and Telegram."""
    stage = str(diag.get("stage") or "meta")
    http_status = diag.get("http_status")
    prefix = f"Meta {stage}"
    if http_status is not None:
        prefix += f" HTTP {http_status}"

    parts: list[str] = []
    numeric_code = _validated_meta_numeric_code(diag.get("code"))
    if numeric_code is not None:
        parts.append(f"Meta error {numeric_code}")
    numeric_subcode = _validated_meta_numeric_code(diag.get("error_subcode"))
    if numeric_subcode is not None:
        parts.append(f"subcode={numeric_subcode}")
    if diag.get("type"):
        parts.append(f"type={diag['type']}")
    if diag.get("fbtrace_id"):
        parts.append(f"fbtrace_id={diag['fbtrace_id']}")

    meta_tags = f" [{', '.join(parts)}]" if parts else ""
    msg = str(diag.get("message") or "Unknown Meta API error").strip()
    user_msg = str(diag.get("error_user_msg") or "").strip()
    if user_msg and user_msg.lower() not in msg.lower():
        msg = f"{msg} — {user_msg}"
    return sanitize_error_message(f"{prefix}{meta_tags}: {msg}", max_length=400)


def _persist_job_payload(job: AutomationJob | None, updates: dict[str, Any]) -> None:
    """Immediately persist container/diagnostic metadata on the existing AutomationJob payload."""
    if job is None or not updates:
        return
    with transaction.atomic():
        locked = AutomationJob.objects.select_for_update().filter(id=job.id).first()
        if not locked:
            return
        payload = dict(locked.payload or {})
        payload.update(updates)
        locked.payload = payload
        locked.save(update_fields=["payload", "updated_at"])
        job.payload = payload


def _get_meta_graph_base() -> str:
    """Return official Graph API base URL matching backend/apps/publishing/oauth.py."""
    version = str(getattr(settings, "META_GRAPH_API_VERSION", "v22.0")).strip().lstrip("/") or "v22.0"
    return f"https://{META_GRAPH_HOST}/{version}"


def _validate_meta_connection_compatibility(connection: SocialAccountConnection) -> list[str]:
    """Verify the Graph API host and stored OAuth token type match Meta Unified / Facebook Login."""
    errors: list[str] = []
    ext_id = str(connection.external_account_id or "").strip()
    if not ext_id or not ext_id.replace("_", "").isalnum():
        errors.append("Connected social account has an invalid external_account_id.")
    meta = connection.metadata if isinstance(connection.metadata, dict) else {}
    token_type = str(meta.get("token_type") or "").strip().upper()
    if token_type and token_type not in ALLOWED_META_TOKEN_TYPES:
        errors.append(
            f"Incompatible Meta token_type '{token_type}' for {META_GRAPH_HOST}. "
            "Reconnect using Meta Unified / Facebook Login."
        )
    if not connection.encrypted_access_token:
        errors.append("Connected social account is missing an encrypted access token.")
    return errors


def _validate_public_cloudinary_https_url(url: str, *, require_cloudinary: bool = False) -> list[str]:
    """Validate that a media URL is a public HTTPS URL (and Cloudinary delivery host when applicable)."""
    errors: list[str] = []
    clean = (url or "").strip()
    if not clean:
        return ["Media asset is missing a public HTTPS storage URL."]
    parsed = urlparse(clean)
    if parsed.scheme.lower() != "https":
        errors.append("Media asset URL must use HTTPS for Instagram/Meta publishing.")
        return errors
    try:
        validate_safe_external_url(clean, resolve_dns=False)
    except ValueError as exc:
        errors.append(f"Media asset URL is not a safe public external URL: {exc}")
        return errors
    hostname = (parsed.hostname or "").lower().strip(".")
    if require_cloudinary and hostname not in ALLOWED_CLOUDINARY_HOSTS and not hostname.endswith(".cloudinary.com"):
        errors.append(
            f"Media asset host '{hostname}' is not a valid Cloudinary HTTPS delivery host (res.cloudinary.com)."
        )
    return errors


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
    """Check IST daily publishing quota excluding skipped/cancelled posts and this post itself."""
    from .queue import count_active_scheduled_posts

    count = count_active_scheduled_posts(
        post.workspace,
        post.content_kind,
        target_dt=post.scheduled_for,
        exclude_post_id=post.id,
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

    candidates = (
        MediaAsset.objects.filter(
            workspace=post.workspace,
            product=post.product,
            asset_type=required_type,
        )
        .exclude(storage_url="")
        .order_by("-created_at")[:25]
    )
    for asset in candidates:
        if (asset.codec_info or {}).get("kind") != "product_media":
            return asset
    return None


def _validate_media_asset(asset: MediaAsset | None, post: ScheduledPost) -> list[str]:
    errors: list[str] = []
    if not asset:
        label = "video (MP4)" if post.content_kind == "reel" else "image (JPEG)"
        return [f"No completed {label} media asset is attached to this scheduled post."]
    if asset.workspace_id != post.workspace_id:
        errors.append("Media asset does not belong to this workspace.")
    if asset.product_id and asset.product_id != post.product_id:
        errors.append("Media asset does not match the scheduled product.")
    codec = asset.codec_info if isinstance(asset.codec_info, dict) else {}
    if codec.get("kind") == "product_media":
        errors.append("Raw product source media cannot be published; render a promotional image or Reel first.")
    expected_type = MediaAsset.AssetType.VIDEO if post.content_kind == "reel" else MediaAsset.AssetType.IMAGE
    if asset.asset_type != expected_type:
        errors.append(f"Expected a {expected_type} media asset for content_kind='{post.content_kind}'.")

    url = (asset.storage_url or "").strip()
    is_cloudinary_asset = bool(asset.cloudinary_public_id) or "cloudinary.com" in url.lower()
    errors.extend(
        _validate_public_cloudinary_https_url(
            url,
            require_cloudinary=is_cloudinary_asset or (not post.is_dry_run),
        )
    )

    if post.content_kind == "reel":
        if asset.width and asset.height and (int(asset.width) != 1080 or int(asset.height) != 1920):
            errors.append(f"Reel dimensions must be 1080x1920 (got {asset.width}x{asset.height}).")
        video_codec = str(codec.get("video_codec") or "").strip().lower()
        if video_codec and video_codec not in ("h264", "libx264", "avc1"):
            errors.append(f"Reel video codec must be H.264 (got '{video_codec}').")
        audio_codec = str(codec.get("audio_codec") or "").strip().lower()
        if audio_codec and audio_codec not in ("aac", "mp4a"):
            errors.append(f"Reel audio codec must be AAC (got '{audio_codec}').")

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
            from .autopilot_v6 import is_autopilot_v6_enabled

            draft_meta = draft.advantages_limitations if isinstance(draft.advantages_limitations, dict) else {}
            v6_gate_ok = (
                is_autopilot_v6_enabled(post.workspace)
                and draft.approval_status != ContentDraft.ApprovalStatus.REJECTED
                and draft_meta.get("automated_quality_gate_passed") is True
            )
            if v6_gate_ok:
                draft_ok = True
            else:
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


def _is_campaign_post(post: ScheduledPost, job: AutomationJob | None = None) -> bool:
    """Identify scheduled posts created by the Daily Campaign Automation planner."""
    if str(post.idempotency_key or "").startswith("campaign:"):
        return True
    if job and isinstance(job.payload, dict) and job.payload.get("daily_campaign"):
        return True
    return False


def _skip_unapproved_campaign_post(
    post: ScheduledPost,
    job: AutomationJob,
    worker_id: str,
    reason: str,
) -> dict[str, Any]:
    """Skip an unapproved or rejected campaign post cleanly without publishing or marking it failed."""
    safe_reason = sanitize_error_message(reason)[:300]
    with transaction.atomic():
        post.status = ScheduledPost.Status.SKIPPED
        post.skip_reason = safe_reason
        post.save(update_fields=["status", "skip_reason", "updated_at"])

        payload = dict(job.payload or {})
        payload["stage"] = "skipped"
        payload["progress_pct"] = 100
        payload["skipped"] = True
        payload["skipped_reason"] = safe_reason
        payload["published_to_meta"] = False
        job.status = AutomationJob.Status.SKIPPED
        job.worker_id = ""
        job.lease_expires_at = None
        job.error_class = ""
        job.failure_reason = ""
        job.payload = payload
        job.save(
            update_fields=[
                "status",
                "worker_id",
                "lease_expires_at",
                "error_class",
                "failure_reason",
                "payload",
                "updated_at",
            ]
        )

        # Cancel any sibling queued/deferred jobs for the same ScheduledPost
        sibling_jobs = (
            AutomationJob.objects.filter(
                workspace=post.workspace,
                job_type__in=PUBLISHING_JOB_TYPES,
                payload__scheduled_post_id=str(post.id),
                status=AutomationJob.Status.QUEUED,
            )
            .exclude(id=job.id)
        )
        for sib in sibling_jobs:
            spay = dict(sib.payload or {})
            spay["stage"] = "skipped"
            spay["skipped_reason"] = safe_reason
            sib.status = AutomationJob.Status.SKIPPED
            sib.lease_expires_at = None
            sib.worker_id = ""
            sib.payload = spay
            sib.save(update_fields=["status", "lease_expires_at", "worker_id", "payload", "updated_at"])

        AuditLog.objects.create(
            workspace=post.workspace,
            action="automation.publish.skipped_unapproved",
            resource_type="ScheduledPost",
            resource_id=str(post.id),
            summary=f"Skipped unapproved campaign {post.content_kind} ({post.channel}): {safe_reason[:160]}",
            metadata={"job_id": str(job.id), "reason": safe_reason},
        )

    _notify_publishing_event(
        post.workspace,
        event_type="publishing.skipped_unapproved",
        severity=Notification.Severity.WARNING,
        title=f"Skipped unapproved campaign post ({post.content_kind})",
        message=(
            f"{post.product.title[:80]} ({post.scheduled_for.astimezone(IST).strftime('%Y-%m-%d %H:%M IST')})\n"
            f"{safe_reason}"
        ),
        send_telegram=True,
    )
    return {
        "job_id": str(job.id),
        "job_type": job.job_type,
        "scheduled_post_id": str(post.id),
        "ok": True,
        "status": "skipped",
        "skipped": True,
        "reason": safe_reason,
        "dry_run": bool(post.is_dry_run),
        "published_to_meta": False,
    }


def _recheck_live_publish_safeguards(post: ScheduledPost) -> None:
    """Refresh DB state and recheck all publishing safeguards immediately before media_publish."""
    post.workspace.refresh_from_db(fields=["preview_mode", "automation_enabled", "global_pause"])
    post.refresh_from_db(fields=["status", "is_dry_run"])

    if post.is_dry_run:
        raise PermissionError("Live Meta publishing blocked: post is marked DRY_RUN.")
    if post.status in (ScheduledPost.Status.SKIPPED, ScheduledPost.Status.PUBLISHED, ScheduledPost.Status.RECONCILING):
        raise PermissionError(f"Live Meta publishing blocked: post status is '{post.status}'.")
    if PublishedPost.objects.filter(scheduled_post=post, is_dry_run=False).exists():
        raise PermissionError("Live Meta publishing blocked: duplicate PublishedPost already exists.")

    if _is_campaign_post(post):
        if not post.draft:
            raise PermissionError("Live Meta publishing blocked: campaign draft is missing.")
        draft_meta = post.draft.advantages_limitations if isinstance(post.draft.advantages_limitations, dict) else {}
        if post.draft.approval_status == ContentDraft.ApprovalStatus.APPROVED:
            if draft_meta.get("live_publish_confirmed") is not True:
                raise PermissionError(
                    "Live Meta publishing blocked: campaign draft approval did not explicitly confirm live publishing."
                )
        else:
            from .autopilot_v6 import check_autopilot_live_publish_gate

            v6_live_ok, v6_blockers = check_autopilot_live_publish_gate(post.workspace)
            if (
                post.draft.approval_status == ContentDraft.ApprovalStatus.REJECTED
                or not v6_live_ok
                or draft_meta.get("automated_quality_gate_passed") is not True
            ):
                blocker_msg = "; ".join(v6_blockers) if v6_blockers else "owner/admin approval is required."
                raise PermissionError(f"Live Meta publishing blocked: {blocker_msg}")

    live_ok, reason = is_live_publishing_allowed(post.workspace)
    if not live_ok:
        raise PermissionError(f"Live Meta publishing blocked: {reason}")


def _check_meta_container_status(
    graph_base: str,
    creation_id: str,
    token: str,
) -> dict[str, Any]:
    """Query an Instagram media container with fields=status_code,status."""
    resp = requests.get(
        f"{graph_base}/{creation_id}",
        params={"fields": "status_code,status", "access_token": token},
        timeout=30,
    )
    if resp.status_code >= 400:
        diag = parse_meta_error_response(resp, "container_status", access_token=token)
        retryable = resp.status_code == 429 or resp.status_code >= 500
        raise MetaGraphError("container_status", diag, uncertain=False, retryable=retryable)

    data = resp.json() if getattr(resp, "content", None) else {}
    if isinstance(data, dict) and data.get("error"):
        diag = parse_meta_error_response(resp, "container_status", access_token=token)
        raise MetaGraphError("container_status", diag, uncertain=False, retryable=False)

    status_code = str((data or {}).get("status_code") or "").strip().upper()
    status_detail = _scrub_secret_value((data or {}).get("status") or "", access_token=token, max_len=240)
    return {"status_code": status_code, "status": status_detail}


def _publish_to_meta(
    post: ScheduledPost,
    connection: SocialAccountConnection,
    caption: str,
    *,
    job: AutomationJob | None = None,
    worker_id: str = "",
    poll_interval_seconds: float | None = None,
    max_poll_attempts: int | None = None,
) -> dict[str, Any]:
    """Live Meta Graph publishing boundary with async container creation, readiness polling, and safe reuse.

    Strictly blocked unless ALL live gates are open. Never called during DRY_RUN execution.
    Persists creation_id immediately in AutomationJob.payload and reuses it across safe retries/deferrals.
    """
    live_ok, reason = is_live_publishing_allowed(post.workspace)
    if not live_ok or post.is_dry_run:
        raise PermissionError(f"Live Meta publishing blocked: {reason}")

    compat_errors = _validate_meta_connection_compatibility(connection)
    if compat_errors:
        raise ValueError("; ".join(compat_errors))

    media_url = (post.media_asset.storage_url if post.media_asset else "").strip()
    url_errors = _validate_public_cloudinary_https_url(media_url, require_cloudinary=True)
    if url_errors:
        raise ValueError("; ".join(url_errors))

    token = connection.get_access_token()
    if not token:
        raise ValueError("Missing decrypted access token for live Meta publishing.")

    graph_base = _get_meta_graph_base()
    account_base = f"{graph_base}/{connection.external_account_id}"
    payload = dict(job.payload or {}) if job and isinstance(job.payload, dict) else {}

    # 1. Reuse existing creation_id if a prior tick already created the container.
    creation_id = str(payload.get("meta_creation_id") or "").strip()
    container_created_at_raw = payload.get("meta_container_created_at")
    defer_count = int(payload.get("meta_container_defer_count") or 0)
    total_poll_count = int(payload.get("meta_container_poll_count") or 0)
    now = timezone.now()

    if not creation_id:
        create_payload: dict[str, Any] = {
            "caption": caption,
            "access_token": token,
        }
        if post.content_kind == "reel":
            create_payload["media_type"] = "REELS"
            create_payload["video_url"] = media_url
            create_payload["share_to_feed"] = "true"
        else:
            create_payload["image_url"] = normalize_instagram_image_url(media_url)

        if job and worker_id:
            heartbeat_job(
                str(job.id),
                worker_id=worker_id,
                lease_seconds=WORKER_LEASE_SECONDS,
                progress_pct=35,
                stage="creating_meta_container",
            )

        try:
            create_resp = requests.post(f"{account_base}/media", data=create_payload, timeout=45)
        except requests.Timeout as exc:
            diag = {
                "stage": "create_container",
                "http_status": None,
                "message": _scrub_secret_value(f"Meta container creation timed out: {exc}", access_token=token),
                "code": None,
                "error_subcode": None,
                "type": "Timeout",
                "fbtrace_id": None,
                "recorded_at": now.isoformat(),
            }
            _persist_job_payload(job, {"meta_error": diag, "stage": "container_create_failed"})
            raise MetaGraphError("create_container", diag, uncertain=False, retryable=True) from exc
        except requests.RequestException as exc:
            diag = {
                "stage": "create_container",
                "http_status": None,
                "message": _scrub_secret_value(f"Meta container creation network error: {exc}", access_token=token),
                "code": None,
                "error_subcode": None,
                "type": type(exc).__name__,
                "fbtrace_id": None,
                "recorded_at": now.isoformat(),
            }
            _persist_job_payload(job, {"meta_error": diag, "stage": "container_create_failed"})
            raise MetaGraphError("create_container", diag, uncertain=False, retryable=True) from exc

        if create_resp.status_code >= 400:
            diag = parse_meta_error_response(create_resp, "create_container", access_token=token)
            _persist_job_payload(job, {"meta_error": diag, "stage": "container_create_failed"})
            retryable = create_resp.status_code == 429 or create_resp.status_code >= 500
            raise MetaGraphError("create_container", diag, uncertain=False, retryable=retryable)

        create_body = create_resp.json() if getattr(create_resp, "content", None) else {}
        if isinstance(create_body, dict) and create_body.get("error"):
            diag = parse_meta_error_response(create_resp, "create_container", access_token=token)
            _persist_job_payload(job, {"meta_error": diag, "stage": "container_create_failed"})
            raise MetaGraphError("create_container", diag, uncertain=False, retryable=False)

        creation_id = str((create_body or {}).get("id", "")).strip()
        if not creation_id:
            diag = {
                "stage": "create_container",
                "http_status": create_resp.status_code,
                "message": "Meta container creation returned no creation_id.",
                "code": None,
                "error_subcode": None,
                "type": None,
                "fbtrace_id": None,
                "recorded_at": now.isoformat(),
            }
            _persist_job_payload(job, {"meta_error": diag})
            raise MetaGraphError("create_container", diag, uncertain=False, retryable=False)

        container_created_at_raw = now.isoformat()
        _persist_job_payload(
            job,
            {
                "meta_creation_id": creation_id,
                "meta_container_created_at": container_created_at_raw,
                "meta_container_status": "CREATED",
                "meta_container_status_detail": "",
                "meta_container_poll_count": 0,
                "meta_container_defer_count": defer_count,
                "meta_graph_host": META_GRAPH_HOST,
                "meta_error": None,
            },
        )

    created_dt = parse_datetime(container_created_at_raw) if isinstance(container_created_at_raw, str) else None
    if created_dt and timezone.is_naive(created_dt):
        created_dt = timezone.make_aware(created_dt, dt_timezone.utc)

    # 2. Poll container processing status with bounded attempts and worker heartbeat renewal.
    interval = (
        CONTAINER_POLL_INTERVAL_SECONDS
        if poll_interval_seconds is None
        else max(0.0, float(poll_interval_seconds))
    )
    attempts = (
        CONTAINER_MAX_POLL_ATTEMPTS
        if max_poll_attempts is None
        else max(1, int(max_poll_attempts))
    )
    poll_started_mono = time.monotonic()
    last_status_code = ""
    last_status_detail = ""

    for attempt_idx in range(attempts):
        if job and worker_id:
            progress = min(80, 45 + (attempt_idx * 5))
            heartbeat_job(
                str(job.id),
                worker_id=worker_id,
                lease_seconds=WORKER_LEASE_SECONDS,
                progress_pct=progress,
                stage="checking_container_status",
            )

        status_info = _check_meta_container_status(graph_base, creation_id, token)
        last_status_code = status_info["status_code"]
        last_status_detail = status_info["status"]
        total_poll_count += 1

        _persist_job_payload(
            job,
            {
                "meta_creation_id": creation_id,
                "meta_container_status": last_status_code or "UNKNOWN",
                "meta_container_status_detail": last_status_detail,
                "meta_container_poll_count": total_poll_count,
                "meta_container_last_checked_at": timezone.now().isoformat(),
            },
        )

        if last_status_code == "FINISHED":
            break

        if last_status_code == "PUBLISHED":
            # Container is already published on Meta; never call media_publish again!
            diag = {
                "stage": "container_status",
                "http_status": 200,
                "message": (
                    f"Meta container {creation_id} already reports status_code=PUBLISHED. "
                    "Skipping duplicate media_publish; manual reconciliation required to record platform post ID."
                ),
                "code": None,
                "error_subcode": None,
                "type": "ContainerAlreadyPublished",
                "fbtrace_id": None,
                "recorded_at": timezone.now().isoformat(),
            }
            _persist_job_payload(job, {"meta_error": diag})
            raise MetaGraphError("container_status", diag, uncertain=True, retryable=False)

        if last_status_code in ("ERROR", "EXPIRED"):
            diag = {
                "stage": "container_status",
                "http_status": 200,
                "message": (
                    f"Meta container {creation_id} returned {last_status_code}"
                    f"{f': {last_status_detail}' if last_status_detail else '.'}"
                ),
                "code": None,
                "error_subcode": None,
                "type": f"Container{last_status_code.title()}",
                "fbtrace_id": None,
                "recorded_at": timezone.now().isoformat(),
            }
            _persist_job_payload(job, {"meta_error": diag})
            raise MetaGraphError("container_status", diag, uncertain=False, retryable=False)

        # IN_PROGRESS (or blank/pending status): check processing timeout before waiting/deferring.
        elapsed_total = (timezone.now() - created_dt).total_seconds() if created_dt else 0.0
        if elapsed_total >= CONTAINER_PROCESSING_TIMEOUT_SECONDS:
            diag = {
                "stage": "container_status",
                "http_status": 200,
                "message": (
                    f"Meta container {creation_id} timed out after {int(elapsed_total)}s "
                    f"in status '{last_status_code or 'UNKNOWN'}' before media_publish."
                ),
                "code": None,
                "error_subcode": None,
                "type": "ContainerProcessingTimeout",
                "fbtrace_id": None,
                "recorded_at": timezone.now().isoformat(),
            }
            _persist_job_payload(job, {"meta_error": diag})
            raise MetaGraphError("container_status", diag, uncertain=False, retryable=False)

        has_more_attempts = attempt_idx < attempts - 1
        within_budget = (time.monotonic() - poll_started_mono) + interval < MAX_WORKER_POLL_BUDGET_SECONDS
        if has_more_attempts and within_budget:
            if interval > 0:
                time.sleep(interval)
        else:
            break

    if last_status_code != "FINISHED":
        next_defer_count = defer_count + 1
        elapsed_total = (timezone.now() - created_dt).total_seconds() if created_dt else 0.0
        if (
            next_defer_count > CONTAINER_MAX_DEFER_ATTEMPTS
            or elapsed_total >= CONTAINER_PROCESSING_TIMEOUT_SECONDS
        ):
            diag = {
                "stage": "container_status",
                "http_status": 200,
                "message": (
                    f"Meta container {creation_id} did not reach FINISHED after "
                    f"{defer_count} deferrals ({int(elapsed_total)}s) in status '{last_status_code or 'UNKNOWN'}'. "
                    "Stopped safely before media_publish."
                ),
                "code": None,
                "error_subcode": None,
                "type": "ContainerProcessingTimeout",
                "fbtrace_id": None,
                "recorded_at": timezone.now().isoformat(),
            }
            _persist_job_payload(job, {"meta_error": diag})
            raise MetaGraphError("container_status", diag, uncertain=False, retryable=False)

        raise ContainerProcessingDeferred(
            creation_id=creation_id,
            status_code=last_status_code or "IN_PROGRESS",
            status_detail=last_status_detail,
            payload_updates={
                "meta_creation_id": creation_id,
                "meta_container_created_at": container_created_at_raw or now.isoformat(),
                "meta_container_status": last_status_code or "IN_PROGRESS",
                "meta_container_status_detail": last_status_detail,
                "meta_container_poll_count": total_poll_count,
                "meta_container_defer_count": next_defer_count,
                "meta_graph_host": META_GRAPH_HOST,
                "meta_error": None,
            },
        )

    # 3. Recheck ALL publishing safeguards & duplicate protection immediately before media_publish!
    _recheck_live_publish_safeguards(post)

    if job and worker_id:
        heartbeat_job(
            str(job.id),
            worker_id=worker_id,
            lease_seconds=WORKER_LEASE_SECONDS,
            progress_pct=88,
            stage="calling_media_publish",
        )

    # After this request begins, any timeout/4xx/5xx or empty ID is uncertain and MUST trigger reconciliation.
    try:
        pub_resp = requests.post(
            f"{account_base}/media_publish",
            data={"creation_id": creation_id, "access_token": token},
            timeout=45,
        )
    except requests.Timeout as exc:
        diag = {
            "stage": "media_publish",
            "http_status": None,
            "message": _scrub_secret_value(f"Meta media_publish timed out: {exc}", access_token=token),
            "code": None,
            "error_subcode": None,
            "type": "Timeout",
            "fbtrace_id": None,
            "recorded_at": timezone.now().isoformat(),
        }
        _persist_job_payload(job, {"meta_error": diag})
        raise MetaGraphError("media_publish", diag, uncertain=True, retryable=False) from exc
    except requests.RequestException as exc:
        diag = {
            "stage": "media_publish",
            "http_status": None,
            "message": _scrub_secret_value(f"Meta media_publish network error: {exc}", access_token=token),
            "code": None,
            "error_subcode": None,
            "type": type(exc).__name__,
            "fbtrace_id": None,
            "recorded_at": timezone.now().isoformat(),
        }
        _persist_job_payload(job, {"meta_error": diag})
        raise MetaGraphError("media_publish", diag, uncertain=True, retryable=False) from exc

    if pub_resp.status_code >= 400:
        diag = parse_meta_error_response(pub_resp, "media_publish", access_token=token)
        classification = classify_meta_error(diag)
        diag["category"] = classification["category"]
        diag["action"] = classification["action"]
        _persist_job_payload(job, {"meta_error": diag})
        # Defer only when Meta confirms the container is genuinely still IN_PROGRESS.
        # If the container is already FINISHED (or PUBLISHED/ERROR/EXPIRED/unknown),
        # treat media_publish HTTP 400 as uncertain and require manual reconciliation.
        if classification["category"] == "container_not_ready":
            try:
                status_info = _check_meta_container_status(graph_base, creation_id, token)
                sc = (status_info.get("status_code") or "").strip().upper()
                if sc == "IN_PROGRESS" and (defer_count + 1) <= CONTAINER_MAX_DEFER_ATTEMPTS:
                    raise ContainerProcessingDeferred(
                        creation_id=creation_id,
                        status_code=sc,
                        status_detail=status_info.get("status", ""),
                        payload_updates={
                            "meta_creation_id": creation_id,
                            "meta_container_status": sc,
                            "meta_container_defer_count": defer_count + 1,
                            "meta_error": diag,
                        },
                    )
            except ContainerProcessingDeferred:
                raise
            except Exception:
                pass
        raise MetaGraphError("media_publish", diag, uncertain=True, retryable=False)

    pub_body = pub_resp.json() if getattr(pub_resp, "content", None) else {}
    if isinstance(pub_body, dict) and pub_body.get("error"):
        diag = parse_meta_error_response(pub_resp, "media_publish", access_token=token)
        _persist_job_payload(job, {"meta_error": diag})
        raise MetaGraphError("media_publish", diag, uncertain=True, retryable=False)

    platform_post_id = str((pub_body or {}).get("id", "")).strip()
    if not platform_post_id:
        diag = {
            "stage": "media_publish",
            "http_status": pub_resp.status_code,
            "message": "Meta media_publish returned empty post id; manual reconciliation required.",
            "code": None,
            "error_subcode": None,
            "type": "EmptyPlatformPostId",
            "fbtrace_id": None,
            "recorded_at": timezone.now().isoformat(),
        }
        _persist_job_payload(job, {"meta_error": diag})
        raise MetaGraphError("media_publish", diag, uncertain=True, retryable=False)

    permalink = ""
    try:
        meta_resp = requests.get(
            f"{graph_base}/{platform_post_id}",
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
        "container_status": last_status_code,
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

    # Daily campaign posts must NEVER publish or fail if human review hasn't approved them yet
    # unless Autopilot V6 is enabled and Content Quality Gate passes.
    if _is_campaign_post(post, job):
        draft = post.draft
        if not draft or draft.approval_status == ContentDraft.ApprovalStatus.REJECTED:
            return _skip_unapproved_campaign_post(
                post,
                job,
                worker_id,
                "Skipped campaign post: content was not approved (linked ContentDraft was rejected or missing).",
            )
        if draft.approval_status != ContentDraft.ApprovalStatus.APPROVED:
            from .autopilot_v6 import evaluate_content_quality_gate_v6, is_autopilot_v6_enabled

            if is_autopilot_v6_enabled(post.workspace):
                if not post.media_asset_id and timezone.now() < post.scheduled_for:
                    post.status = ScheduledPost.Status.PLANNED
                    post.save(update_fields=["status", "updated_at"])
                    seconds_left = max(30, min(int((post.scheduled_for - timezone.now()).total_seconds()), 300))
                    defer_publishing_job(
                        job,
                        delay_seconds=seconds_left,
                        payload_updates={"awaiting_render_since": timezone.now().isoformat()},
                        stage="awaiting_render",
                    )
                    return {
                        "job_id": str(job.id),
                        "job_type": job.job_type,
                        "scheduled_post_id": str(post.id),
                        "ok": True,
                        "status": "queued",
                        "deferred": True,
                        "awaiting_render": True,
                        "dry_run": effective_dry_run,
                    }
                gate_res = evaluate_content_quality_gate_v6(post)
                if not gate_res["passed"]:
                    return _skip_unapproved_campaign_post(
                        post,
                        job,
                        worker_id,
                        f"Skipped Autopilot V6 post (quality gate): {'; '.join(gate_res['errors'])}",
                    )
                post.draft.refresh_from_db()
            else:
                if timezone.now() >= post.scheduled_for:
                    return _skip_unapproved_campaign_post(
                        post,
                        job,
                        worker_id,
                        "Skipped campaign post: content was not approved before the scheduled IST slot.",
                    )
                # Slot is still ahead — revert status from PREPARING back to PLANNED and wait cleanly.
                post.status = ScheduledPost.Status.PLANNED
                post.save(update_fields=["status", "updated_at"])
                seconds_left = max(30, min(int((post.scheduled_for - timezone.now()).total_seconds()), 300))
                defer_publishing_job(
                    job,
                    delay_seconds=seconds_left,
                    payload_updates={
                        "media_asset_id": str(post.media_asset_id) if post.media_asset_id else None,
                        "awaiting_approval_since": timezone.now().isoformat(),
                    },
                    stage="awaiting_human_approval",
                )
                return {
                    "job_id": str(job.id),
                    "job_type": job.job_type,
                    "scheduled_post_id": str(post.id),
                    "ok": True,
                    "status": "queued",
                    "deferred": True,
                    "awaiting_human_approval": True,
                    "dry_run": effective_dry_run,
                }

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

    # Never automatically retry or alter a post/job already awaiting manual reconciliation.
    if job.requires_reconciliation or post.status == ScheduledPost.Status.RECONCILING:
        return {
            "job_id": str(job.id),
            "job_type": job.job_type,
            "scheduled_post_id": str(post.id),
            "ok": False,
            "status": "awaiting_review",
            "requires_reconciliation": True,
            "dry_run": bool(post.is_dry_run),
        }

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

    if post.status == ScheduledPost.Status.SKIPPED:
        return _skip_unapproved_campaign_post(
            post,
            job,
            worker_id,
            post.skip_reason or "ScheduledPost is already in SKIPPED status.",
        )

    if _is_campaign_post(post, job) and (
        not post.draft or post.draft.approval_status != ContentDraft.ApprovalStatus.APPROVED
    ):
        from .autopilot_v6 import (
            check_autopilot_live_publish_gate,
            evaluate_content_quality_gate_v6,
            is_autopilot_v6_enabled,
        )

        v6_ok = False
        v6_reason = ""
        if (
            post.draft
            and post.draft.approval_status != ContentDraft.ApprovalStatus.REJECTED
            and is_autopilot_v6_enabled(post.workspace)
        ):
            gate_res = evaluate_content_quality_gate_v6(post)
            post.draft.refresh_from_db()
            if gate_res["passed"]:
                if effective_dry_run:
                    v6_ok = True
                else:
                    live_ok, blockers = check_autopilot_live_publish_gate(post.workspace)
                    v6_ok = bool(live_ok)
                    if not v6_ok:
                        v6_reason = "; ".join(blockers)
            else:
                v6_reason = "; ".join(gate_res["errors"])

        if not v6_ok:
            status_label = post.draft.approval_status if post.draft else "missing"
            return _skip_unapproved_campaign_post(
                post,
                job,
                worker_id,
                v6_reason
                or f"Skipped campaign post: content was not approved before the scheduled IST slot (draft status: {status_label}).",
            )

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
        try:
            meta_res = _publish_to_meta(
                post,
                connection,
                validation["caption_snapshot"],
                job=job,
                worker_id=worker_id,
            )
        except TypeError:
            # Compatibility with unit tests patching _publish_to_meta(post, connection, caption)
            meta_res = _publish_to_meta(post, connection, validation["caption_snapshot"])
    except ContainerProcessingDeferred as exc:
        post.status = ScheduledPost.Status.PREPARING
        post.skip_reason = f"Meta container {exc.creation_id} is {exc.status_code}; retrying status check shortly."[:300]
        post.save(update_fields=["status", "skip_reason", "updated_at"])
        deferred = defer_publishing_job(
            job,
            delay_seconds=CONTAINER_DEFER_SECONDS,
            payload_updates=exc.payload_updates,
            stage="awaiting_container_ready",
        )
        return {
            "job_id": str(job.id),
            "job_type": job.job_type,
            "scheduled_post_id": str(post.id),
            "ok": True,
            "status": "queued",
            "deferred": True,
            "creation_id": exc.creation_id,
            "container_status": exc.status_code,
            "next_poll_after": (deferred.payload or {}).get("next_poll_after"),
            "dry_run": False,
        }
    except PermissionError as exc:
        post.status = ScheduledPost.Status.READY
        post.is_dry_run = True
        post.skip_reason = sanitize_error_message(str(exc))[:300]
        post.save(update_fields=["status", "is_dry_run", "skip_reason", "updated_at"])
        record_job_failure(job, "LivePublishingBlocked", str(exc), non_retryable=True)
        return {"job_id": str(job.id), "job_type": job.job_type, "ok": False, "status": "failed", "dry_run": True}
    except MetaGraphError as exc:
        summary = str(exc)
        diag = exc.diagnostics
        if exc.uncertain:
            post.status = ScheduledPost.Status.RECONCILING
            post.skip_reason = sanitize_error_message(summary)[:300]
            post.save(update_fields=["status", "skip_reason", "updated_at"])
            record_job_failure(job, "UncertainLivePublish", summary, uncertain_publish=True)
            AuditLog.objects.create(
                workspace=post.workspace,
                action="automation.publish.reconciliation_required",
                resource_type="ScheduledPost",
                resource_id=str(post.id),
                summary=f"Uncertain live publish flagged for reconciliation: {summary[:180]}",
                metadata={"job_id": str(job.id), "meta_error": diag},
            )
            _notify_publishing_event(
                post.workspace,
                event_type="publishing.reconciliation_required",
                severity=Notification.Severity.ERROR,
                title="Live publish requires manual reconciliation",
                message=f"{post.product.title[:80]} ({post.content_kind} · {post.channel})\n{summary}",
                send_telegram=True,
            )
            return {
                "job_id": str(job.id),
                "job_type": job.job_type,
                "scheduled_post_id": str(post.id),
                "ok": False,
                "status": "awaiting_review",
                "requires_reconciliation": True,
                "meta_error": diag,
                "dry_run": False,
            }

        # Definite failure BEFORE media_publish (e.g., container ERROR/EXPIRED/timeout/HTTP 400 on /media).
        error_class = str(diag.get("type") or "MetaContainerError")[:80]
        if exc.retryable and job.attempt_count < job.max_retries:
            post.status = ScheduledPost.Status.PREPARING
            post.skip_reason = sanitize_error_message(summary)[:300]
            post.save(update_fields=["status", "skip_reason", "updated_at"])
            record_job_failure(job, error_class, summary, non_retryable=False)
            return {
                "job_id": str(job.id),
                "job_type": job.job_type,
                "scheduled_post_id": str(post.id),
                "ok": False,
                "status": "queued",
                "meta_error": diag,
                "dry_run": False,
            }

        post.status = ScheduledPost.Status.FAILED
        post.skip_reason = sanitize_error_message(summary)[:300]
        post.save(update_fields=["status", "skip_reason", "updated_at"])
        record_job_failure(job, error_class, summary, non_retryable=True)
        AuditLog.objects.create(
            workspace=post.workspace,
            action="automation.publish.container_failed",
            resource_type="ScheduledPost",
            resource_id=str(post.id),
            summary=f"Meta container failed before publish: {summary[:180]}",
            metadata={"job_id": str(job.id), "meta_error": diag},
        )
        _notify_publishing_event(
            post.workspace,
            event_type="publishing.live_failed",
            severity=Notification.Severity.ERROR,
            title="Live publish failed before media_publish",
            message=f"{post.product.title[:80]} ({post.content_kind} · {post.channel})\n{summary}",
            send_telegram=True,
        )
        return {
            "job_id": str(job.id),
            "job_type": job.job_type,
            "scheduled_post_id": str(post.id),
            "ok": False,
            "status": "failed",
            "meta_error": diag,
            "dry_run": False,
        }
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
        record_job_failure(job, type(exc).__name__, str(exc), non_retryable=isinstance(exc, ValueError))
        _notify_publishing_event(
            post.workspace,
            event_type="publishing.live_failed",
            severity=Notification.Severity.ERROR,
            title="Live publish failed",
            message=f"{post.product.title[:80]} ({post.content_kind} · {post.channel}): {sanitize_error_message(str(exc))}",
            send_telegram=True,
        )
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
                "meta_creation_id": meta_res.get("creation_id"),
                "meta_container_status": meta_res.get("container_status") or "FINISHED",
                "meta_error": None,
            },
        )
        is_v6_auto_pub = bool(
            post.draft and post.draft.approval_status != ContentDraft.ApprovalStatus.APPROVED
        )
        AuditLog.objects.create(
            workspace=post.workspace,
            actor=None,
            action="autopilot_v6.post.auto_published_live" if is_v6_auto_pub else "automation.publish.live_completed",
            resource_type="PublishedPost",
            resource_id=str(pub.id),
            summary=(
                f"Autopilot V6 published {post.content_kind} live to {post.channel} (platform_id={pub.platform_post_id})."
                if is_v6_auto_pub
                else f"Published {post.content_kind} live to {post.channel} (platform_id={pub.platform_post_id})."
            ),
            metadata={
                "job_id": str(job.id),
                "scheduled_post_id": str(post.id),
                "creation_id": meta_res.get("creation_id"),
                "automated_decision": is_v6_auto_pub,
            },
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
    import logging

    log = logging.getLogger(__name__)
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
        try:
            if job.job_type == AutomationJob.JobType.PREPARE_PUBLISHING:
                results.append(execute_prepare_publishing_job(job, worker_id=worker_id))
            elif job.job_type == AutomationJob.JobType.PUBLISH_POST:
                results.append(execute_publish_post_job(job, worker_id=worker_id))
        except Exception as exc:
            err_cls = type(exc).__name__
            safe_msg = sanitize_error_message(str(exc))
            log.exception(
                "scheduler.publishing.job_failed job_id=%s job_type=%s error_class=%s",
                job.id,
                job.job_type,
                err_cls,
            )
            record_job_failure(job, err_cls, safe_msg)
            results.append(
                {
                    "job_id": str(job.id),
                    "job_type": job.job_type,
                    "ok": False,
                    "status": "failed",
                    "error_class": err_cls,
                    "error": safe_msg,
                }
            )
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


# ---------------------------------------------------------------------------
# Instagram HTTP 400 hardening & Organic Content Mode Publishing
# ---------------------------------------------------------------------------

MAX_IG_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IG_VIDEO_BYTES = 300 * 1024 * 1024
_CLOUDINARY_UPLOAD_RE = re.compile(
    r"^(https://res\.cloudinary\.com/[^/]+/image/upload/)(.+)$",
    re.IGNORECASE,
)


def normalize_instagram_image_url(url: str) -> str:
    """Convert Cloudinary PNG/WebP/image URLs to JPEG (f_jpg,q_90) required by Instagram Graph API."""
    clean = (url or "").strip()
    if not clean:
        return ""
    parsed = urlparse(clean)
    if parsed.scheme.lower() != "https":
        return clean
    m = _CLOUDINARY_UPLOAD_RE.match(clean)
    if m:
        prefix, rest = m.group(1), m.group(2)
        if not rest.startswith("f_jpg") and "/f_jpg" not in rest:
            # Strip trailing .png/.webp/.gif extension if present when adding f_jpg transform
            rest_jpg = re.sub(r"\.(png|webp|gif)(\?.*)?$", r".jpg\2", rest, flags=re.IGNORECASE)
            return f"{prefix}f_jpg,q_90/{rest_jpg}"
        return clean
    return clean


def classify_meta_error(diag: dict[str, Any] | None) -> dict[str, Any]:
    """Classify Meta Graph API errors into actionable recovery categories."""
    d = diag or {}
    code = _validated_meta_numeric_code(d.get("code"))
    subcode = _validated_meta_numeric_code(d.get("error_subcode"))
    msg = str(d.get("message") or "").lower()

    if code == 9007 or subcode == 2207027 or "not ready" in msg or "media id is not available" in msg:
        return {
            "category": "container_not_ready",
            "retryable": True,
            "action": "Re-poll container status_code and retry media_publish once FINISHED.",
        }
    if code == 190 or "access token" in msg or "session has expired" in msg:
        return {
            "category": "token_invalid",
            "retryable": False,
            "action": "Reconnect the Instagram account via Meta OAuth to refresh the access token.",
        }
    if code in (10, 200, 294) or "permission" in msg:
        return {
            "category": "permission_missing",
            "retryable": False,
            "action": "Grant instagram_basic, instagram_content_publish, and pages_show_list permissions.",
        }
    if code in (4, 9, 17, 32, 613) or subcode in (2207042, 2207051) or "limit" in msg:
        return {
            "category": "rate_limit",
            "retryable": True,
            "action": "Wait for the Instagram publishing rate limit or 24-hour quota window to reset.",
        }
    if code in (36000, 36003) or subcode in (2207009, 2207052) or "aspect ratio" in msg or "image format" in msg or "could not be fetched" in msg:
        return {
            "category": "media_invalid",
            "retryable": False,
            "action": "Verify the public HTTPS URL serves a valid RGB JPEG (1080x1350) or H.264/AAC MP4 (1080x1920) accessible to Meta.",
        }
    return {
        "category": "unknown",
        "retryable": False,
        "action": "Inspect Meta error code, subcode, and fbtrace_id in diagnostics before retrying.",
    }


def check_media_url_accessibility(
    url: str,
    *,
    expected_kind: str = "image",
    timeout: int = 15,
) -> dict[str, Any]:
    """Verify Meta's crawler can fetch a public HTTPS media URL with valid MIME type and size."""
    clean = (url or "").strip()
    url_errors = _validate_public_cloudinary_https_url(clean, require_cloudinary=False)
    if url_errors:
        return {"ok": False, "url": clean, "error": "; ".join(url_errors)}

    kind = (expected_kind or "image").strip().lower()
    allowed_types = ("video/mp4", "application/octet-stream") if kind == "reel" else ("image/jpeg", "image/jpg")
    max_bytes = MAX_IG_VIDEO_BYTES if kind == "reel" else MAX_IG_IMAGE_BYTES

    def _inspect(resp) -> dict[str, Any]:
        status = int(getattr(resp, "status_code", 0) or 0)
        headers = {str(k).lower(): str(v) for k, v in (getattr(resp, "headers", None) or {}).items()}
        ct = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        cl_raw = headers.get("content-length", "")
        cr_raw = headers.get("content-range", "")
        size_bytes: int | None = None
        if cr_raw and "/" in cr_raw:
            total_part = cr_raw.rsplit("/", 1)[-1].strip()
            if total_part.isdigit():
                size_bytes = int(total_part)
        if size_bytes is None and cl_raw.isdigit():
            size_bytes = int(cl_raw)

        if status not in (200, 206):
            return {"ok": False, "url": clean, "status_code": status, "content_type": ct, "error": f"Media URL returned HTTP {status}."}
        if ct and ct not in allowed_types:
            return {
                "ok": False,
                "url": clean,
                "status_code": status,
                "content_type": ct,
                "error": f"Unsupported Content-Type '{ct}' for Instagram {kind}. Expected one of: {', '.join(allowed_types)}.",
            }
        if size_bytes is not None:
            if size_bytes <= 0:
                return {"ok": False, "url": clean, "status_code": status, "size_bytes": 0, "error": "Media file size is 0 bytes."}
            if size_bytes > max_bytes:
                return {
                    "ok": False,
                    "url": clean,
                    "status_code": status,
                    "size_bytes": size_bytes,
                    "error": f"Media file exceeds Instagram limit ({size_bytes} > {max_bytes} bytes).",
                }
        return {"ok": True, "url": clean, "status_code": status, "content_type": ct, "size_bytes": size_bytes}

    try:
        head_resp = requests.head(clean, allow_redirects=True, timeout=timeout)
        if getattr(head_resp, "status_code", 0) in (403, 405, 501):
            get_resp = requests.get(clean, headers={"Range": "bytes=0-1023"}, stream=True, timeout=timeout)
            try:
                return _inspect(get_resp)
            finally:
                try:
                    get_resp.close()
                except Exception:
                    pass
        return _inspect(head_resp)
    except requests.RequestException as exc:
        return {"ok": False, "url": clean, "error": sanitize_error_message(f"Media URL check failed: {exc}")}


def validate_meta_token_live(connection: SocialAccountConnection, *, timeout: int = 15) -> dict[str, Any]:
    """Perform live Instagram account + publishing quota preflight check via Meta Graph API."""
    compat_errors = _validate_meta_connection_compatibility(connection)
    if compat_errors:
        return {"ok": False, "category": "connection_invalid", "error": "; ".join(compat_errors)}
    token = connection.get_access_token()
    if not token:
        return {"ok": False, "category": "token_invalid", "error": "Missing decrypted access token."}

    graph_base = _get_meta_graph_base()
    ig_id = str(connection.external_account_id).strip()
    try:
        acct_resp = requests.get(
            f"{graph_base}/{ig_id}",
            params={"fields": "id,username", "access_token": token},
            timeout=timeout,
        )
        if acct_resp.status_code >= 400:
            diag = parse_meta_error_response(acct_resp, "token_preflight", access_token=token)
            cls = classify_meta_error(diag)
            return {
                "ok": False,
                "category": cls["category"],
                "error": format_meta_diagnostic_summary(diag),
                "action": cls["action"],
                "diagnostics": diag,
            }
        acct_data = acct_resp.json() if getattr(acct_resp, "content", None) else {}
    except requests.RequestException as exc:
        return {"ok": False, "category": "network", "error": sanitize_error_message(f"Meta token preflight failed: {exc}")}

    quota_usage = None
    quota_total = None
    try:
        lim_resp = requests.get(
            f"{graph_base}/{ig_id}/content_publishing_limit",
            params={"fields": "config,quota_usage", "access_token": token},
            timeout=timeout,
        )
        if lim_resp.status_code == 200:
            lim_body = lim_resp.json() if getattr(lim_resp, "content", None) else {}
            items = lim_body.get("data") if isinstance(lim_body, dict) else None
            first = items[0] if isinstance(items, list) and items else {}
            if isinstance(first, dict):
                quota_usage = first.get("quota_usage")
                cfg = first.get("config") if isinstance(first.get("config"), dict) else {}
                quota_total = cfg.get("quota_total")
    except Exception:
        pass

    quota_exhausted = (
        isinstance(quota_usage, int) and isinstance(quota_total, int) and quota_total > 0 and quota_usage >= quota_total
    )
    return {
        "ok": not quota_exhausted,
        "category": "rate_limit" if quota_exhausted else "ok",
        "account_id": str(acct_data.get("id") or ig_id),
        "username": str(acct_data.get("username") or connection.username or ""),
        "quota_usage": quota_usage,
        "quota_total": quota_total,
        "error": (
            f"Instagram 24-hour publishing limit reached ({quota_usage}/{quota_total})."
            if quota_exhausted
            else ""
        ),
    }


def reconcile_uncertain_meta_publish(
    connection: SocialAccountConnection,
    creation_id: str,
    caption: str,
    *,
    published_after: datetime | None = None,
    timeout: int = 20,
) -> dict[str, Any]:
    """Reconcile an uncertain media_publish response by inspecting container status and recent IG media."""
    token = connection.get_access_token()
    if not token:
        return {"reconciled": False, "status": "missing_token"}
    graph_base = _get_meta_graph_base()
    ig_id = str(connection.external_account_id).strip()

    if creation_id:
        try:
            st = _check_meta_container_status(graph_base, creation_id, token)
            if st.get("status_code") in ("ERROR", "EXPIRED"):
                return {"reconciled": True, "published": False, "container_status": st["status_code"], "detail": st.get("status", "")}
        except Exception:
            pass

    target_head = (caption or "").strip()[:120].lower()
    if not target_head:
        return {"reconciled": False, "status": "no_caption_to_match"}

    try:
        resp = requests.get(
            f"{graph_base}/{ig_id}/media",
            params={"fields": "id,caption,permalink,timestamp", "limit": 10, "access_token": token},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return {"reconciled": False, "status": f"http_{resp.status_code}"}
        items = (resp.json() or {}).get("data") or []
        for item in items:
            item_cap = str(item.get("caption") or "").strip().lower()
            item_ts_raw = item.get("timestamp")
            if published_after and isinstance(item_ts_raw, str):
                item_dt = parse_datetime(item_ts_raw)
                if item_dt and item_dt < (published_after - timedelta(minutes=10)):
                    continue
            if target_head and item_cap.startswith(target_head[:60]):
                return {
                    "reconciled": True,
                    "published": True,
                    "platform_post_id": str(item.get("id") or ""),
                    "published_url": str(item.get("permalink") or ""),
                    "timestamp": item_ts_raw,
                }
    except Exception as exc:
        return {"reconciled": False, "status": "error", "error": sanitize_error_message(str(exc))}

    return {"reconciled": False, "published": False, "status": "not_found_yet"}


def _compose_organic_caption(post: OrganicContentPost) -> str:
    parts = [p for p in [(post.caption or "").strip()] if p]
    tags = " ".join(
        h if str(h).startswith("#") else f"#{h}"
        for h in (post.hashtags or [])
        if str(h).strip()
    )
    if tags:
        parts.append(tags)
    return "\n\n".join(parts).strip()


def _is_organic_live_allowed(post: OrganicContentPost) -> tuple[bool, str]:
    ws = post.workspace
    cfg = OrganicContentConfig.objects.filter(workspace=ws).first()
    if not cfg or not cfg.live_publishing_enabled or not cfg.live_authorized_at:
        return False, "Organic live publishing is disabled; owner authorization ('ENABLE LIVE ORGANIC') is required."
    if post.is_dry_run:
        return False, "Post is marked DRY_RUN."
    if ws.global_pause:
        return False, "Workspace global pause is active."
    if getattr(settings, "DRY_RUN", True):
        return False, "Server DRY_RUN=true blocks live publishing."
    if not getattr(settings, "ALLOW_LIVE_PUBLISHING", False):
        return False, "Server ALLOW_LIVE_PUBLISHING=false blocks live publishing."
    if not getattr(settings, "ENABLE_SCHEDULED_LIVE_PUBLISHING", False):
        return False, "Server ENABLE_SCHEDULED_LIVE_PUBLISHING=false blocks live publishing."
    if not getattr(settings, "AUTOMATION_ENABLED", False):
        return False, "Server AUTOMATION_ENABLED=false blocks live publishing."
    return True, "Live organic publishing gates open."


def _merge_organic_diagnostics(post: OrganicContentPost, updates: dict[str, Any]) -> dict[str, Any]:
    """Safely merge diagnostics updates into post.diagnostics without wiping notification markers.

    Reads the latest diagnostics JSON from the DB when the post is saved so a stale in-memory
    instance can never erase previously recorded ``diagnostics['notifications']`` entries.
    """
    local_diag = dict(post.diagnostics) if isinstance(post.diagnostics, dict) else {}
    latest_db_diag: dict[str, Any] = {}
    if getattr(post, "pk", None):
        raw_db = (
            OrganicContentPost.objects.filter(pk=post.pk)
            .values_list("diagnostics", flat=True)
            .first()
        )
        if isinstance(raw_db, dict):
            latest_db_diag = dict(raw_db)

    merged: dict[str, Any] = {**latest_db_diag, **local_diag}
    merged_notifications: dict[str, Any] = {}
    for src in (latest_db_diag, local_diag, updates):
        if isinstance(src, dict) and isinstance(src.get("notifications"), dict):
            merged_notifications.update(src["notifications"])

    for k, v in (updates or {}).items():
        if k == "notifications":
            continue
        merged[k] = v

    if merged_notifications:
        merged["notifications"] = merged_notifications

    post.diagnostics = merged
    return merged


def _poll_container_until_ready(
    graph_base: str,
    creation_id: str,
    token: str,
    *,
    poll_interval_seconds: float = CONTAINER_POLL_INTERVAL_SECONDS,
    max_poll_attempts: int = CONTAINER_MAX_POLL_ATTEMPTS,
) -> tuple[str, str]:
    last_code = ""
    last_detail = ""
    for idx in range(max(1, max_poll_attempts)):
        info = _check_meta_container_status(graph_base, creation_id, token)
        last_code = info["status_code"]
        last_detail = info["status"]
        if last_code in ("FINISHED", "PUBLISHED", "ERROR", "EXPIRED"):
            return last_code, last_detail
        if idx < max_poll_attempts - 1 and poll_interval_seconds > 0:
            time.sleep(poll_interval_seconds)
    return last_code or "IN_PROGRESS", last_detail


def publish_organic_post_to_instagram(
    post: OrganicContentPost,
    *,
    dry_run_override: bool | None = None,
    poll_interval_seconds: float = CONTAINER_POLL_INTERVAL_SECONDS,
    max_poll_attempts: int = CONTAINER_MAX_POLL_ATTEMPTS,
) -> dict[str, Any]:
    """Publish or dry-run validate an independent OrganicContentPost (image, carousel, or reel).

    - NEVER marks a simulated/dry-run execution as 'published'.
    - Runs media URL accessibility, live token, and quota preflight before live container creation.
    - Supports Meta CAROUSEL (child containers with is_carousel_item=true), JPEG feed image, and MP4 Reel.
    """
    if post.status == OrganicContentPost.Status.PUBLISHED and post.platform_post_id:
        return {
            "ok": True,
            "already_published": True,
            "dry_run": False,
            "platform_post_id": post.platform_post_id,
            "published_url": post.published_url,
        }

    live_ok, live_reason = _is_organic_live_allowed(post)
    effective_dry_run = True if dry_run_override is True else (not live_ok if dry_run_override is None else (dry_run_override or not live_ok))

    caption = _compose_organic_caption(post)
    conn = (
        SocialAccountConnection.objects.filter(
            workspace=post.workspace,
            provider=SocialAccountConnection.Provider.INSTAGRAM,
        )
        .order_by("-is_selected", "-updated_at")
        .first()
    )
    if not conn:
        return {"ok": False, "dry_run": effective_dry_run, "error": "No Instagram account connected."}
    if not post.quality_passed:
        return {
            "ok": False,
            "dry_run": effective_dry_run,
            "error": f"Quality gate failed: {'; '.join(post.quality_errors or ['missing validation'])}",
        }

    raw_urls = [str(u).strip() for u in (post.media_urls or []) if str(u).strip()]
    if not raw_urls:
        return {"ok": False, "dry_run": effective_dry_run, "error": "No rendered media URLs attached to post."}

    normalized_urls = (
        raw_urls
        if post.content_format == OrganicContentPost.Format.REEL
        else [normalize_instagram_image_url(u) for u in raw_urls]
    )

    if effective_dry_run:
        url_checks = [
            _validate_public_cloudinary_https_url(u, require_cloudinary=False)
            for u in normalized_urls
        ]
        flat_errors = [err for grp in url_checks for err in grp]
        if post.content_format == OrganicContentPost.Format.CAROUSEL and not (2 <= len(normalized_urls) <= 10):
            flat_errors.append(f"Instagram carousel requires 2-10 slides (got {len(normalized_urls)}).")
        diag = {
            "mode": "dry_run",
            "live_allowed": live_ok,
            "live_gate_reason": live_reason,
            "normalized_urls": normalized_urls,
            "url_errors": flat_errors,
            "checked_at": timezone.now().isoformat(),
        }
        _merge_organic_diagnostics(post, diag)
        if not flat_errors:
            post.status = OrganicContentPost.Status.PREVIEW if post.status == OrganicContentPost.Status.DRAFT else post.status
        post.save(update_fields=["diagnostics", "status", "updated_at"])
        return {
            "ok": len(flat_errors) == 0,
            "dry_run": True,
            "simulated": True,
            "published_to_meta": False,
            "live_allowed": live_ok,
            "live_gate_reason": live_reason,
            "normalized_urls": normalized_urls,
            "errors": flat_errors,
            "caption_preview": caption[:240],
        }

    # --- LIVE PUBLISHING BOUNDARY ---
    preflight = validate_meta_token_live(conn)
    if not preflight.get("ok"):
        err = preflight.get("error") or "Instagram token/quota preflight failed."
        post.last_error = sanitize_error_message(err, max_length=400)
        _merge_organic_diagnostics(post, {"preflight": preflight, "recorded_at": timezone.now().isoformat()})
        post.status = OrganicContentPost.Status.FAILED
        post.save(update_fields=["last_error", "diagnostics", "status", "updated_at"])
        return {"ok": False, "dry_run": False, "error": post.last_error, "diagnostics": post.diagnostics}

    expected_kind = "reel" if post.content_format == OrganicContentPost.Format.REEL else "image"
    for u in normalized_urls:
        acc = check_media_url_accessibility(u, expected_kind=expected_kind)
        if not acc.get("ok"):
            err = acc.get("error") or "Media URL inaccessible to Meta."
            post.last_error = sanitize_error_message(err, max_length=400)
            _merge_organic_diagnostics(post, {"media_check": acc, "recorded_at": timezone.now().isoformat()})
            post.status = OrganicContentPost.Status.FAILED
            post.save(update_fields=["last_error", "diagnostics", "status", "updated_at"])
            return {"ok": False, "dry_run": False, "error": post.last_error, "diagnostics": post.diagnostics}

    token = conn.get_access_token()
    graph_base = _get_meta_graph_base()
    account_base = f"{graph_base}/{conn.external_account_id}"
    post.status = OrganicContentPost.Status.PUBLISHING
    post.save(update_fields=["status", "updated_at"])

    creation_id = (post.meta_creation_id or "").strip()
    child_ids = list(post.meta_child_ids or [])

    try:
        if not creation_id:
            if post.content_format == OrganicContentPost.Format.CAROUSEL:
                if not (2 <= len(normalized_urls) <= 10):
                    raise ValueError(f"Carousel requires 2-10 JPEG slides (got {len(normalized_urls)}).")
                if not child_ids:
                    for idx, slide_url in enumerate(normalized_urls):
                        c_resp = requests.post(
                            f"{account_base}/media",
                            data={"image_url": slide_url, "is_carousel_item": "true", "access_token": token},
                            timeout=45,
                        )
                        if c_resp.status_code >= 400:
                            diag = parse_meta_error_response(c_resp, f"carousel_child_{idx}", access_token=token)
                            raise MetaGraphError(f"carousel_child_{idx}", diag)
                        cid = str((c_resp.json() or {}).get("id") or "").strip()
                        if not cid:
                            raise ValueError(f"Carousel child {idx} returned empty creation_id.")
                        child_ids.append(cid)
                    post.meta_child_ids = child_ids
                    post.save(update_fields=["meta_child_ids", "updated_at"])
                p_resp = requests.post(
                    f"{account_base}/media",
                    data={
                        "media_type": "CAROUSEL",
                        "children": ",".join(child_ids),
                        "caption": caption,
                        "access_token": token,
                    },
                    timeout=45,
                )
            elif post.content_format == OrganicContentPost.Format.REEL:
                p_resp = requests.post(
                    f"{account_base}/media",
                    data={
                        "media_type": "REELS",
                        "video_url": normalized_urls[0],
                        "caption": caption,
                        "share_to_feed": "true",
                        "access_token": token,
                    },
                    timeout=45,
                )
            else:
                p_resp = requests.post(
                    f"{account_base}/media",
                    data={"image_url": normalized_urls[0], "caption": caption, "access_token": token},
                    timeout=45,
                )

            if p_resp.status_code >= 400:
                diag = parse_meta_error_response(p_resp, "create_container", access_token=token)
                diag.update(classify_meta_error(diag))
                raise MetaGraphError("create_container", diag)
            creation_id = str((p_resp.json() or {}).get("id") or "").strip()
            if not creation_id:
                raise ValueError("Meta container creation returned empty creation_id.")
            post.meta_creation_id = creation_id
            post.meta_container_status = "CREATED"
            post.save(update_fields=["meta_creation_id", "meta_container_status", "updated_at"])

        sc, detail = _poll_container_until_ready(
            graph_base,
            creation_id,
            token,
            poll_interval_seconds=poll_interval_seconds,
            max_poll_attempts=max_poll_attempts,
        )
        post.meta_container_status = sc
        post.save(update_fields=["meta_container_status", "updated_at"])

        if sc in ("ERROR", "EXPIRED"):
            post.status = OrganicContentPost.Status.FAILED
            post.last_error = sanitize_error_message(f"Container {creation_id} returned {sc}: {detail}", max_length=400)
            post.save(update_fields=["status", "last_error", "updated_at"])
            return {"ok": False, "dry_run": False, "error": post.last_error}

        if sc == "PUBLISHED":
            rec = reconcile_uncertain_meta_publish(conn, creation_id, caption, published_after=post.created_at)
            if rec.get("published") and rec.get("platform_post_id"):
                post.status = OrganicContentPost.Status.PUBLISHED
                post.platform_post_id = rec["platform_post_id"]
                post.published_url = rec.get("published_url", "")
                post.published_at = timezone.now()
                post.last_error = ""
                post.save(update_fields=["status", "platform_post_id", "published_url", "published_at", "last_error", "updated_at"])
                return {
                    "ok": True,
                    "dry_run": False,
                    "reconciled": True,
                    "platform_post_id": post.platform_post_id,
                    "published_url": post.published_url,
                }
            post.status = OrganicContentPost.Status.RECONCILING
            post.save(update_fields=["status", "updated_at"])
            return {"ok": False, "dry_run": False, "reconciling": True, "error": "Container already PUBLISHED; awaiting reconciliation."}

        if sc != "FINISHED":
            post.status = OrganicContentPost.Status.READY
            post.last_error = f"Container still processing ({sc}); will retry automatically."
            post.save(update_fields=["status", "last_error", "updated_at"])
            return {"ok": False, "dry_run": False, "deferred": True, "container_status": sc, "error": post.last_error}

        pub_resp = requests.post(
            f"{account_base}/media_publish",
            data={"creation_id": creation_id, "access_token": token},
            timeout=45,
        )
        if pub_resp.status_code >= 400:
            diag = parse_meta_error_response(pub_resp, "media_publish", access_token=token)
            cls = classify_meta_error(diag)
            diag.update(cls)
            if cls["category"] == "container_not_ready":
                post.status = OrganicContentPost.Status.READY
                post.last_error = format_meta_diagnostic_summary(diag)
                _merge_organic_diagnostics(post, {"meta_error": diag})
                post.save(update_fields=["status", "last_error", "diagnostics", "updated_at"])
                return {"ok": False, "dry_run": False, "deferred": True, "error": post.last_error, "diagnostics": diag}
            post.status = OrganicContentPost.Status.RECONCILING
            post.last_error = format_meta_diagnostic_summary(diag)
            _merge_organic_diagnostics(post, {"meta_error": diag})
            post.save(update_fields=["status", "last_error", "diagnostics", "updated_at"])
            return {"ok": False, "dry_run": False, "reconciling": True, "error": post.last_error, "diagnostics": diag}

        platform_post_id = str((pub_resp.json() or {}).get("id") or "").strip()
        if not platform_post_id:
            post.status = OrganicContentPost.Status.RECONCILING
            post.last_error = "Meta media_publish returned empty post id."
            post.save(update_fields=["status", "last_error", "updated_at"])
            return {"ok": False, "dry_run": False, "reconciling": True, "error": post.last_error}

        permalink = ""
        try:
            meta_resp = requests.get(
                f"{graph_base}/{platform_post_id}",
                params={"fields": "permalink", "access_token": token},
                timeout=20,
            )
            if meta_resp.status_code == 200:
                permalink = str((meta_resp.json() or {}).get("permalink") or "").strip()
        except Exception:
            permalink = ""

        post.status = OrganicContentPost.Status.PUBLISHED
        post.is_dry_run = False
        post.platform_post_id = platform_post_id
        post.published_url = permalink
        post.published_at = timezone.now()
        post.last_error = ""
        _merge_organic_diagnostics(
            post,
            {"creation_id": creation_id, "container_status": sc, "published_at": post.published_at.isoformat()},
        )
        post.save(
            update_fields=[
                "status",
                "is_dry_run",
                "platform_post_id",
                "published_url",
                "published_at",
                "last_error",
                "diagnostics",
                "updated_at",
            ]
        )
        return {
            "ok": True,
            "dry_run": False,
            "platform_post_id": platform_post_id,
            "published_url": permalink,
        }
    except Exception as exc:
        safe = sanitize_error_message(str(exc), max_length=400)
        post.status = OrganicContentPost.Status.FAILED
        post.retry_count = int(post.retry_count or 0) + 1
        post.last_error = safe
        if isinstance(exc, MetaGraphError):
            _merge_organic_diagnostics(post, {"meta_error": exc.diagnostics})
        post.save(update_fields=["status", "retry_count", "last_error", "diagnostics", "updated_at"])
        return {"ok": False, "dry_run": False, "error": safe}


def fetch_organic_post_insights(post: OrganicContentPost, *, timeout: int = 20) -> dict[str, Any]:
    """Fetch real Instagram insights for a published OrganicContentPost. Returns None fields if unavailable."""
    if not post.platform_post_id or post.is_dry_run:
        return {"ok": False, "error": "Post is not live-published."}
    conn = (
        SocialAccountConnection.objects.filter(
            workspace=post.workspace,
            provider=SocialAccountConnection.Provider.INSTAGRAM,
        )
        .order_by("-is_selected", "-updated_at")
        .first()
    )
    if not conn:
        return {"ok": False, "error": "No Instagram account connected."}
    token = conn.get_access_token()
    if not token:
        return {"ok": False, "error": "Missing access token."}

    graph_base = _get_meta_graph_base()
    metrics: dict[str, int | None] = {
        "impressions": None,
        "reach": None,
        "likes": None,
        "comments": None,
        "saves": None,
        "shares": None,
    }
    try:
        m_resp = requests.get(
            f"{graph_base}/{post.platform_post_id}",
            params={"fields": "like_count,comments_count", "access_token": token},
            timeout=timeout,
        )
        if m_resp.status_code == 200:
            body = m_resp.json() or {}
            if isinstance(body.get("like_count"), int):
                metrics["likes"] = body["like_count"]
            if isinstance(body.get("comments_count"), int):
                metrics["comments"] = body["comments_count"]

        i_resp = requests.get(
            f"{graph_base}/{post.platform_post_id}/insights",
            params={"metric": "reach,saved,shares,views", "access_token": token},
            timeout=timeout,
        )
        if i_resp.status_code == 200:
            for entry in (i_resp.json() or {}).get("data") or []:
                name = str(entry.get("name") or "")
                vals = entry.get("values") or []
                v = vals[0].get("value") if vals and isinstance(vals[0], dict) else None
                if not isinstance(v, int):
                    continue
                if name == "reach":
                    metrics["reach"] = v
                elif name == "saved":
                    metrics["saves"] = v
                elif name == "shares":
                    metrics["shares"] = v
                elif name == "views":
                    metrics["impressions"] = v
    except Exception as exc:
        return {"ok": False, "error": sanitize_error_message(str(exc))}

    for field, val in metrics.items():
        if val is not None:
            setattr(post, field, val)
    post.metrics_updated_at = timezone.now()
    post.save(update_fields=["impressions", "reach", "likes", "comments", "saves", "shares", "metrics_updated_at", "updated_at"])
    return {"ok": True, "metrics": metrics, "updated_at": post.metrics_updated_at.isoformat()}

