"""V7 Platform Health Monitor (22 Subsystems), Safe Connection Tests & Authorized Media Library."""
from __future__ import annotations

from datetime import datetime, timedelta
import shutil
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import connection
from django.utils import timezone

from apps.accounts.models import AuditLog, Workspace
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
    SchedulerHeartbeat,
)
from apps.automation.organic_planner import (
    DESIGN_STYLES,
    ORGANIC_CATEGORIES,
    ORGANIC_TOPIC_LIBRARY,
    V3_CONTENT_FORMATS,
)
from apps.automation.queue import get_workspace_publishing_safeguards
from apps.core.security import sanitize_error_message

IST = ZoneInfo("Asia/Kolkata")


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

    # Queue telemetry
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
    next_eligible_job = (
        jobs_qs.filter(
            status__in=[AutomationJob.Status.WAITING_FOR_PROVIDER, AutomationJob.Status.WAITING_FOR_QUOTA],
            next_eligible_at__isnull=False,
        )
        .order_by("next_eligible_at")
        .first()
    )

    # Heartbeat & slots
    hb = SchedulerHeartbeat.objects.order_by("-last_tick_at").first()
    stale_hb = bool(hb and (now_utc - hb.last_tick_at) > timedelta(minutes=75))
    enabled_slots = list(PublishingSlot.objects.filter(workspace=workspace, is_enabled=True).order_by("time_ist"))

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

    # Provider rate limit states
    rate_states = {r.provider: r for r in ProviderRateLimitState.objects.all()}

    def _prov_sub_status(provider_key: str, label: str, *, enabled: bool = True, optional: bool = False) -> dict[str, Any]:
        if not enabled:
            return _sub(
                provider_key,
                label,
                "Media Sourcing",
                "unconfigured" if optional else "paused",
                recovery_action=f"Set {provider_key.upper()} credentials or enable provider in environment.",
                details={"enabled": False, "optional": optional},
            )
        st = rate_states.get(provider_key)
        cooling = bool(st and st.cooldown_until and st.cooldown_until > now_utc)
        return _sub(
            provider_key,
            label,
            "Media Sourcing",
            "paused" if cooling else "healthy",
            last_run=st.last_success_at if st else None,
            next_run=st.cooldown_until if cooling else None,
            last_error=st.last_error_reason if (st and cooling) else "",
            root_cause=f"HTTP {st.last_error_status} cooldown active" if (st and cooling) else "",
            recovery_action=(
                f"Automatically resumes after {_iso(st.cooldown_until)}."
                if (st and cooling)
                else "No action needed."
            ),
            details={
                "calls_today": st.calls_today if st else 0,
                "consecutive_errors": st.consecutive_errors if st else 0,
                "cooling_down": cooling,
            },
        )

    # Cloudinary & Telegram & Meta & Cuelinks & Gemini configs
    cld_configured = bool(
        (getattr(settings, "CLOUDINARY_CLOUD_NAME", "") or "").strip()
        and (getattr(settings, "CLOUDINARY_API_KEY", "") or "").strip()
        and (getattr(settings, "CLOUDINARY_API_SECRET", "") or "").strip()
    )
    tg_configured = bool((getattr(settings, "TELEGRAM_BOT_TOKEN", "") or "").strip())
    gh_configured = bool(
        (getattr(settings, "GITHUB_ACTIONS_TOKEN", "") or "").strip()
        and (getattr(settings, "GITHUB_REPOSITORY", "") or "").strip()
    )
    gemini_configured = bool((getattr(settings, "GEMINI_API_KEY", "") or "").strip())
    cuelinks_configured = bool((getattr(settings, "CUELINKS_API_KEY", "") or "").strip())
    pexels_configured = bool((getattr(settings, "PEXELS_API_KEY", "") or "").strip())
    pixabay_configured = bool((getattr(settings, "PIXABAY_API_KEY", "") or "").strip())

    from apps.accounts.models import InstagramAccount
    from apps.commerce.models import AffiliateAccount

    ig_account = InstagramAccount.objects.filter(workspace=workspace, is_active=True).order_by("-updated_at").first()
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
    auth_lib_usable = auth_lib_qs.filter(is_blacklisted=False).count()

    next_tick_est = (hb.last_tick_at + timedelta(minutes=30)) if hb else (now_utc + timedelta(minutes=30))
    next_slot_dt = None
    if enabled_slots:
        for sl in enabled_slots:
            cand = datetime.combine(now_ist.date(), sl.time_ist, tzinfo=IST)
            if cand > now_ist:
                next_slot_dt = cand
                break
        if next_slot_dt is None:
            next_slot_dt = datetime.combine(now_ist.date() + timedelta(days=1), enabled_slots[0].time_ist, tzinfo=IST)

    subsystems: list[dict[str, Any]] = [
        _sub(
            "django_api",
            "Django REST API Core",
            "Platform Core",
            "healthy" if not workspace.automation_paused else "paused",
            last_run=now_utc,
            recovery_action="Use Resume Automation if workspace is paused." if workspace.automation_paused else "",
            details={"strict_free_mode": ws_free["strict_free_mode"], "dry_run": bool(getattr(settings, "DRY_RUN", True))},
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
            last_run=hb.last_tick_at if hb else None,
            next_run=next_tick_est,
            recovery_action="Set GITHUB_ACTIONS_TOKEN and GITHUB_REPOSITORY." if not gh_configured else "",
            details=free_summary["quotas"]["github_actions"],
        ),
        _sub(
            "meta_graph_api",
            "Instagram Graph API Connection",
            "Publishing & Channels",
            "healthy" if ig_account else "unconfigured",
            last_run=ig_account.token_checked_at if ig_account else None,
            recovery_action="Connect Business/Creator Instagram account via Meta OAuth." if not ig_account else "",
            details={"username": ig_account.username if ig_account else "", "connected": bool(ig_account)},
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
            details={"configured": tg_configured, "chat_bound": bool((workspace.telegram_chat_id or "").strip())},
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
            "Organic Reel V2 1080x1920 Renderer",
            "Rendering & Media",
            (
                "paused"
                if deferred_org_posts and not last_reel
                else ("degraded" if (last_reel and last_reel.status == OrganicContentPost.Status.FAILED) else "healthy")
            ),
            last_run=last_reel.updated_at if last_reel else None,
            next_run=last_reel.next_eligible_at if last_reel else None,
            last_error=last_reel.last_error if last_reel else "",
            details={"last_status": last_reel.status if last_reel else "none"},
        ),
        _sub(
            "carousel_renderer_v2",
            "Organic Carousel V2 1080x1350 Renderer",
            "Rendering & Media",
            (
                "paused"
                if deferred_org_posts and not last_carousel
                else ("degraded" if (last_carousel and last_carousel.status == OrganicContentPost.Status.FAILED) else "healthy")
            ),
            last_run=last_carousel.updated_at if last_carousel else None,
            next_run=last_carousel.next_eligible_at if last_carousel else None,
            last_error=last_carousel.last_error if last_carousel else "",
            details={"last_status": last_carousel.status if last_carousel else "none"},
        ),
        _sub(
            "daily_campaign_scheduler",
            "IST Campaign & Scheduler Heartbeat",
            "Automation Engine",
            "degraded" if stale_hb else "healthy",
            last_run=hb.last_tick_at if hb else None,
            next_run=next_slot_dt or next_tick_est,
            last_error="Scheduler heartbeat older than 75 minutes." if stale_hb else "",
            recovery_action="Verify Cloudflare Cron / GitHub Actions scheduled-publish workflow." if stale_hb else "",
            details={"enabled_slots": len(enabled_slots), "heartbeat_stale": stale_hb},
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
        qs = qs.filter(is_blacklisted=False)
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
            "reuse_count": item.reuse_count,
            "is_blacklisted": item.is_blacklisted,
            "last_used_at": _iso(item.last_used_at),
            "created_at": _iso(item.created_at),
        }
        for item in items
    ]
    return {
        "total": AuthorizedMediaAsset.objects.filter(workspace=workspace).count(),
        "usable": AuthorizedMediaAsset.objects.filter(workspace=workspace, is_blacklisted=False).count(),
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
    new_val = (not asset.is_blacklisted) if is_blacklisted is None else bool(is_blacklisted)
    asset.is_blacklisted = new_val
    asset.save(update_fields=["is_blacklisted", "updated_at"])
    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action="automation.media_library.toggled",
        resource_type="AuthorizedMediaAsset",
        resource_id=str(asset.id),
        summary=f"{'Blacklisted' if new_val else 'Enabled'} authorized media '{asset.title[:80]}'.",
        metadata={"asset_key": asset.asset_key, "is_blacklisted": new_val},
    )
    return {
        "ok": True,
        "id": str(asset.id),
        "asset_key": asset.asset_key,
        "is_blacklisted": asset.is_blacklisted,
    }
