"""V7 Platform Health Monitor (22 Subsystems), Safe Connection Tests & Authorized Media Library."""
from __future__ import annotations

from datetime import datetime, timedelta
import shutil
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import connection
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.accounts.models import AuditLog, BrandKit, Workspace
from apps.analytics.models import NotificationChannel
from apps.automation.autopilot_v6 import get_scheduler_heartbeat
from apps.automation.free_tier import (
    get_free_tier_usage_summary,
    get_server_free_mode_policy,
    get_workspace_free_mode_config,
)
from apps.automation.models import (
    AuthorizedMediaAsset,
    AutomationJob,
    OrganicContentConfig,
    OrganicContentPost,
    ProviderRateLimitState,
    PublishingSlot,
)
from apps.automation.organic_planner import (
    DESIGN_STYLES,
    ORGANIC_CATEGORIES,
    ORGANIC_TOPIC_LIBRARY,
    V3_CONTENT_FORMATS,
)
from apps.automation.queue import get_workspace_publishing_safeguards
from apps.core.security import sanitize_error_message
from apps.publishing.models import SocialAccountConnection

IST = ZoneInfo("Asia/Kolkata")
SCHEDULER_STALE_THRESHOLD = timedelta(minutes=75)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    try:
        return dt.astimezone(IST).isoformat()
    except Exception:
        return dt.isoformat()


def _sub(
    sid: str,
    name: str,
    category: str,
    status: str,
    *,
    last_run: datetime | None = None,
    next_run: datetime | None = None,
    last_error: str = "",
    root_cause: str = "",
    recovery_action: str = "",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": sid,
        "name": name,
        "category": category,
        "status": status,
        "last_run": _iso(last_run),
        "next_run": _iso(next_run),
        "last_error": sanitize_error_message(last_error, max_length=240) if last_error else "",
        "root_cause": root_cause,
        "recovery_action": recovery_action,
        "details": details or {},
    }


def _check_raqm_status() -> bool:
    try:
        from apps.media_pipeline.image_renderer import check_raqm_support

        return bool(check_raqm_support())
    except Exception:
        return False


def _inspect_scheduler_heartbeat(workspace: Workspace, now_utc: datetime) -> dict[str, Any]:
    """Read real cron scheduler heartbeat from Autopilot V6 BrandKit storage cleanly.

    Distinguishes cron tick telemetry (`BrandKit.social_links["autopilot_v6_heartbeat"]`)
    from individual worker job lease heartbeats (`AutomationJob.heartbeat_at`).
    Accurately classifies: `healthy`, `stale`, `never_run`, and `unavailable`.
    """
    threshold_s = int(SCHEDULER_STALE_THRESHOLD.total_seconds())
    try:
        brand = BrandKit.objects.filter(workspace=workspace).first()
        links = brand.social_links if (brand and isinstance(brand.social_links, dict)) else None
        raw_hb = links.get("autopilot_v6_heartbeat") if isinstance(links, dict) else None

        if links is not None and "autopilot_v6_heartbeat" in links and raw_hb is not None and not isinstance(raw_hb, dict):
            return {
                "state": "unavailable",
                "status": "error",
                "healthy": False,
                "last_tick_at": None,
                "last_tick_dt": None,
                "age_seconds": None,
                "worker_id": None,
                "tick_count": 0,
                "stale_threshold_seconds": threshold_s,
                "source": "BrandKit.social_links.autopilot_v6_heartbeat",
                "error": "Scheduler heartbeat payload is corrupted (expected JSON object).",
            }

        hb = get_scheduler_heartbeat(workspace)
    except Exception as exc:
        return {
            "state": "unavailable",
            "status": "error",
            "healthy": False,
            "last_tick_at": None,
            "last_tick_dt": None,
            "age_seconds": None,
            "worker_id": None,
            "tick_count": 0,
            "stale_threshold_seconds": threshold_s,
            "source": "BrandKit.social_links.autopilot_v6_heartbeat",
            "error": sanitize_error_message(f"Scheduler heartbeat lookup failed: {exc}", max_length=200),
        }

    raw_ts = hb.get("last_tick_at")
    if not raw_ts or hb.get("status") == "awaiting_first_tick":
        return {
            "state": "never_run",
            "status": "unconfigured",
            "healthy": False,
            "last_tick_at": None,
            "last_tick_dt": None,
            "age_seconds": None,
            "worker_id": hb.get("worker_id"),
            "tick_count": int(hb.get("tick_count") or 0),
            "stale_threshold_seconds": threshold_s,
            "source": "BrandKit.social_links.autopilot_v6_heartbeat",
            "error": "",
        }

    parsed_dt = parse_datetime(str(raw_ts))
    if parsed_dt is None:
        return {
            "state": "unavailable",
            "status": "error",
            "healthy": False,
            "last_tick_at": str(raw_ts),
            "last_tick_dt": None,
            "age_seconds": None,
            "worker_id": hb.get("worker_id"),
            "tick_count": int(hb.get("tick_count") or 0),
            "stale_threshold_seconds": threshold_s,
            "source": "BrandKit.social_links.autopilot_v6_heartbeat",
            "error": "Scheduler heartbeat timestamp could not be parsed.",
        }

    if timezone.is_naive(parsed_dt):
        parsed_dt = timezone.make_aware(parsed_dt, timezone.utc)

    age_seconds = max(0, int((now_utc - parsed_dt).total_seconds()))
    is_stale = (now_utc - parsed_dt) > SCHEDULER_STALE_THRESHOLD
    return {
        "state": "stale" if is_stale else "healthy",
        "status": "degraded" if is_stale else "healthy",
        "healthy": not is_stale,
        "last_tick_at": _iso(parsed_dt),
        "last_tick_dt": parsed_dt,
        "age_seconds": age_seconds,
        "worker_id": hb.get("worker_id"),
        "tick_count": int(hb.get("tick_count") or 0),
        "stale_threshold_seconds": threshold_s,
        "source": "BrandKit.social_links.autopilot_v6_heartbeat",
        "error": (
            f"Scheduler heartbeat older than {threshold_s // 60} minutes ({age_seconds // 60}m ago)."
            if is_stale
            else ""
        ),
    }


def get_workspace_health_report(workspace: Workspace) -> dict[str, Any]:
    """Return real DB- and configuration-backed status across all 22 V7 subsystems."""
    now_utc = timezone.now()
    now_ist = now_utc.astimezone(IST)
    free_summary = get_free_tier_usage_summary(workspace, now_utc=now_utc)
    policy = get_server_free_mode_policy()
    ws_free = get_workspace_free_mode_config(workspace)
    safeguards = get_workspace_publishing_safeguards(workspace)

    # DB health check
    db_ok = True
    db_err = ""
    db_engine = connection.vendor
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception as exc:
        db_ok = False
        db_err = sanitize_error_message(str(exc), max_length=200)

    # Queue telemetry (AutomationJob.heartbeat_at tracks worker lease renewals, NOT cron heartbeat)
    jobs_qs = AutomationJob.objects.filter(workspace=workspace)
    queued_jobs = jobs_qs.filter(status=AutomationJob.Status.QUEUED).count()
    running_jobs = jobs_qs.filter(status=AutomationJob.Status.RUNNING).count()
    deferred_provider_jobs = jobs_qs.filter(status=AutomationJob.Status.WAITING_FOR_PROVIDER).count()
    deferred_quota_jobs = jobs_qs.filter(status=AutomationJob.Status.WAITING_FOR_QUOTA).count()
    failed_jobs_24h = jobs_qs.filter(
        status=AutomationJob.Status.FAILED,
        updated_at__gte=now_utc - timedelta(hours=24),
    ).count()
    latest_job = jobs_qs.order_by("-updated_at").first()
    latest_failed_job = jobs_qs.filter(status=AutomationJob.Status.FAILED).order_by("-updated_at").first()
    latest_job_lease_hb = (
        jobs_qs.filter(heartbeat_at__isnull=False)
        .order_by("-heartbeat_at")
        .values_list("heartbeat_at", flat=True)
        .first()
    )
    next_eligible_job = (
        jobs_qs.filter(
            status__in=[AutomationJob.Status.WAITING_FOR_PROVIDER, AutomationJob.Status.WAITING_FOR_QUOTA],
            next_eligible_at__isnull=False,
        )
        .order_by("next_eligible_at")
        .first()
    )

    # Scheduler Heartbeat (Autopilot V6 BrandKit persistence) & active PublishingSlots
    hb_info = _inspect_scheduler_heartbeat(workspace, now_utc)
    hb_dt: datetime | None = hb_info["last_tick_dt"]
    enabled_slots = list(PublishingSlot.objects.filter(workspace=workspace, is_active=True).order_by("time_ist"))

    # Organic telemetry
    org_cfg = OrganicContentConfig.objects.filter(workspace=workspace).first()
    org_posts = OrganicContentPost.objects.filter(workspace=workspace)
    last_carousel = (
        org_posts.filter(content_format=OrganicContentPost.Format.CAROUSEL).order_by("-updated_at").first()
    )
    last_reel = org_posts.filter(content_format=OrganicContentPost.Format.REEL).order_by("-updated_at").first()
    deferred_org_posts = org_posts.filter(
        status__in=[OrganicContentPost.Status.WAITING_FOR_PROVIDER, OrganicContentPost.Status.WAITING_FOR_QUOTA]
    ).count()

    # Provider rate limit states grouped cleanly across host rows
    rows_by_provider: dict[str, list[ProviderRateLimitState]] = {}
    for row in ProviderRateLimitState.objects.all():
        rows_by_provider.setdefault(row.provider, []).append(row)

    def _prov_sub_status(
        provider_key: str,
        label: str,
        *,
        enabled: bool = True,
        optional: bool = False,
        aliases: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        if not enabled:
            return _sub(
                provider_key,
                label,
                "Media Sourcing",
                "unconfigured" if optional else "paused",
                recovery_action=f"Set {provider_key.upper()} credentials or enable provider in environment.",
                details={"enabled": False, "optional": optional},
            )
        rows: list[ProviderRateLimitState] = []
        for k in (provider_key, *aliases):
            rows.extend(rows_by_provider.get(k, []))

        active_cooldowns = [r for r in rows if r.cooldown_expires_at and r.cooldown_expires_at > now_utc]
        cooling = bool(active_cooldowns)
        cooldown_until = max((r.cooldown_expires_at for r in active_cooldowns), default=None)
        last_req = max((r.last_request_at for r in rows if r.last_request_at), default=None)
        consec_failures = max((int(r.consecutive_failures or 0) for r in rows), default=0)
        calls_today = sum(
            max(1, int((r.diagnostics or {}).get("calls_today") or 0))
            if (r.last_request_at and r.last_request_at.astimezone(IST).date() == now_ist.date())
            else 0
            for r in rows
        )
        top_cooling = (
            max(active_cooldowns, key=lambda r: r.cooldown_expires_at or now_utc)
            if active_cooldowns
            else None
        )
        last_err_status = top_cooling.last_http_status if top_cooling else None
        last_note = (
            str((top_cooling.diagnostics or {}).get("last_note") or "")
            if (top_cooling and isinstance(top_cooling.diagnostics, dict))
            else ""
        )
        return _sub(
            provider_key,
            label,
            "Media Sourcing",
            "paused" if cooling else "healthy",
            last_run=last_req,
            next_run=cooldown_until,
            last_error=last_note or (f"Cooldown active (HTTP {last_err_status})" if (cooling and last_err_status) else ""),
            root_cause=f"HTTP {last_err_status or 429} cooldown active" if cooling else "",
            recovery_action=(
                f"Automatically resumes after {_iso(cooldown_until)}."
                if cooling
                else "No action needed."
            ),
            details={
                "calls_today": calls_today,
                "consecutive_errors": consec_failures,
                "cooling_down": cooling,
                "cooling_hosts": [r.host for r in active_cooldowns if r.host],
            },
        )

    # Cloudinary & Telegram & Meta & Cuelinks & Gemini configs
    cld_configured = bool(
        (getattr(settings, "CLOUDINARY_CLOUD_NAME", "") or "").strip()
        and (getattr(settings, "CLOUDINARY_API_KEY", "") or "").strip()
        and (getattr(settings, "CLOUDINARY_API_SECRET", "") or "").strip()
    )
    tg_configured = bool((getattr(settings, "TELEGRAM_BOT_TOKEN", "") or "").strip())
    tg_channel = (
        NotificationChannel.objects.filter(
            workspace=workspace,
            channel_type=NotificationChannel.ChannelType.TELEGRAM,
            is_enabled=True,
        )
        .exclude(destination_id="")
        .order_by("-updated_at")
        .first()
    )
    gh_configured = bool(
        (getattr(settings, "GITHUB_ACTIONS_TOKEN", "") or "").strip()
        and (getattr(settings, "GITHUB_REPOSITORY", "") or "").strip()
    )
    gemini_configured = bool((getattr(settings, "GEMINI_API_KEY", "") or "").strip())
    cuelinks_configured = bool((getattr(settings, "CUELINKS_API_KEY", "") or "").strip())
    pexels_configured = bool((getattr(settings, "PEXELS_API_KEY", "") or "").strip())
    pixabay_configured = bool((getattr(settings, "PIXABAY_API_KEY", "") or "").strip())

    from apps.commerce.models import AffiliateAccount

    ig_account = (
        SocialAccountConnection.objects.filter(
            workspace=workspace,
            provider=SocialAccountConnection.Provider.INSTAGRAM,
        )
        .order_by("-is_selected", "-updated_at")
        .first()
    )
    ig_connected = bool(
        ig_account
        and ig_account.status == SocialAccountConnection.Status.CONNECTED
        and not ig_account.is_token_expired
    )
    ig_has_issue = bool(ig_account and not ig_connected and ig_account.status != SocialAccountConnection.Status.NOT_CONFIGURED)

    cuelinks_acc = (
        AffiliateAccount.objects.filter(workspace=workspace, network__slug="cuelinks").order_by("-updated_at").first()
    )
    amazon_acc = (
        AffiliateAccount.objects.filter(workspace=workspace, network__slug="amazon").order_by("-updated_at").first()
    )

    ffmpeg_ok = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
    raqm_ok = _check_raqm_status()
    espeak_ok = bool(shutil.which("espeak-ng") or shutil.which("espeak"))
    try:
        import edge_tts  # type: ignore  # noqa: F401
        edge_tts_ok = True
    except ImportError:
        edge_tts_ok = False

    auth_lib_qs = AuthorizedMediaAsset.objects.filter(workspace=workspace)
    auth_lib_total = auth_lib_qs.count()
    auth_lib_usable = auth_lib_qs.filter(is_active=True).count()

    next_tick_est = (hb_dt + timedelta(minutes=30)) if hb_dt else (now_utc + timedelta(minutes=30))
    next_slot_dt = None
    if enabled_slots:
        for sl in enabled_slots:
            cand = datetime.combine(now_ist.date(), sl.time_ist, tzinfo=IST)
            if cand > now_ist:
                next_slot_dt = cand
                break
        if next_slot_dt is None:
            next_slot_dt = datetime.combine(now_ist.date() + timedelta(days=1), enabled_slots[0].time_ist, tzinfo=IST)

    ws_paused = bool(workspace.global_pause or not workspace.automation_enabled)

    scheduler_details = {
        "scheduler_state": hb_info["state"],
        "enabled_slots": len(enabled_slots),
        "heartbeat_stale": hb_info["state"] == "stale",
        "heartbeat_age_seconds": hb_info["age_seconds"],
        "worker_id": hb_info["worker_id"],
        "tick_count": hb_info["tick_count"],
        "source": hb_info["source"],
    }
    scheduler_recovery = (
        "Inspect BrandKit.social_links['autopilot_v6_heartbeat'] and re-run /api/v1/automation/worker/tick/."
        if hb_info["state"] == "unavailable"
        else (
            "Trigger /api/v1/automation/worker/tick/ or verify Cloudflare Cron / GitHub Actions schedule."
            if hb_info["state"] in ("stale", "never_run")
            else ""
        )
    )
    scheduler_root_cause = (
        "Malformed or unreadable scheduler heartbeat metadata."
        if hb_info["state"] == "unavailable"
        else (
            "No cron scheduler tick recorded yet."
            if hb_info["state"] == "never_run"
            else (hb_info["error"] if hb_info["state"] == "stale" else "")
        )
    )

    subsystems: list[dict[str, Any]] = [
        _sub(
            "django_api",
            "Django REST API Core",
            "Platform Core",
            "paused" if ws_paused else "healthy",
            last_run=now_utc,
            recovery_action="Use Resume Workspace Queue and enable workspace automation if paused." if ws_paused else "",
            details={
                "global_pause": bool(workspace.global_pause),
                "automation_enabled": bool(workspace.automation_enabled),
                "strict_free_mode": ws_free["strict_free_mode"],
                "dry_run": bool(getattr(settings, "DRY_RUN", True)),
            },
        ),
        _sub(
            "neon_postgres",
            "Neon PostgreSQL Database",
            "Data & Storage",
            "healthy" if db_ok else "error",
            last_run=now_utc,
            last_error=db_err,
            root_cause="Database query failure" if not db_ok else "",
            recovery_action="Verify DATABASE_URL and Neon branch compute status." if not db_ok else "",
            details={"vendor": db_engine, **((free_summary.get("quotas") or {}).get("neon_database") or {})},
        ),
        _sub(
            "render_worker_queue",
            "Worker & Job Queue",
            "Automation Engine",
            (
                "paused"
                if (deferred_provider_jobs or deferred_quota_jobs) and queued_jobs == 0
                else ("degraded" if failed_jobs_24h > 3 else "healthy")
            ),
            last_run=latest_job.updated_at if latest_job else None,
            next_run=next_eligible_job.next_eligible_at if next_eligible_job else next_tick_est,
            last_error=latest_failed_job.failure_reason if latest_failed_job else "",
            details={
                "queued": queued_jobs,
                "running": running_jobs,
                "waiting_for_provider": deferred_provider_jobs,
                "waiting_for_quota": deferred_quota_jobs,
                "failed_24h": failed_jobs_24h,
                "latest_job_lease_heartbeat_at": _iso(latest_job_lease_hb),
            },
        ),
        _sub(
            "github_actions_dispatch",
            "GitHub Actions Media Runners",
            "Automation Engine",
            (
                "paused"
                if (free_summary["quotas"]["github_actions"].get("paused"))
                else ("healthy" if gh_configured else "unconfigured")
            ),
            last_run=hb_dt,
            next_run=next_tick_est,
            recovery_action="Set GITHUB_ACTIONS_TOKEN and GITHUB_REPOSITORY." if not gh_configured else "",
            details=free_summary["quotas"]["github_actions"],
        ),
        _sub(
            "meta_graph_api",
            "Instagram Graph API Connection",
            "Publishing & Channels",
            "healthy" if ig_connected else ("degraded" if ig_has_issue else "unconfigured"),
            last_run=ig_account.last_verified_at if ig_account else None,
            last_error=ig_account.last_error if (ig_account and not ig_connected) else "",
            recovery_action="Connect Business/Creator Instagram account via Meta OAuth." if not ig_connected else "",
            details={
                "username": ig_account.username if ig_account else "",
                "connected": ig_connected,
                "connection_status": ig_account.status if ig_account else "not_configured",
                "can_publish": bool(ig_account and ig_account.can_publish and ig_connected),
            },
        ),
        _sub(
            "instagram_publishing_gate",
            "Live & Dry-Run Publish Gate",
            "Publishing & Channels",
            "healthy" if safeguards.get("live_publishing_allowed") else "paused",
            next_run=next_slot_dt,
            details={
                "dry_run": bool(getattr(settings, "DRY_RUN", True)),
                "live_publishing_allowed": bool(safeguards.get("live_publishing_allowed")),
                "blockers": safeguards.get("blockers") or [],
            },
        ),
        _sub(
            "cloudinary_storage",
            "Cloudinary Media Storage",
            "Data & Storage",
            (
                "paused"
                if free_summary["quotas"]["cloudinary"].get("paused")
                else ("healthy" if cld_configured else "unconfigured")
            ),
            recovery_action="Set CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, and CLOUDINARY_API_SECRET." if not cld_configured else "",
            details=free_summary["quotas"]["cloudinary"],
        ),
        _sub(
            "telegram_bot",
            "Telegram Bot & Command Webhook",
            "Publishing & Channels",
            "healthy" if tg_configured else "unconfigured",
            recovery_action="Set TELEGRAM_BOT_TOKEN and configure Telegram webhook secret." if not tg_configured else "",
            details={"configured": tg_configured, "chat_bound": bool(tg_channel)},
        ),
        _sub(
            "cuelinks_connector",
            "Cuelinks Publisher API v3",
            "Affiliate Commerce",
            "healthy" if cuelinks_configured else "unconfigured",
            last_run=cuelinks_acc.last_verified_at if cuelinks_acc else None,
            recovery_action="Set CUELINKS_API_KEY and verify publisher channel status." if not cuelinks_configured else "",
            details={
                "configured": cuelinks_configured,
                "tracking_tag_set": bool((cuelinks_acc.partner_tag if cuelinks_acc else "") or (getattr(settings, "CUELINKS_TRACKING_TAG", "") or "").strip()),
                "account_status": cuelinks_acc.status if cuelinks_acc else "not_configured",
            },
        ),
        _sub(
            "amazon_policy_gate",
            "Amazon Associates Compliance Gate",
            "Affiliate Commerce",
            "healthy",
            last_run=amazon_acc.last_verified_at if amazon_acc else None,
            details={
                "partner_tag_set": bool(amazon_acc and (amazon_acc.partner_tag or "").strip()),
                "paapi_configured": bool((getattr(settings, "AMAZON_INDIA_ACCESS_KEY", "") or "").strip()),
                "scraping_blocked": True,
            },
        ),
        _sub(
            "gemini_free_tier",
            "Gemini Free-Tier Text Engine",
            "Content & AI",
            (
                "paused"
                if free_summary["quotas"]["gemini_free_tier"].get("paused")
                else ("healthy" if gemini_configured else "unconfigured")
            ),
            recovery_action="Set GEMINI_API_KEY (free tier) or rely on verified deterministic templates." if not gemini_configured else "",
            details=free_summary["quotas"]["gemini_free_tier"],
        ),
        _prov_sub_status(
            "wikimedia_commons",
            "Wikimedia Commons MediaWiki API",
            enabled=bool(getattr(settings, "WIKIMEDIA_ENABLED", True)),
        ),
        _prov_sub_status(
            "openverse_api",
            "Openverse Anonymous API",
            enabled=bool(getattr(settings, "OPENVERSE_ENABLED", True)),
            aliases=("openverse",),
        ),
        _sub(
            "pexels_pixabay_optional",
            "Pexels & Pixabay Optional Providers",
            "Media Sourcing",
            "healthy" if (pexels_configured or pixabay_configured) else "unconfigured",
            recovery_action="Optional credentials; Wikimedia Commons and Openverse operate without keys.",
            details={"pexels_configured": pexels_configured, "pixabay_configured": pixabay_configured},
        ),
        _sub(
            "tts_narration",
            "Tamil/English Voiceover & Music Engine",
            "Rendering & Media",
            "healthy" if (edge_tts_ok or espeak_ok) else "degraded",
            recovery_action="Install edge-tts or espeak-ng for spoken narration." if not (edge_tts_ok or espeak_ok) else "",
            details={"edge_tts_available": edge_tts_ok, "espeak_available": espeak_ok},
        ),
        _sub(
            "ffmpeg_pillow_raqm",
            "FFmpeg + Pillow RAQM Tamil Shaper",
            "Rendering & Media",
            "healthy" if (ffmpeg_ok and raqm_ok) else ("degraded" if ffmpeg_ok or raqm_ok else "error"),
            root_cause="Missing FFmpeg or libraqm Tamil shaping library" if not (ffmpeg_ok and raqm_ok) else "",
            recovery_action="Ensure ffmpeg/ffprobe binaries and libraqm are installed on worker." if not (ffmpeg_ok and raqm_ok) else "",
            details={"ffmpeg_available": ffmpeg_ok, "raqm_enabled": raqm_ok},
        ),
        _sub(
            "authorized_media_library",
            "Reusable Authorized Media Library",
            "Data & Storage",
            "healthy",
            details={"total_assets": auth_lib_total, "usable_assets": auth_lib_usable},
        ),
        _sub(
            "quota_guard",
            "Strict Free Mode Quota Guard (₹0)",
            "Platform Core",
            "paused" if free_summary.get("generation_paused") else "healthy",
            details={"policy": policy, "paused_resources": free_summary.get("paused_resources") or []},
        ),
        _sub(
            "organic_v3_planner",
            "Organic V3 Bilingual Topic & Format Planner",
            "Content & AI",
            "healthy" if (org_cfg and org_cfg.enabled) else "paused",
            details={
                "categories": len(ORGANIC_CATEGORIES),
                "topics": len(ORGANIC_TOPIC_LIBRARY),
                "formats": len(V3_CONTENT_FORMATS),
                "styles": len(DESIGN_STYLES),
                "enabled": bool(org_cfg and org_cfg.enabled),
            },
        ),
        _sub(
            "reel_renderer_v2",
            "Organic Reel V3 1080x1920 Renderer",
            "Rendering & Media",
            (
                "paused"
                if deferred_org_posts and not last_reel
                else ("degraded" if (last_reel and last_reel.status == OrganicContentPost.Status.FAILED) else "healthy")
            ),
            last_run=last_reel.updated_at if last_reel else None,
            next_run=last_reel.next_eligible_at if last_reel else None,
            last_error=last_reel.last_error if last_reel else "",
            details={
                "last_status": last_reel.status if last_reel else "none",
                "executed_renderer_version": (
                    (last_reel.diagnostics or {}).get("executed_renderer_version")
                    if last_reel and isinstance(last_reel.diagnostics, dict)
                    else "organic-v3-fullbleed"
                ) or "organic-v3-fullbleed",
            },
        ),
        _sub(
            "carousel_renderer_v2",
            "Organic Carousel V3 1080x1350 Renderer",
            "Rendering & Media",
            (
                "paused"
                if deferred_org_posts and not last_carousel
                else ("degraded" if (last_carousel and last_carousel.status == OrganicContentPost.Status.FAILED) else "healthy")
            ),
            last_run=last_carousel.updated_at if last_carousel else None,
            next_run=last_carousel.next_eligible_at if last_carousel else None,
            last_error=last_carousel.last_error if last_carousel else "",
            details={
                "last_status": last_carousel.status if last_carousel else "none",
                "executed_renderer_version": (
                    (last_carousel.diagnostics or {}).get("executed_renderer_version")
                    if last_carousel and isinstance(last_carousel.diagnostics, dict)
                    else "organic-v3-fullbleed"
                ) or "organic-v3-fullbleed",
            },
        ),
        _sub(
            "daily_campaign_scheduler",
            "IST Campaign & Scheduler Heartbeat",
            "Automation Engine",
            hb_info["status"],
            last_run=hb_dt,
            next_run=next_slot_dt or next_tick_est,
            last_error=hb_info["error"],
            root_cause=scheduler_root_cause,
            recovery_action=scheduler_recovery,
            details=scheduler_details,
        ),
    ]

    counts = {
        "total": len(subsystems),
        "healthy": sum(1 for s in subsystems if s["status"] == "healthy"),
        "degraded": sum(1 for s in subsystems if s["status"] == "degraded"),
        "paused": sum(1 for s in subsystems if s["status"] == "paused"),
        "unconfigured": sum(1 for s in subsystems if s["status"] == "unconfigured"),
        "error": sum(1 for s in subsystems if s["status"] == "error"),
    }

    return {
        "checked_at_ist": now_ist.isoformat(),
        "workspace_id": str(workspace.id),
        "workspace_name": workspace.name,
        "overall_status": (
            "error"
            if counts["error"] > 0
            else ("degraded" if counts["degraded"] > 0 else "healthy")
        ),
        "counts": counts,
        "subsystems": subsystems,
        "scheduler_heartbeat": {
            "state": hb_info["state"],
            "status": hb_info["status"],
            "healthy": hb_info["healthy"],
            "last_tick_at": hb_info["last_tick_at"],
            "age_seconds": hb_info["age_seconds"],
            "worker_id": hb_info["worker_id"],
            "tick_count": hb_info["tick_count"],
            "stale_threshold_seconds": hb_info["stale_threshold_seconds"],
            "source": hb_info["source"],
            "error": hb_info["error"],
        },
        "free_tier": free_summary,
    }


def run_safe_connection_tests(
    workspace: Workspace,
    *,
    include_live_probes: bool = False,
) -> dict[str, Any]:
    """Run non-destructive diagnostic checks across DB, media tooling, and optional live integrations."""
    results: list[dict[str, Any]] = []

    # 1. PostgreSQL read probe
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        results.append({"id": "neon_postgres", "name": "Neon PostgreSQL", "ok": True, "detail": f"Connected ({connection.vendor})."})
    except Exception as exc:
        results.append({"id": "neon_postgres", "name": "Neon PostgreSQL", "ok": False, "detail": sanitize_error_message(str(exc), 180)})

    # 2. FFmpeg + RAQM
    ffmpeg_ok = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
    raqm_ok = _check_raqm_status()
    results.append({
        "id": "ffmpeg_pillow_raqm",
        "name": "FFmpeg & Pillow RAQM",
        "ok": ffmpeg_ok or raqm_ok,
        "detail": f"ffmpeg={'yes' if ffmpeg_ok else 'no'}, raqm={'yes' if raqm_ok else 'no'}",
    })

    # 3. Cuelinks ping + channel check (only when requested and configured)
    if include_live_probes and (getattr(settings, "CUELINKS_API_KEY", "") or "").strip():
        try:
            from apps.commerce.connectors.cuelinks import check_cuelinks_channel_status_and_alert

            cl = check_cuelinks_channel_status_and_alert(workspace)
            results.append({
                "id": "cuelinks_connector",
                "name": "Cuelinks API & Channel",
                "ok": bool(cl.get("ok")),
                "detail": sanitize_error_message(str(cl.get("message") or cl.get("detail_status") or "Checked."), 180),
            })
        except Exception as exc:
            results.append({"id": "cuelinks_connector", "name": "Cuelinks API & Channel", "ok": False, "detail": sanitize_error_message(str(exc), 180)})
    else:
        results.append({
            "id": "cuelinks_connector",
            "name": "Cuelinks API Config",
            "ok": bool((getattr(settings, "CUELINKS_API_KEY", "") or "").strip()),
            "detail": "CUELINKS_API_KEY configured." if (getattr(settings, "CUELINKS_API_KEY", "") or "").strip() else "Not configured.",
        })

    # 4. Telegram live getMe (only when requested and configured)
    tg_token = (getattr(settings, "TELEGRAM_BOT_TOKEN", "") or "").strip()
    if include_live_probes and tg_token:
        try:
            import requests

            resp = requests.get(f"https://api.telegram.org/bot{tg_token}/getMe", timeout=6)
            ok = resp.status_code == 200 and bool(resp.json().get("ok"))
            results.append({
                "id": "telegram_bot",
                "name": "Telegram Bot API",
                "ok": ok,
                "detail": "Telegram bot verified." if ok else f"Telegram HTTP {resp.status_code}",
            })
        except Exception as exc:
            results.append({"id": "telegram_bot", "name": "Telegram Bot API", "ok": False, "detail": sanitize_error_message(str(exc), 180)})
    else:
        results.append({
            "id": "telegram_bot",
            "name": "Telegram Bot Config",
            "ok": bool(tg_token),
            "detail": "TELEGRAM_BOT_TOKEN configured." if tg_token else "Not configured.",
        })

    return {
        "ok": all(r["ok"] for r in results),
        "tested_at_ist": timezone.now().astimezone(IST).isoformat(),
        "live_probes": include_live_probes,
        "results": results,
    }


def list_authorized_media_library(
    workspace: Workspace,
    *,
    category: str = "",
    provider: str = "",
    include_blacklisted: bool = False,
    limit: int = 60,
) -> dict[str, Any]:
    """List verified reusable AuthorizedMediaAsset items for the workspace."""
    qs = AuthorizedMediaAsset.objects.filter(workspace=workspace)
    if not include_blacklisted:
        qs = qs.filter(is_active=True)
    if category:
        qs = qs.filter(category=category.strip())
    if provider:
        qs = qs.filter(provider=provider.strip())

    items = list(qs.order_by("-last_used_at", "-created_at")[: max(1, min(200, int(limit)))])
    results = [
        {
            "id": str(item.id),
            "asset_key": item.asset_key,
            "provider": item.provider,
            "media_kind": item.media_kind,
            "subject_tags": item.subject_tags or [],
            "category": item.category,
            "title": item.title,
            "source_url": item.source_url,
            "source_page_url": item.source_page_url,
            "cloudinary_url": item.cloudinary_url,
            "license_name": item.license_name,
            "license_url": item.license_url,
            "attribution": item.attribution,
            "width": item.width,
            "height": item.height,
            "reuse_count": int(item.use_count or 0),
            "is_blacklisted": not bool(item.is_active),
            "last_used_at": _iso(item.last_used_at),
            "created_at": _iso(item.created_at),
        }
        for item in items
    ]
    return {
        "total": AuthorizedMediaAsset.objects.filter(workspace=workspace).count(),
        "usable": AuthorizedMediaAsset.objects.filter(workspace=workspace, is_active=True).count(),
        "results": results,
    }


def toggle_authorized_media_blacklist(
    workspace: Workspace,
    asset_id: str,
    *,
    is_blacklisted: bool | None = None,
    actor=None,
) -> dict[str, Any]:
    """Enable or blacklist a workspace AuthorizedMediaAsset safely."""
    asset = AuthorizedMediaAsset.objects.filter(id=asset_id, workspace=workspace).first()
    if not asset:
        return {"ok": False, "error": "Authorized media asset not found in workspace."}
    new_blacklisted = asset.is_active if is_blacklisted is None else bool(is_blacklisted)
    asset.is_active = not new_blacklisted
    asset.save(update_fields=["is_active", "updated_at"])
    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action="automation.media_library.toggled",
        resource_type="AuthorizedMediaAsset",
        resource_id=str(asset.id),
        summary=f"{'Blacklisted' if new_blacklisted else 'Enabled'} authorized media '{asset.title[:80]}'.",
        metadata={"asset_key": asset.asset_key, "is_blacklisted": new_blacklisted, "is_active": asset.is_active},
    )
    return {
        "ok": True,
        "id": str(asset.id),
        "asset_key": asset.asset_key,
        "is_blacklisted": not bool(asset.is_active),
        "is_active": bool(asset.is_active),
    }
