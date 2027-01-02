"""Strict Free Mode enforcement, ₹0 budget guardrails, and free-tier quota monitoring.

Invariants:
- Default monthly paid API budget is ₹0 (`MONTHLY_PAID_API_BUDGET_INR = 0`).
- Paid AI video generation is disabled by default (`ALLOW_PAID_AI_VIDEO = False`);
  all video animations execute via free FFmpeg pipelines.
- Gemini uses free-tier text generation (`GEMINI_DEFAULT_MODEL = gemini-helium` by default).
- Never activates billing or purchases subscriptions.
- Monitors GitHub Actions minutes, Cloudinary storage/uploads, and Gemini daily text requests,
  automatically pausing generation before free quotas are exceeded.
- Zero new database migrations (persists workspace preferences inside `BrandKit.social_links`).
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import connection
from django.utils import timezone

from apps.accounts.models import AuditLog, BrandKit, Workspace
from apps.analytics.models import Notification
from apps.analytics.services import send_workspace_telegram_message
from apps.content.models import ContentDraft, MediaAsset
from apps.core.security import sanitize_error_message
from .models import AutomationJob, ProviderRateLimitState

IST = ZoneInfo("Asia/Kolkata")

PAID_VIDEO_MODEL_PREFIXES = (
    "veo",
    "gemini-omni",
    "sora",
    "runway",
    "kling",
    "luma",
    "pika",
    "minimax",
    "hailuo",
)

DEFAULT_FREE_MODE_CONFIG: dict[str, Any] = {
    "strict_free_mode": True,
    "monthly_paid_api_budget_inr": 0,
    "allow_paid_ai_video": False,
    "allow_paid_integrations": False,
    "auto_pause_before_quota": True,
    "pause_at_pct": 85,
}


def _ist_now(ref: datetime | None = None) -> datetime:
    return (ref or timezone.now()).astimezone(IST)


def is_paid_ai_video_model(model_name: str | None) -> bool:
    cleaned = (model_name or "").strip().lower()
    if not cleaned:
        return False
    return any(cleaned.startswith(prefix) or prefix in cleaned for prefix in PAID_VIDEO_MODEL_PREFIXES)


def get_server_free_mode_policy() -> dict[str, Any]:
    strict_free = bool(getattr(settings, "STRICT_FREE_MODE", True))
    budget_inr = max(0, int(getattr(settings, "MONTHLY_PAID_API_BUDGET_INR", 0) or 0))
    allow_paid_video = bool(getattr(settings, "ALLOW_PAID_AI_VIDEO", False)) and not strict_free and budget_inr > 0
    allow_paid_integrations = (
        bool(getattr(settings, "ALLOW_PAID_INTEGRATIONS", False)) and not strict_free and budget_inr > 0
    )
    return {
        "strict_free_mode": strict_free,
        "monthly_paid_api_budget_inr": budget_inr,
        "allow_paid_ai_video": allow_paid_video,
        "allow_paid_integrations": allow_paid_integrations,
        "billing_enabled": False,
        "paid_subscriptions_enabled": False,
        "video_animation_engine": "ffmpeg",
        "gemini_text_model": getattr(settings, "GEMINI_DEFAULT_MODEL", "gemini-helium") or "gemini-helium",
        "gh_actions_monthly_minutes_limit": max(
            60, int(getattr(settings, "FREE_GH_ACTIONS_MONTHLY_MINUTES_LIMIT", 2000) or 2000)
        ),
        "cloudinary_storage_mb_limit": max(
            100, int(getattr(settings, "FREE_CLOUDINARY_STORAGE_MB_LIMIT", 5000) or 5000)
        ),
        "cloudinary_monthly_uploads_limit": max(
            20, int(getattr(settings, "FREE_CLOUDINARY_MONTHLY_UPLOADS_LIMIT", 1000) or 1000)
        ),
        "gemini_daily_request_limit": max(
            10, int(getattr(settings, "FREE_GEMINI_DAILY_REQUEST_LIMIT", 100) or 100)
        ),
        "default_pause_at_pct": max(
            50, min(98, int(getattr(settings, "FREE_QUOTA_PAUSE_PCT", 85) or 85))
        ),
    }


def get_workspace_free_mode_config(workspace: Workspace | None) -> dict[str, Any]:
    """Read workspace Strict Free Mode settings safely without requiring migrations."""
    server = get_server_free_mode_policy()
    merged: dict[str, Any] = {
        "strict_free_mode": server["strict_free_mode"],
        "monthly_paid_api_budget_inr": server["monthly_paid_api_budget_inr"],
        "allow_paid_ai_video": False,
        "allow_paid_integrations": False,
        "auto_pause_before_quota": True,
        "pause_at_pct": server["default_pause_at_pct"],
    }
    if not workspace:
        return merged

    brand = BrandKit.objects.filter(workspace=workspace).first()
    if brand and isinstance(brand.social_links, dict):
        saved = brand.social_links.get("free_mode_config")
        if isinstance(saved, dict):
            if isinstance(saved.get("strict_free_mode"), bool):
                # Server STRICT_FREE_MODE=True cannot be weakened from workspace UI.
                merged["strict_free_mode"] = True if server["strict_free_mode"] else saved["strict_free_mode"]
            if isinstance(saved.get("auto_pause_before_quota"), bool):
                merged["auto_pause_before_quota"] = saved["auto_pause_before_quota"]
            pause_pct = saved.get("pause_at_pct")
            if isinstance(pause_pct, (int, float)) and 50 <= int(pause_pct) <= 95:
                merged["pause_at_pct"] = int(pause_pct)
            budget = saved.get("monthly_paid_api_budget_inr")
            if isinstance(budget, (int, float)) and not server["strict_free_mode"]:
                merged["monthly_paid_api_budget_inr"] = max(
                    0, min(server["monthly_paid_api_budget_inr"], int(budget))
                )
            if (
                isinstance(saved.get("allow_paid_integrations"), bool)
                and server["allow_paid_integrations"]
                and merged["monthly_paid_api_budget_inr"] > 0
            ):
                merged["allow_paid_integrations"] = saved["allow_paid_integrations"]

    if server["strict_free_mode"] or merged["monthly_paid_api_budget_inr"] == 0:
        merged["strict_free_mode"] = True
        merged["monthly_paid_api_budget_inr"] = 0
        merged["allow_paid_ai_video"] = False
        merged["allow_paid_integrations"] = False

    return merged


def save_workspace_free_mode_config(workspace: Workspace, incoming: dict[str, Any]) -> dict[str, Any]:
    """Persist safe workspace free-mode quota guard settings in BrandKit.social_links."""
    server = get_server_free_mode_policy()
    current = get_workspace_free_mode_config(workspace)

    if isinstance(incoming.get("auto_pause_before_quota"), bool):
        current["auto_pause_before_quota"] = incoming["auto_pause_before_quota"]

    if "pause_at_pct" in incoming:
        try:
            pct = int(incoming["pause_at_pct"])
            current["pause_at_pct"] = max(50, min(95, pct))
        except (TypeError, ValueError):
            pass

    # Never allow activating billing, paid AI video, or raising paid budget when server is Strict Free Mode
    if not server["strict_free_mode"] and server["monthly_paid_api_budget_inr"] > 0:
        if isinstance(incoming.get("strict_free_mode"), bool):
            current["strict_free_mode"] = incoming["strict_free_mode"]
        if "monthly_paid_api_budget_inr" in incoming:
            try:
                current["monthly_paid_api_budget_inr"] = max(
                    0, min(server["monthly_paid_api_budget_inr"], int(incoming["monthly_paid_api_budget_inr"]))
                )
            except (TypeError, ValueError):
                pass
        if isinstance(incoming.get("allow_paid_integrations"), bool) and server["allow_paid_integrations"]:
            current["allow_paid_integrations"] = bool(
                incoming["allow_paid_integrations"]
                and not current["strict_free_mode"]
                and current["monthly_paid_api_budget_inr"] > 0
            )
    else:
        current["strict_free_mode"] = True
        current["monthly_paid_api_budget_inr"] = 0
        current["allow_paid_ai_video"] = False
        current["allow_paid_integrations"] = False

    brand, _ = BrandKit.objects.get_or_create(
        workspace=workspace,
        defaults={"store_name": workspace.name},
    )
    social = dict(brand.social_links) if isinstance(brand.social_links, dict) else {}
    social["free_mode_config"] = current
    brand.social_links = social
    brand.save(update_fields=["social_links", "updated_at"])
    return get_workspace_free_mode_config(workspace)


def validate_ai_model_for_free_mode(model_name: str | None, *, workspace: Workspace | None = None) -> str:
    """Enforce Gemini free-tier text generation and block paid AI video models."""
    server = get_server_free_mode_policy()
    ws_cfg = get_workspace_free_mode_config(workspace) if workspace else server
    chosen = (model_name or server["gemini_text_model"] or "gemini-helium").strip()

    if is_paid_ai_video_model(chosen):
        raise PermissionError(
            f"Paid AI video model '{chosen}' is blocked in Strict Free Mode (₹0 budget). "
            "Use free FFmpeg animation styles for Reels."
        )
    if (ws_cfg.get("strict_free_mode", True) or ws_cfg.get("monthly_paid_api_budget_inr", 0) == 0) and (
        "pro" in chosen.lower() or "ultra" in chosen.lower()
    ):
        # Fall back cleanly or reject explicit paid model names in Strict Free Mode
        raise PermissionError(
            f"Paid Gemini tier '{chosen}' is disabled in Strict Free Mode (₹0 budget). "
            f"Use free-tier '{server['gemini_text_model']}'."
        )
    return chosen


def _estimate_job_minutes(job: AutomationJob) -> float:
    payload = job.payload if isinstance(job.payload, dict) else {}
    exec_sec = payload.get("execution_seconds")
    if isinstance(exec_sec, (int, float)) and exec_sec > 0:
        # Include ~1.2 min runner checkout + font/pip setup overhead
        return round(float(exec_sec) / 60.0 + 1.2, 2)
    if job.job_type == AutomationJob.JobType.RENDER_VIDEO:
        return 4.5
    if job.job_type == AutomationJob.JobType.RENDER_IMAGE:
        return 2.5
    return 1.5


def _probe_cloudinary_usage_if_requested() -> dict[str, Any] | None:
    if not (
        (getattr(settings, "CLOUDINARY_CLOUD_NAME", "") or "").strip()
        and (getattr(settings, "CLOUDINARY_API_KEY", "") or "").strip()
        and (getattr(settings, "CLOUDINARY_API_SECRET", "") or "").strip()
    ):
        return None
    try:
        import cloudinary  # type: ignore
        import cloudinary.api  # type: ignore

        cloudinary.config(
            cloud_name=settings.CLOUDINARY_CLOUD_NAME,
            api_key=settings.CLOUDINARY_API_KEY,
            api_secret=settings.CLOUDINARY_API_SECRET,
            secure=True,
        )
        raw = cloudinary.api.usage(timeout=8)
        credits = raw.get("credits") if isinstance(raw.get("credits"), dict) else {}
        storage = raw.get("storage") if isinstance(raw.get("storage"), dict) else {}
        bandwidth = raw.get("bandwidth") if isinstance(raw.get("bandwidth"), dict) else {}
        return {
            "plan": raw.get("plan") or "Free",
            "credits_used_pct": float(credits.get("used_percent") or 0.0),
            "storage_used_mb": round(float(storage.get("usage") or 0) / (1024 * 1024), 2),
            "bandwidth_used_mb": round(float(bandwidth.get("usage") or 0) / (1024 * 1024), 2),
        }
    except Exception as exc:
        return {"error": sanitize_error_message(str(exc))}


def _get_neon_database_usage_stats() -> dict[str, Any]:
    """Read PostgreSQL database size when running on Neon/Postgres, with clean fallback on SQLite."""
    vendor = connection.vendor
    size_mb: float | None = None
    if vendor == "postgresql":
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_database_size(current_database())")
                row = cursor.fetchone()
                if row and row[0] is not None:
                    size_mb = round(float(row[0]) / (1024 * 1024), 2)
        except Exception:
            size_mb = None
    limit_mb = max(100, int(getattr(settings, "FREE_NEON_STORAGE_MB_LIMIT", 512) or 512))
    pct = round(min(100.0, (size_mb / limit_mb) * 100.0), 1) if size_mb is not None else 0.0
    return {
        "vendor": vendor,
        "storage_mb": size_mb,
        "limit_mb": limit_mb,
        "usage_pct": pct,
    }


def get_free_tier_usage_summary(
    workspace: Workspace | None = None,
    *,
    now_utc: datetime | None = None,
    include_live_probes: bool = False,
) -> dict[str, Any]:
    """Compute real IST monthly/daily usage across GitHub Actions, Cloudinary, and Gemini Free Tier."""
    now_ist = _ist_now(now_utc)
    month_start_ist = datetime.combine(now_ist.date().replace(day=1), time(0, 0), tzinfo=IST)
    day_start_ist = datetime.combine(now_ist.date(), time(0, 0), tzinfo=IST)

    server = get_server_free_mode_policy()
    ws_cfg = get_workspace_free_mode_config(workspace) if workspace else {
        "strict_free_mode": server["strict_free_mode"],
        "monthly_paid_api_budget_inr": server["monthly_paid_api_budget_inr"],
        "allow_paid_ai_video": False,
        "allow_paid_integrations": False,
        "auto_pause_before_quota": True,
        "pause_at_pct": server["default_pause_at_pct"],
    }
    pause_pct = int(ws_cfg["pause_at_pct"])
    auto_pause_enabled = bool(ws_cfg["auto_pause_before_quota"])

    # 1. GitHub Actions monthly compute estimate (platform-wide free runner pool)
    gha_jobs = list(
        AutomationJob.objects.filter(
            job_type__in=[
                AutomationJob.JobType.RENDER_IMAGE,
                AutomationJob.JobType.RENDER_VIDEO,
                AutomationJob.JobType.SYNC_PRODUCTS,
                AutomationJob.JobType.VERIFY_PRICES,
                AutomationJob.JobType.DISCOVER_OFFERS,
            ],
            created_at__gte=month_start_ist,
            status__in=[AutomationJob.Status.RUNNING, AutomationJob.Status.COMPLETED],
        ).only("id", "workspace_id", "job_type", "payload", "status")
    )
    gha_minutes_used = round(sum(_estimate_job_minutes(j) for j in gha_jobs), 1)
    gha_ws_runs = sum(1 for j in gha_jobs if workspace and str(j.workspace_id) == str(workspace.id))
    gha_limit = int(server["gh_actions_monthly_minutes_limit"])
    gha_pct = round(min(100.0, (gha_minutes_used / gha_limit) * 100.0), 1) if gha_limit else 0.0
    gha_paused = auto_pause_enabled and gha_pct >= pause_pct

    # 2. Cloudinary monthly uploads + active storage footprint
    all_assets = list(
        MediaAsset.objects.all().only("id", "workspace_id", "asset_type", "codec_info", "created_at")
    )
    monthly_uploads = 0
    total_bytes = 0
    ws_assets_count = 0
    for asset in all_assets:
        if asset.created_at and asset.created_at.astimezone(IST) >= month_start_ist:
            monthly_uploads += 1
        if workspace and str(asset.workspace_id) == str(workspace.id):
            ws_assets_count += 1
        ci = asset.codec_info if isinstance(asset.codec_info, dict) else {}
        raw_bytes = ci.get("bytes")
        if isinstance(raw_bytes, (int, float)) and raw_bytes > 0:
            total_bytes += int(raw_bytes)
        else:
            # Conservative fallback estimate when byte size wasn't captured
            if asset.asset_type == MediaAsset.AssetType.VIDEO:
                total_bytes += 1_500_000
            elif asset.asset_type == MediaAsset.AssetType.IMAGE:
                total_bytes += 250_000
            else:
                total_bytes += 150_000

    storage_mb = round(total_bytes / (1024 * 1024), 2)
    storage_limit_mb = int(server["cloudinary_storage_mb_limit"])
    uploads_limit = int(server["cloudinary_monthly_uploads_limit"])
    storage_pct = round(min(100.0, (storage_mb / storage_limit_mb) * 100.0), 1) if storage_limit_mb else 0.0
    uploads_pct = round(min(100.0, (monthly_uploads / uploads_limit) * 100.0), 1) if uploads_limit else 0.0
    cloudinary_pct = max(storage_pct, uploads_pct)

    live_cld = _probe_cloudinary_usage_if_requested() if include_live_probes else None
    if live_cld and isinstance(live_cld.get("credits_used_pct"), (int, float)):
        cloudinary_pct = max(cloudinary_pct, round(float(live_cld["credits_used_pct"]), 1))

    cloudinary_paused = auto_pause_enabled and cloudinary_pct >= pause_pct

    # 3. Gemini Free-Tier Daily Text Requests (IST day)
    gemini_daily_limit = int(server["gemini_daily_request_limit"])
    gemini_today_qs = ContentDraft.objects.filter(created_at__gte=day_start_ist).exclude(
        model_used__icontains="manual"
    )
    gemini_calls_today = gemini_today_qs.count()
    gemini_pct = (
        round(min(100.0, (gemini_calls_today / gemini_daily_limit) * 100.0), 1)
        if gemini_daily_limit
        else 0.0
    )
    gemini_paused = auto_pause_enabled and gemini_pct >= pause_pct

    paused_resources: list[str] = []
    pause_reasons: list[str] = []
    if gha_paused:
        paused_resources.append("github_actions")
        pause_reasons.append(
            f"GitHub Actions free-tier usage reached {gha_pct}% ({gha_minutes_used}/{gha_limit} min, pause threshold {pause_pct}%)."
        )
    if cloudinary_paused:
        paused_resources.append("cloudinary")
        pause_reasons.append(
            f"Cloudinary free-tier usage reached {cloudinary_pct}% ({storage_mb} MB / {monthly_uploads} monthly uploads, pause threshold {pause_pct}%)."
        )
    if gemini_paused:
        paused_resources.append("gemini")
        pause_reasons.append(
            f"Gemini free-tier daily text usage reached {gemini_pct}% ({gemini_calls_today}/{gemini_daily_limit} today IST, pause threshold {pause_pct}%)."
        )

    # 4. Neon database footprint & external provider rate-limit telemetry
    neon_stats = _get_neon_database_usage_stats()
    ref_utc = now_utc or timezone.now()
    grouped_rates: dict[str, list[ProviderRateLimitState]] = {}
    for st in ProviderRateLimitState.objects.all():
        grouped_rates.setdefault(st.provider, []).append(st)

    provider_states: dict[str, dict[str, Any]] = {}
    for prov_name, rows in grouped_rates.items():
        active_cd = [r.cooldown_expires_at for r in rows if r.cooldown_expires_at and r.cooldown_expires_at > ref_utc]
        latest_cd = max(active_cd, default=None)
        calls_today = sum(
            max(1, int((r.diagnostics or {}).get("calls_today") or 0))
            if (r.last_request_at and r.last_request_at.astimezone(IST).date() == now_ist.date())
            else 0
            for r in rows
        )
        max_failures = max((int(r.consecutive_failures or 0) for r in rows), default=0)
        provider_states[prov_name] = {
            "calls_today": calls_today,
            "consecutive_errors": max_failures,
            "cooling_down": bool(active_cd),
            "cooldown_until": latest_cd.astimezone(IST).isoformat() if latest_cd else None,
        }
    next_daily_reset_ist = datetime.combine(now_ist.date() + timedelta(days=1), time(0, 0), tzinfo=IST)
    next_month_year = now_ist.year + (1 if now_ist.month == 12 else 0)
    next_month_num = 1 if now_ist.month == 12 else now_ist.month + 1
    next_monthly_reset_ist = datetime(next_month_year, next_month_num, 1, 0, 0, tzinfo=IST)

    return {
        "checked_at_ist": now_ist.isoformat(),
        "month_ist": month_start_ist.strftime("%Y-%m"),
        "next_daily_reset_ist": next_daily_reset_ist.isoformat(),
        "next_monthly_reset_ist": next_monthly_reset_ist.isoformat(),
        "policy": {
            "strict_free_mode": ws_cfg["strict_free_mode"],
            "monthly_paid_api_budget_inr": ws_cfg["monthly_paid_api_budget_inr"],
            "allow_paid_ai_video": False,
            "allow_paid_integrations": ws_cfg["allow_paid_integrations"],
            "billing_enabled": False,
            "paid_subscriptions_enabled": False,
            "video_animation_engine": "ffmpeg",
            "gemini_text_model": server["gemini_text_model"],
            "auto_pause_before_quota": auto_pause_enabled,
            "pause_at_pct": pause_pct,
        },
        "generation_paused": bool(paused_resources),
        "paused_resources": paused_resources,
        "pause_reasons": pause_reasons,
        "provider_rate_limits": provider_states,
        "quotas": {
            "github_actions": {
                "label": "GitHub Actions (Free Runner Minutes / mo)",
                "used": gha_minutes_used,
                "limit": gha_limit,
                "unit": "minutes",
                "runs_this_month": len(gha_jobs),
                "workspace_runs_this_month": gha_ws_runs,
                "usage_pct": gha_pct,
                "pause_at_pct": pause_pct,
                "paused": gha_paused,
            },
            "cloudinary": {
                "label": "Cloudinary (Free Media Storage & Monthly Uploads)",
                "storage_mb": storage_mb,
                "storage_limit_mb": storage_limit_mb,
                "monthly_uploads": monthly_uploads,
                "monthly_uploads_limit": uploads_limit,
                "workspace_assets": ws_assets_count,
                "bandwidth_used_mb": live_cld.get("bandwidth_used_mb") if isinstance(live_cld, dict) else None,
                "usage_pct": cloudinary_pct,
                "pause_at_pct": pause_pct,
                "paused": cloudinary_paused,
                "live_api": live_cld,
            },
            "gemini_free_tier": {
                "label": "Gemini Free-Tier Text API (Daily IST)",
                "used": gemini_calls_today,
                "limit": gemini_daily_limit,
                "unit": "requests_today",
                "model": server["gemini_text_model"],
                "usage_pct": gemini_pct,
                "pause_at_pct": pause_pct,
                "paused": gemini_paused,
            },
            "neon_database": {
                "label": "Neon PostgreSQL Free Storage",
                **neon_stats,
            },
        },
    }


def _record_quota_pause_alert_once(workspace: Workspace, resource_key: str, reason: str) -> None:
    """Create at most one daily notification/audit alert per paused free-tier resource."""
    now_ist = _ist_now()
    day_start = datetime.combine(now_ist.date(), time(0, 0), tzinfo=IST)
    marker = f"[{resource_key}]"
    already = Notification.objects.filter(
        workspace=workspace,
        event_type="free_tier.quota_paused",
        created_at__gte=day_start,
        title__icontains=marker,
    ).exists()
    if already:
        return

    delivered = False
    try:
        delivered = bool(
            send_workspace_telegram_message(
                workspace,
                f"Strict Free Mode Auto-Pause {marker}\n{reason}\nNo paid APIs or billing were activated.",
            )
        )
    except Exception:
        delivered = False

    Notification.objects.create(
        workspace=workspace,
        event_type="free_tier.quota_paused",
        severity=Notification.Severity.WARNING,
        title=f"Generation auto-paused before free quota limit {marker}",
        message=reason,
        delivered_telegram=delivered,
    )
    AuditLog.objects.create(
        workspace=workspace,
        actor=None,
        action="automation.free_tier.paused",
        resource_type="Workspace",
        resource_id=str(workspace.id),
        summary=reason[:240],
        metadata={"resource": resource_key, "date_ist": now_ist.date().isoformat()},
    )


def check_free_tier_quota_for_generation(
    workspace: Workspace | None,
    *,
    resource_scope: str = "all",
    record_alert: bool = True,
) -> dict[str, Any]:
    """Check whether automated generation/rendering may proceed safely within free quotas."""
    summary = get_free_tier_usage_summary(workspace)
    quotas = summary["quotas"]

    scope_map = {
        "render": ("github_actions", "cloudinary"),
        "gemini": ("gemini_free_tier",),
        "campaign": ("github_actions", "cloudinary", "gemini_free_tier"),
        "all": ("github_actions", "cloudinary", "gemini_free_tier"),
    }
    checked_keys = scope_map.get(resource_scope, scope_map["all"])

    blocked_keys: list[str] = []
    reasons: list[str] = []
    for key in checked_keys:
        entry = quotas.get(key) or {}
        if entry.get("paused"):
            blocked_keys.append(key)
            if key == "github_actions":
                reasons.append(
                    f"Paused before GitHub Actions free quota ({entry['used']}/{entry['limit']} min, {entry['usage_pct']}%)."
                )
            elif key == "cloudinary":
                reasons.append(
                    f"Paused before Cloudinary free quota ({entry['storage_mb']} MB, {entry['monthly_uploads']} uploads, {entry['usage_pct']}%)."
                )
            elif key == "gemini_free_tier":
                reasons.append(
                    f"Paused before Gemini free-tier daily quota ({entry['used']}/{entry['limit']} requests today, {entry['usage_pct']}%)."
                )

    allowed = len(blocked_keys) == 0
    combined_reason = " ".join(reasons)
    if not allowed and workspace and record_alert:
        _record_quota_pause_alert_once(workspace, "+".join(blocked_keys), combined_reason)

    return {
        "allowed": allowed,
        "paused": not allowed,
        "paused_resources": blocked_keys,
        "reason": combined_reason,
        "status": summary,
    }


def check_connector_operation_free_mode(
    connector: Any,
    operation: str,
    workspace: Workspace | None = None,
) -> dict[str, Any]:
    """Gate affiliate API operations in Strict Free Mode without blocking documented free APIs.

    Policy:
    - Never weakens global STRICT_FREE_MODE or ₹0 budget protection.
    - Operations explicitly documented as "free" on a connector with pricing_tier="free_documented"
      are permitted even when STRICT_FREE_MODE=True.
    - Operations marked "unavailable" are rejected honestly with status="product_feed_unavailable".
    - Operations marked "paid" are blocked with status="paid_operation_blocked".
    - Connectors/operations with unknown/unverified pricing remain disabled_by_default (pricing_unverified)
      unless the server explicitly allows paid integrations with a non-zero budget.
    """
    free_cfg = get_workspace_free_mode_config(workspace)
    strict_free = bool(free_cfg.get("strict_free_mode", True))
    budget_inr = int(free_cfg.get("monthly_paid_api_budget_inr", 0) or 0)
    allow_paid = bool(free_cfg.get("allow_paid_integrations", False)) and not strict_free and budget_inr > 0

    pricing_tier = str(getattr(connector, "pricing_tier", "unknown") or "unknown")
    op_map = getattr(connector, "operation_pricing", None) or {}
    op_cost = str(op_map.get(operation, "free" if pricing_tier == "free_documented" else "unknown"))
    connector_name = str(getattr(connector, "name", None) or getattr(connector, "slug", "Integration"))

    if op_cost == "unavailable":
        return {
            "allowed": False,
            "status": "product_feed_unavailable",
            "detail_status": "product_feed_unavailable",
            "optional_disabled": False,
            "pricing_tier": pricing_tier,
            "free_operation_available": False,
            "reason": (
                f"{connector_name} does not offer '{operation}' through its official API."
            ),
        }

    if pricing_tier == "free_documented" and op_cost == "free":
        return {
            "allowed": True,
            "status": "free_operation_available",
            "detail_status": "free_operation_available",
            "optional_disabled": False,
            "pricing_tier": pricing_tier,
            "free_operation_available": True,
            "reason": (
                f"{connector_name} '{operation}' is documented as free for registered publishers "
                "and is permitted in Strict Free Mode (₹0 budget)."
            ),
        }

    if op_cost == "paid" or pricing_tier == "paid":
        if allow_paid:
            return {
                "allowed": True,
                "status": "paid_operation_allowed",
                "detail_status": "paid_operation_allowed",
                "optional_disabled": False,
                "pricing_tier": pricing_tier,
                "free_operation_available": False,
                "reason": f"{connector_name} paid operation permitted by server budget configuration.",
            }
        return {
            "allowed": False,
            "status": "paid_operation_blocked",
            "detail_status": "paid_operation_blocked",
            "optional_disabled": True,
            "pricing_tier": pricing_tier,
            "free_operation_available": False,
            "reason": (
                f"{connector_name} '{operation}' is a paid operation and is blocked in Strict Free Mode "
                "(₹0 budget). No credits or subscriptions were activated."
            ),
        }

    # Unknown or unverified pricing stays disabled by default in Strict Free Mode
    is_optional_paid = bool(getattr(connector, "is_optional_paid_integration", False))
    if (is_optional_paid or pricing_tier == "unknown") and not allow_paid:
        return {
            "allowed": False,
            "status": "disabled_by_default",
            "detail_status": "pricing_unverified",
            "optional_disabled": True,
            "pricing_tier": pricing_tier,
            "free_operation_available": False,
            "reason": (
                f"{connector_name} is an optional paid/API integration and remains disabled by default "
                "in Strict Free Mode (₹0 budget). Pricing is unverified as free; manual affiliate links and CSV import remain active."
            ),
        }

    return {
        "allowed": True,
        "status": "allowed",
        "detail_status": "allowed",
        "optional_disabled": False,
        "pricing_tier": pricing_tier,
        "free_operation_available": pricing_tier == "free_documented",
        "reason": f"{connector_name} '{operation}' permitted.",
    }

