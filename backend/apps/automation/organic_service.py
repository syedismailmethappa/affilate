"""Orchestration service for independent Instagram Organic Content Mode.

Runs completely independently of Amazon API approval, Cuelinks verification, or affiliate products.
Enforces Strict Free Mode (₹0 budget), duplicate prevention, Asia/Kolkata scheduling slots,
owner-only live authorization, safe retries, Telegram notifications, and real analytics.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
import hashlib
import logging
import re
from time import sleep
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import IntegrityError, OperationalError, transaction
from django.utils import timezone

from apps.accounts.models import AuditLog, BrandKit, Workspace
from apps.analytics.models import Notification
from apps.analytics.services import (
    send_workspace_telegram_media_group,
    send_workspace_telegram_message,
    send_workspace_telegram_video,
)
from .models import (
    AutomationJob,
    OrganicContentConfig,
    OrganicContentPost,
    OrganicNotificationDelivery,
    _default_organic_schedule_slots,
)
from .organic_planner import (
    CAROUSEL_CONTENT_LAYOUTS,
    DESIGN_STYLES,
    ORGANIC_CATEGORIES,
    V3_CONTENT_FORMATS,
    build_organic_post_draft,
    evaluate_organic_quality_gate,
    select_next_organic_topic,
)
from .publisher import fetch_organic_post_insights, publish_organic_post_to_instagram
from .queue import enqueue_job, resume_waiting_jobs, supersede_older_queued_organic_jobs
from .renderer_selection import (
    DEFAULT_ORGANIC_RENDERER_VERSION,
    normalize_organic_renderer_version,
    resolve_organic_renderer_selection,
)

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


DEFAULT_ORGANIC_PREFERENCES: dict[str, Any] = {
    "renderer_version": DEFAULT_ORGANIC_RENDERER_VERSION,
    "enabled_weekdays": [0, 1, 2, 3, 4, 5, 6],
    "enabled_categories": list(ORGANIC_CATEGORIES),
    "preferred_formats": ["tip_carousel", "comparison_carousel", "quick_explainer_reel", "bilingual_breakdown"],
    "preferred_design_styles": [s["id"] for s in DESIGN_STYLES],
    "reel_duration_target_seconds": 22,
    "voice_mode": "voiceover",
    "voice_gender": "female",
    "voice_speed": 1.0,
    "rotation_rule": "round_robin_category",
    "duplicate_lookback_days": 60,
}


def normalize_organic_preferences(raw: Any) -> dict[str, Any]:
    data = dict(DEFAULT_ORGANIC_PREFERENCES)
    if isinstance(raw, dict):
        rv = normalize_organic_renderer_version(raw.get("renderer_version"), allow_none=True)
        if rv:
            data["renderer_version"] = rv
        if isinstance(raw.get("enabled_weekdays"), list):
            days = []
            for d in raw["enabled_weekdays"]:
                try:
                    di = int(d)
                    if 0 <= di <= 6 and di not in days:
                        days.append(di)
                except (TypeError, ValueError):
                    continue
            if days:
                data["enabled_weekdays"] = sorted(days)
        if isinstance(raw.get("enabled_categories"), list):
            cats = [str(c).strip() for c in raw["enabled_categories"] if str(c).strip() in ORGANIC_CATEGORIES]
            if cats:
                data["enabled_categories"] = list(dict.fromkeys(cats))
        if isinstance(raw.get("preferred_formats"), list):
            fmts = [str(f).strip() for f in raw["preferred_formats"] if str(f).strip() in V3_CONTENT_FORMATS]
            if fmts:
                data["preferred_formats"] = list(dict.fromkeys(fmts))
        valid_styles = {s["id"] for s in DESIGN_STYLES}
        if isinstance(raw.get("preferred_design_styles"), list):
            styles = [str(s).strip() for s in raw["preferred_design_styles"] if str(s).strip() in valid_styles]
            if styles:
                data["preferred_design_styles"] = list(dict.fromkeys(styles))
        if "reel_duration_target_seconds" in raw:
            try:
                dur = int(raw["reel_duration_target_seconds"])
                data["reel_duration_target_seconds"] = max(15, min(30, dur))
            except (TypeError, ValueError):
                pass
        vm = str(raw.get("voice_mode") or data["voice_mode"]).strip().lower()
        if vm in ("voiceover", "music_only"):
            data["voice_mode"] = vm
        vg = str(raw.get("voice_gender") or data["voice_gender"]).strip().lower()
        if vg in ("female", "male"):
            data["voice_gender"] = vg
        if "voice_speed" in raw:
            try:
                spd = float(raw["voice_speed"])
                data["voice_speed"] = round(max(0.85, min(1.25, spd)), 2)
            except (TypeError, ValueError):
                pass
        rr = str(raw.get("rotation_rule") or data["rotation_rule"]).strip().lower()
        if rr in ("round_robin_category", "balanced_unused", "language_paired"):
            data["rotation_rule"] = rr
        if "duplicate_lookback_days" in raw:
            try:
                dl = int(raw["duplicate_lookback_days"])
                data["duplicate_lookback_days"] = max(7, min(365, dl))
            except (TypeError, ValueError):
                pass
    return data


def ensure_effective_organic_preferences(
    cfg: OrganicContentConfig | None,
    *,
    persist: bool = True,
) -> dict[str, Any]:
    """Normalize and backfill missing/empty OrganicContentConfig.preferences into Neon cleanly."""
    if cfg is None:
        return dict(DEFAULT_ORGANIC_PREFERENCES)
    raw = getattr(cfg, "preferences", None)
    normalized = normalize_organic_preferences(raw)
    if persist and getattr(cfg, "pk", None):
        needs_write = (
            not isinstance(raw, dict)
            or len(raw) == 0
            or not normalize_organic_renderer_version(raw.get("renderer_version"), allow_none=True)
            or any(k not in raw for k in DEFAULT_ORGANIC_PREFERENCES)
        )
        if needs_write:
            cfg.preferences = normalized
            try:
                cfg.save(update_fields=["preferences", "updated_at"])
            except Exception:
                logger.warning("organic_config.preferences_backfill_failed cfg_id=%s", getattr(cfg, "id", ""))
    return normalized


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
            "preferences": dict(DEFAULT_ORGANIC_PREFERENCES),
        },
    )
    ensure_effective_organic_preferences(cfg, persist=True)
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

    pref_patch: dict[str, Any] = {}
    if isinstance(data.get("preferences"), dict):
        pref_patch.update(data["preferences"])
    for direct_key in (
        "renderer_version",
        "enabled_weekdays",
        "enabled_categories",
        "preferred_formats",
        "preferred_design_styles",
        "reel_duration_target_seconds",
        "voice_mode",
        "voice_gender",
        "voice_speed",
        "rotation_rule",
        "duplicate_lookback_days",
    ):
        if direct_key in data:
            pref_patch[direct_key] = data[direct_key]
    if pref_patch:
        merged_prefs = dict(cfg.preferences or {})
        merged_prefs.update(pref_patch)
        cfg.preferences = normalize_organic_preferences(merged_prefs)
        update_fields.append("preferences")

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


ORGANIC_NOTIFICATIONS_PREF_KEY = "organic_notifications_enabled"


def get_organic_notifications_enabled(workspace: Workspace) -> bool:
    """Return whether Organic Telegram notifications are enabled (default True)."""
    brand = BrandKit.objects.filter(workspace=workspace).first()
    if brand and isinstance(brand.social_links, dict):
        if ORGANIC_NOTIFICATIONS_PREF_KEY in brand.social_links:
            return bool(brand.social_links[ORGANIC_NOTIFICATIONS_PREF_KEY])
    return True


def set_organic_notifications_enabled(
    workspace: Workspace,
    enabled: bool,
    *,
    actor=None,
) -> dict[str, Any]:
    """Toggle only Organic Content Mode Telegram alerts without affecting automation or Affiliate alerts."""
    brand, _ = BrandKit.objects.get_or_create(
        workspace=workspace,
        defaults={
            "store_name": workspace.name or "ISMAA",
            "social_links": {},
        },
    )
    links = dict(brand.social_links) if isinstance(brand.social_links, dict) else {}
    links[ORGANIC_NOTIFICATIONS_PREF_KEY] = bool(enabled)
    brand.social_links = links
    brand.save(update_fields=["social_links", "updated_at"])
    AuditLog.objects.create(
        workspace=workspace,
        actor=actor if actor is not None and getattr(actor, "is_authenticated", False) else None,
        action="automation.organic.notifications_toggled",
        resource_type="BrandKit",
        resource_id=str(brand.id),
        summary=f"Organic Telegram notifications set to {'ON' if enabled else 'OFF'}",
        metadata={ORGANIC_NOTIFICATIONS_PREF_KEY: bool(enabled)},
    )
    return {"ok": True, "notifications_enabled": bool(enabled)}


def get_organic_notification_summary(workspace: Workspace) -> dict[str, Any]:
    """Return real DB-backed counts of Organic Telegram notifications and current mute state."""
    now_ist = _get_ist_now()
    day_start = datetime.combine(now_ist.date(), time(0, 0), tzinfo=IST)
    qs = OrganicNotificationDelivery.objects.filter(workspace=workspace)
    today_qs = qs.filter(created_at__gte=day_start)
    by_event: dict[str, int] = {}
    for ev in qs.filter(delivered_telegram=True, suppressed=False).values_list("event_type", flat=True):
        by_event[ev] = by_event.get(ev, 0) + 1
    return {
        "notifications_enabled": get_organic_notifications_enabled(workspace),
        "total_recorded": qs.count(),
        "total_delivered": qs.filter(delivered_telegram=True, suppressed=False).count(),
        "total_suppressed": qs.filter(suppressed=True).count(),
        "today_delivered": today_qs.filter(delivered_telegram=True, suppressed=False).count(),
        "today_suppressed": today_qs.filter(suppressed=True).count(),
        "by_event": by_event,
        "date_ist": now_ist.date().isoformat(),
    }


def _organic_render_generation(post: OrganicContentPost) -> str:
    """Stable identifier for the current rendered media generation of an organic post."""
    urls = [str(u).strip() for u in (post.media_urls or []) if str(u).strip()]
    if not urls:
        return f"retry-{int(post.retry_count or 0)}"
    digest = hashlib.sha256("|".join(urls).encode("utf-8")).hexdigest()[:16]
    return f"media-{digest}"


def _mark_organic_notification_sent(post: OrganicContentPost, key: str) -> None:
    """Persist a notification marker into diagnostics['notifications'] without clobbering sibling keys."""
    if not getattr(post, "pk", None):
        return
    ts = timezone.now().isoformat()
    with transaction.atomic():
        locked = (
            OrganicContentPost.objects.select_for_update()
            .filter(pk=post.pk)
            .first()
        )
        if not locked:
            return
        diag = dict(locked.diagnostics) if isinstance(locked.diagnostics, dict) else {}
        notified = dict(diag.get("notifications") or {})
        notified[key] = ts
        diag["notifications"] = notified
        locked.diagnostics = diag
        locked.save(update_fields=["diagnostics", "updated_at"])
        post.diagnostics = diag


def _was_organic_notification_sent(post: OrganicContentPost, key: str) -> bool:
    diag = post.diagnostics if isinstance(post.diagnostics, dict) else {}
    notified = diag.get("notifications") if isinstance(diag.get("notifications"), dict) else {}
    if notified.get(key):
        return True
    if getattr(post, "pk", None):
        raw_db = (
            OrganicContentPost.objects.filter(pk=post.pk)
            .values_list("diagnostics", flat=True)
            .first()
        )
        if isinstance(raw_db, dict) and isinstance(raw_db.get("notifications"), dict):
            return bool(raw_db["notifications"].get(key))
    return False


def _has_legacy_organic_notification(
    workspace: Workspace,
    *,
    organic_post: OrganicContentPost | None = None,
    legacy_diag_keys: tuple[str, ...] = (),
    legacy_title_markers: tuple[str, ...] = (),
    legacy_exact_title: str = "",
) -> bool:
    """Detect already-delivered pre-ledger notifications so deployment never replays old messages."""
    if organic_post is not None and legacy_diag_keys:
        diag = organic_post.diagnostics if isinstance(organic_post.diagnostics, dict) else {}
        db_diag: dict[str, Any] = {}
        if getattr(organic_post, "pk", None):
            raw_db = (
                OrganicContentPost.objects.filter(pk=organic_post.pk)
                .values_list("diagnostics", flat=True)
                .first()
            )
            if isinstance(raw_db, dict):
                db_diag = raw_db
        notified = {
            **(db_diag.get("notifications") if isinstance(db_diag.get("notifications"), dict) else {}),
            **(diag.get("notifications") if isinstance(diag.get("notifications"), dict) else {}),
        }
        if any(notified.get(k) for k in legacy_diag_keys):
            return True

    if legacy_exact_title:
        return Notification.objects.filter(
            workspace=workspace,
            event_type="organic.autopilot",
            delivered_telegram=True,
            title=legacy_exact_title[:180],
        ).exists()

    if organic_post is not None and legacy_title_markers:
        qs = Notification.objects.filter(
            workspace=workspace,
            event_type="organic.autopilot",
            delivered_telegram=True,
        )
        title_snippet = (organic_post.topic_title or "").strip()[:80]
        first_media = str((organic_post.media_urls or [""])[0]).strip()
        short_id = str(organic_post.id)[:8]
        for notif in qs.order_by("-created_at")[:200]:
            if not any(marker in (notif.title or "") for marker in legacy_title_markers):
                continue
            msg = notif.message or ""
            if (
                (title_snippet and title_snippet in msg)
                or (first_media and first_media in msg)
                or (short_id and short_id in msg)
            ):
                return True
    return False


def _send_organic_notification_once(
    workspace: Workspace,
    *,
    event_type: str,
    dedupe_key: str,
    title: str,
    message: str,
    severity: str = "info",
    organic_post: OrganicContentPost | None = None,
    render_generation: str = "",
    legacy_diag_keys: tuple[str, ...] = (),
    legacy_title_markers: tuple[str, ...] = (),
    legacy_exact_title: str = "",
    media_urls: list[str] | None = None,
    media_format: str = "",
) -> dict[str, Any]:
    """Atomically claim a notification slot and send Telegram at most once across workers & restarts."""
    safe_event = str(event_type or "generic")[:48]
    safe_gen = str(render_generation or "")[:80]
    safe_key = str(dedupe_key)[:200]
    safe_title = str(title)[:180]

    # Atomically reserve the unique dedupe_key so concurrent ticks/workers cannot both send.
    ledger = None
    created = False
    for attempt in range(5):
        try:
            with transaction.atomic():
                ledger, created = OrganicNotificationDelivery.objects.get_or_create(
                    dedupe_key=safe_key,
                    defaults={
                        "workspace": workspace,
                        "organic_post": organic_post,
                        "event_type": safe_event,
                        "render_generation": safe_gen,
                        "title": safe_title,
                        "delivered_telegram": False,
                        "suppressed": False,
                    },
                )
            break
        except IntegrityError:
            return {"claimed": False, "delivered": False, "suppressed": True, "reason": "duplicate_key"}
        except OperationalError:
            if attempt == 4:
                return {"claimed": False, "delivered": False, "suppressed": True, "reason": "db_locked"}
            sleep(0.02 * (attempt + 1))

    if not created:
        return {"claimed": False, "delivered": False, "suppressed": True, "reason": "already_recorded"}

    # Recognize pre-existing delivered alerts from before ledger deployment without replaying them.
    # Only run legacy detection if this post has no prior ledger record for the same event_type,
    # so a legitimate future re-render with new media URLs still sends one fresh preview alert.
    has_prior_ledger_for_post = bool(
        organic_post is not None
        and OrganicNotificationDelivery.objects.filter(
            organic_post=organic_post,
            event_type=safe_event,
        )
        .exclude(pk=ledger.pk)
        .exists()
    )
    if not has_prior_ledger_for_post and _has_legacy_organic_notification(
        workspace,
        organic_post=organic_post,
        legacy_diag_keys=legacy_diag_keys,
        legacy_title_markers=legacy_title_markers,
        legacy_exact_title=legacy_exact_title,
    ):
        ledger.delivered_telegram = True
        ledger.suppressed = True
        ledger.save(update_fields=["delivered_telegram", "suppressed", "updated_at"])
        if organic_post is not None:
            _mark_organic_notification_sent(organic_post, safe_event)
        return {"claimed": True, "delivered": False, "suppressed": True, "reason": "legacy_already_delivered"}

    # Respect workspace Telegram mute preference for Organic alerts only.
    if not get_organic_notifications_enabled(workspace):
        ledger.delivered_telegram = False
        ledger.suppressed = True
        ledger.save(update_fields=["delivered_telegram", "suppressed", "updated_at"])
        Notification.objects.create(
            workspace=workspace,
            event_type="organic.autopilot",
            severity=severity,
            title=safe_title,
            message=message,
            delivered_telegram=False,
        )
        if organic_post is not None:
            _mark_organic_notification_sent(organic_post, safe_event)
        return {"claimed": True, "delivered": False, "suppressed": True, "reason": "notifications_muted"}

    delivered = _notify_organic_event(
        workspace,
        safe_title,
        message,
        severity=severity,
        media_urls=media_urls,
        media_format=media_format,
    )
    ledger.delivered_telegram = delivered
    ledger.save(update_fields=["delivered_telegram", "updated_at"])
    if organic_post is not None:
        _mark_organic_notification_sent(organic_post, safe_event)
    return {"claimed": True, "delivered": delivered, "suppressed": False, "reason": "sent" if delivered else "send_failed"}


def _send_combined_preview_notification(workspace: Workspace, post: OrganicContentPost) -> dict[str, Any]:
    """Emit a single combined Render Completed + downloadable Preview notification per post and render generation."""
    if not post.media_urls:
        return {"claimed": False, "delivered": False, "suppressed": True, "reason": "no_media"}
    render_gen = _organic_render_generation(post)
    preview_url = str(post.media_urls[0])
    mode_line = (
        "DRY_RUN — Preview verified (not published to Instagram)."
        if post.is_dry_run
        else "Ready for scheduled live publishing."
    )
    diag = post.diagnostics if isinstance(post.diagnostics, dict) else {}
    v2_renderer = diag.get("v2_renderer") if isinstance(diag.get("v2_renderer"), dict) else {}
    v2_audio = diag.get("v2_audio") if isinstance(diag.get("v2_audio"), dict) else {}
    v2_media = diag.get("v2_media") if isinstance(diag.get("v2_media"), dict) else {}

    req_renderer = str(
        diag.get("requested_renderer_version")
        or v2_renderer.get("requested_version")
        or DEFAULT_ORGANIC_RENDERER_VERSION
    )
    exec_renderer = str(
        diag.get("executed_renderer_version")
        or v2_renderer.get("version")
        or DEFAULT_ORGANIC_RENDERER_VERSION
    )
    style_id = str(
        diag.get("style_id")
        or diag.get("design_style")
        or v2_renderer.get("style_id")
        or ""
    )
    res_label = (
        f"{post.media_width}x{post.media_height}"
        if post.media_width and post.media_height
        else "1080x1920" if post.content_format == OrganicContentPost.Format.REEL else "1080x1350"
    )
    score_line = f"Quality: {post.quality_score}/100 | {res_label}"
    if post.content_format == OrganicContentPost.Format.REEL and post.duration_seconds:
        score_line += f" | {post.duration_seconds:.1f}s"

    renderer_line = f"Renderer: {exec_renderer} (requested: {req_renderer})" + (
        f" | Style: {style_id}" if style_id else ""
    )

    tts_info = v2_audio.get("tts") if isinstance(v2_audio.get("tts"), dict) else {}
    voice_bits: list[str] = []
    if tts_info.get("provider"):
        voice_bits.append(f"Voice: {tts_info.get('provider')}")
    if diag.get("audio_verified") is True:
        voice_bits.append("Audio OK")
    elif diag.get("audio_verified") is False:
        voice_bits.append("Audio Check Failed")
    if diag.get("subtitle_verified") is True:
        voice_bits.append("Subtitles Synced")
    elif diag.get("subtitle_verified") is False:
        voice_bits.append("Subtitle Sync Failed")

    counts = (
        diag.get("media_source_counts")
        if isinstance(diag.get("media_source_counts"), dict)
        else (v2_media.get("counts") if isinstance(v2_media.get("counts"), dict) else {})
    )
    unique_media = diag.get("unique_media_count")
    if unique_media is None:
        unique_media = counts.get("unique_media") or len(v2_media.get("used_asset_ids") or [])
    if counts:
        stock_n = int(counts.get("stock", 0)) + int(counts.get("workspace", 0))
        src_parts = [
            f"{label}:{int(counts.get(key, 0))}"
            for key, label in (
                ("workspace", "Workspace"),
                ("wikimedia_commons", "Wikimedia"),
                ("openverse", "Openverse"),
                ("pexels", "Pexels"),
                ("pixabay", "Pixabay"),
            )
            if int(counts.get(key, 0) or 0) > 0
        ]
        src_summary = f" [{', '.join(src_parts)}]" if src_parts else ""
        renderer_line += f" | Visuals: {unique_media or stock_n} unique ({stock_n} real, {int(counts.get('illustration', 0))} illust.){src_summary}"
    retry_reason = str(diag.get("retry_reason") or "").strip()
    retry_line = f"Retry reason: {retry_reason}\n" if retry_reason else ""
    if voice_bits:
        score_line += " | " + " | ".join(voice_bits)

    credit_items: list[str] = []
    seen_credits: set[str] = set()
    for attr in v2_media.get("attributions") or []:
        if not isinstance(attr, dict):
            continue
        src = str(attr.get("source") or "").strip().lower()
        if src not in ("wikimedia_commons", "openverse"):
            continue
        creator = str(attr.get("creator") or "").strip()[:36]
        lic = str(attr.get("license") or "").strip()[:28]
        src_label = "Wikimedia Commons" if src == "wikimedia_commons" else "Openverse"
        token = f"{creator} ({src_label}, {lic})" if creator else f"{src_label} ({lic})"
        if token not in seen_credits:
            seen_credits.add(token)
            credit_items.append(token)
        if len(credit_items) >= 3:
            break
    credit_line = f"Credit: {'; '.join(credit_items)}\n" if credit_items else ""

    return _send_organic_notification_once(
        workspace,
        event_type="render_completed_preview",
        dedupe_key=f"organic:{workspace.id}:{post.id}:render_completed_preview:{render_gen}",
        title=f"Organic {post.content_format.title()} Ready (Preview)",
        message=(
            f"{post.topic_title} ({post.language.upper()}) [{str(post.id)[:8]}]\n"
            f"{score_line}\n"
            f"{renderer_line}\n"
            f"{retry_line}"
            f"{credit_line}"
            f"{mode_line}\n"
            f"Download: {preview_url}\n"
            f"Regenerate: /regenerate {str(post.id)[:8]}"
        ),
        severity="success",
        organic_post=post,
        render_generation=render_gen,
        legacy_diag_keys=("render_completed", "dry_run_ready", "render_completed_preview"),
        legacy_title_markers=("Render Completed", "Ready (DRY_RUN)", "Ready (Preview)"),
        media_urls=[str(u) for u in (post.media_urls or []) if str(u).strip()],
        media_format=str(post.media_format or ""),
    )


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
    diag = post.diagnostics if isinstance(post.diagnostics, dict) else {}
    req_renderer = str(diag.get("requested_renderer_version") or DEFAULT_ORGANIC_RENDERER_VERSION)
    res = _send_organic_notification_once(
        post.workspace,
        event_type="render_started",
        dedupe_key=f"organic:{post.workspace_id}:{post.id}:render_started:{job_id}",
        title=f"Organic {post.content_format.title()} Rendering Started",
        message=(
            f"{post.topic_title} ({post.language.upper()})\n"
            f"Renderer: {req_renderer} | Workflow: {workflow}\n"
            f"Job ID: {job_id}"
        ),
        severity="info",
        organic_post=post,
        render_generation=f"job-{job_id}"[:80],
        legacy_diag_keys=(f"render_started:{job_id}",),
        legacy_title_markers=("Rendering Started",),
    )
    return bool(res.get("delivered"))


def _queue_organic_render_job(
    post: OrganicContentPost,
    *,
    allow_retry_suffix: bool = False,
    requested_renderer: str | None = None,
    retry_reason: str = "",
) -> AutomationJob | None:
    cfg = OrganicContentConfig.objects.filter(workspace=post.workspace).first()
    prefs = ensure_effective_organic_preferences(cfg, persist=bool(cfg)) if cfg else dict(DEFAULT_ORGANIC_PREFERENCES)
    selection = resolve_organic_renderer_selection(
        config=cfg,
        preferences=prefs,
        requested_renderer=requested_renderer,
    )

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
        if existing_active.status == AutomationJob.Status.QUEUED:
            cur_pay = dict(existing_active.payload or {})
            if cur_pay.get("renderer_version") != selection["requested_renderer_version"]:
                cur_pay["renderer_version"] = selection["requested_renderer_version"]
                cur_pay["executed_renderer_target"] = selection["executed_renderer_version"]
                cur_pay["rendering_preferences"] = prefs
                existing_active.payload = cur_pay
                existing_active.save(update_fields=["payload", "updated_at"])
        return existing_active

    diag = dict(post.diagnostics) if isinstance(post.diagnostics, dict) else {}
    diag["requested_renderer_version"] = selection["requested_renderer_version"]
    if retry_reason:
        diag["retry_reason"] = retry_reason
    post.diagnostics = diag
    post.save(update_fields=["diagnostics", "updated_at"])

    regen_num = int(diag.get("regeneration_count") or 0)
    is_dry_regen = bool(post.is_dry_run and retry_reason in ("regeneration", "manual_retry"))
    idem_key = f"organic_render:{post.id}"
    if allow_retry_suffix and post.retry_count > 0:
        idem_key = f"organic_render:{post.id}:r{post.retry_count}"
    job_payload: dict[str, Any] = {
        "mode": "organic",
        "organic_post_id": str(post.id),
        "content_format": post.content_format,
        "language": post.language,
        "category": post.category,
        "renderer_version": selection["requested_renderer_version"],
        "executed_renderer_target": selection["executed_renderer_version"],
        "rendering_preferences": prefs,
        "retry_reason": retry_reason,
        "is_dry_run_regeneration": is_dry_regen,
    }
    if regen_num > 0:
        job_payload["regeneration_count"] = regen_num
        job_payload["generation_number"] = regen_num

    job, _ = enqueue_job(
        workspace=post.workspace,
        job_type=job_type,
        idempotency_key=idem_key,
        payload=job_payload,
        max_retries=3,
    )
    # If an old failed/cancelled job matched the exact same idempotency_key, re-queue only if within retry bounds.
    if (
        job.status == AutomationJob.Status.FAILED
        and int(job.attempt_count or 0) < int(job.max_retries or 3)
        and allow_retry_suffix
    ):
        updated_payload = dict(job.payload or {})
        updated_payload["renderer_version"] = selection["requested_renderer_version"]
        updated_payload["executed_renderer_target"] = selection["executed_renderer_version"]
        updated_payload["rendering_preferences"] = prefs
        updated_payload["retry_reason"] = retry_reason or updated_payload.get("retry_reason") or "manual_retry"
        updated_payload["is_dry_run_regeneration"] = bool(
            post.is_dry_run and updated_payload["retry_reason"] in ("regeneration", "manual_retry")
        )
        if regen_num > 0:
            updated_payload["regeneration_count"] = regen_num
            updated_payload["generation_number"] = regen_num
        job.payload = updated_payload
        job.status = AutomationJob.Status.QUEUED
        job.scheduled_for = timezone.now() + timedelta(minutes=2 ** max(1, int(job.attempt_count or 1)))
        job.worker_id = ""
        job.lease_expires_at = None
        job.save(update_fields=["payload", "status", "scheduled_for", "worker_id", "lease_expires_at", "updated_at"])
    return job


def generate_organic_post(
    workspace: Workspace,
    *,
    content_format: str = "carousel",
    language: str = "en",
    preferred_category: str | None = None,
    v3_format: str | None = None,
    design_style: str | None = None,
    renderer_version: str | None = None,
    scheduled_for: datetime | None = None,
    slot_time_ist: str = "",
    idempotency_key: str | None = None,
    enqueue_render: bool = False,
) -> dict[str, Any]:
    """Generate a single original, duplicate-checked OrganicContentPost using V3 topic bank & preferences."""
    cfg = get_or_create_organic_config(workspace)
    prefs = ensure_effective_organic_preferences(cfg, persist=True)
    selection = resolve_organic_renderer_selection(
        config=cfg,
        preferences=prefs,
        requested_renderer=renderer_version,
    )

    if idempotency_key:
        existing = OrganicContentPost.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return {
                "ok": True,
                "created": False,
                "post": existing,
                "renderer_version": selection["requested_renderer_version"],
            }

    lookback_days = int(prefs.get("duplicate_lookback_days", 60) or 60)
    cutoff = timezone.now() - timedelta(days=lookback_days)
    recent_qs = list(
        OrganicContentPost.objects.filter(workspace=workspace, created_at__gte=cutoff).order_by("-created_at")[:250]
    )
    used_keys = {p.topic_key for p in recent_qs if p.topic_key}
    recent_captions = [p.caption for p in recent_qs[:50] if p.caption]
    recent_titles = [p.topic_title for p in recent_qs[:60] if p.topic_title]
    recent_hashes = {p.caption_hash for p in recent_qs if p.caption_hash}

    enabled_cats = prefs.get("enabled_categories") or list(ORGANIC_CATEGORIES)
    chosen_v3_fmt = v3_format
    if not chosen_v3_fmt and prefs.get("preferred_formats"):
        pref_fmts = list(prefs["preferred_formats"])
        if content_format == "reel":
            chosen_v3_fmt = "quick_explainer_reel"
        elif content_format == "image":
            chosen_v3_fmt = "single_insight_card"
        else:
            carousel_prefs = [f for f in pref_fmts if f not in ("quick_explainer_reel", "single_insight_card")]
            if carousel_prefs:
                chosen_v3_fmt = carousel_prefs[len(used_keys) % len(carousel_prefs)]

    style_choices = (
        [design_style.strip()]
        if isinstance(design_style, str) and design_style.strip()
        else prefs.get("preferred_design_styles")
    )

    topic = select_next_organic_topic(
        used_topic_keys=used_keys,
        preferred_category=preferred_category,
        enabled_categories=enabled_cats,
        recent_captions=recent_captions,
        recent_titles=recent_titles,
    )
    draft = build_organic_post_draft(
        topic=topic,
        language=language,
        content_format=content_format,
        v3_format=chosen_v3_fmt,
        preferred_design_styles=style_choices,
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
            v3_format=chosen_v3_fmt,
            preferred_design_styles=style_choices,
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
        diagnostics={
            "v3_format": draft.get("v3_format"),
            "design_style": draft.get("design_style"),
            "style_id": draft.get("design_style"),
            "requested_renderer_version": selection["requested_renderer_version"],
        },
        scheduled_for=scheduled_for,
        slot_time_ist=slot_time_ist,
        idempotency_key=final_idem,
        status=OrganicContentPost.Status.PREVIEW if draft["quality_passed"] else OrganicContentPost.Status.DRAFT,
        is_dry_run=is_dry,
    )

    render_job = None
    if enqueue_render and post.quality_passed:
        render_job = _queue_organic_render_job(
            post,
            requested_renderer=selection["requested_renderer_version"],
        )

    return {
        "ok": True,
        "created": True,
        "post": post,
        "render_job_id": str(render_job.id) if render_job else None,
        "renderer_version": selection["requested_renderer_version"],
    }


def ensure_daily_organic_plan(
    workspace: Workspace,
    *,
    target_date_ist: date | None = None,
    enqueue_render: bool = True,
) -> dict[str, Any]:
    """Idempotently plan daily Organic Content slots in Asia/Kolkata without exceeding daily quotas."""
    cfg = get_or_create_organic_config(workspace)
    prefs = normalize_organic_preferences(getattr(cfg, "preferences", None))
    now_ist = _get_ist_now()
    day = target_date_ist or now_ist.date()

    enabled_weekdays = set(prefs.get("enabled_weekdays") or [0, 1, 2, 3, 4, 5, 6])
    if day.weekday() not in enabled_weekdays:
        return {
            "date_ist": day.isoformat(),
            "planned_count": 0,
            "planned": [],
            "skipped": [{"reason": f"weekday_disabled ({day.strftime('%A')})"}],
        }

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
        plan_title = f"Organic Content Planned ({day.isoformat()} IST)"
        _send_organic_notification_once(
            workspace,
            event_type="daily_plan",
            dedupe_key=f"organic:{workspace.id}:daily_plan:{day.isoformat()}",
            title=plan_title,
            message="\n".join(summary_lines),
            severity="info",
            legacy_exact_title=plan_title,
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
    """Ensure eligible organic posts (including cooled-down WAITING_FOR_* posts) have an active render job."""
    now = timezone.now()
    waiting_posts = list(
        OrganicContentPost.objects.filter(
            workspace=workspace,
            quality_passed=True,
            status__in=[
                OrganicContentPost.Status.WAITING_FOR_PROVIDER,
                OrganicContentPost.Status.WAITING_FOR_QUOTA,
            ],
        ).order_by("next_eligible_at", "scheduled_for")[:10]
    )
    resumed_waiting: list[str] = []
    for wp in waiting_posts:
        if wp.next_eligible_at and wp.next_eligible_at > now:
            continue
        wp.status = OrganicContentPost.Status.PREVIEW
        wp.failure_classification = ""
        wp.next_eligible_at = None
        wp.save(update_fields=["status", "failure_classification", "next_eligible_at", "updated_at"])
        resumed_waiting.append(str(wp.id))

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
            status__in=[
                AutomationJob.Status.QUEUED,
                AutomationJob.Status.RUNNING,
                AutomationJob.Status.WAITING_FOR_PROVIDER,
                AutomationJob.Status.WAITING_FOR_QUOTA,
            ],
            payload__organic_post_id=str(post.id),
        ).exists()
        if has_active:
            continue
        # Reset stuck RENDERING status if no active worker job exists anymore.
        if post.status == OrganicContentPost.Status.RENDERING:
            post.status = OrganicContentPost.Status.PREVIEW
            post.save(update_fields=["status", "updated_at"])
        job = _queue_organic_render_job(
            post,
            allow_retry_suffix=True,
            retry_reason="recovery",
        )
        if job and job.status == AutomationJob.Status.QUEUED:
            requeued.append(str(job.id))
    return {
        "resumed_waiting_count": len(resumed_waiting),
        "requeued_count": len(requeued),
        "requeued_job_ids": requeued,
        "skipped": skipped,
    }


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
            res = _send_combined_preview_notification(workspace, post)
            if res.get("delivered"):
                sent += 1
        elif post.status == OrganicContentPost.Status.FAILED and post.last_error:
            retry_n = int(post.retry_count or 0)
            res = _send_organic_notification_once(
                workspace,
                event_type="render_failed",
                dedupe_key=f"organic:{workspace.id}:{post.id}:render_failed:{retry_n}",
                title=f"Organic {post.content_format.title()} Render Failed",
                message=f"{post.topic_title}\nReason: {post.last_error}",
                severity="warning",
                organic_post=post,
                render_generation=f"retry-{retry_n}",
                legacy_diag_keys=(f"render_failed:{retry_n}",),
                legacy_title_markers=("Render Failed",),
            )
            if res.get("delivered"):
                sent += 1
    return sent


def _notify_organic_event(
    workspace: Workspace,
    title: str,
    message: str,
    severity: str = "info",
    *,
    media_urls: list[str] | None = None,
    media_format: str = "",
) -> bool:
    delivered = False
    full_text = f"{title}\n{message}"
    valid_urls = [str(u).strip() for u in (media_urls or []) if str(u).strip().startswith("https://")]
    try:
        if valid_urls and media_format.lower() == "mp4":
            delivered = bool(send_workspace_telegram_video(workspace, valid_urls[0], full_text))
        elif valid_urls and media_format.lower() in ("jpg", "jpeg", "png"):
            delivered = bool(send_workspace_telegram_media_group(workspace, valid_urls, full_text))
        else:
            delivered = bool(send_workspace_telegram_message(workspace, full_text))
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
            # 0. Resume eligible waiting AutomationJobs cleanly before recovery/planning
            resume_waiting_jobs(now=now)

            # 1. Plan today's IST slots (and tomorrow's slots after 18:00 IST so media renders ahead of time).
            plan_res = ensure_daily_organic_plan(ws, target_date_ist=today_ist, enqueue_render=True)
            ws_res["planned"] = plan_res
            if now_ist.hour >= ADVANCE_PREP_HOUR_IST:
                ws_res["planned_tomorrow"] = ensure_daily_organic_plan(
                    ws, target_date_ist=tomorrow_ist, enqueue_render=True
                )

            # 2. Recover any pending/orphaned or cooled-down organic render jobs safely.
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
                    _send_organic_notification_once(
                        ws,
                        event_type="slot_expired",
                        dedupe_key=f"organic:{ws.id}:{post.id}:slot_expired:{today_ist.isoformat()}",
                        title=f"Organic {post.content_format.title()} Slot Expired",
                        message=f"{post.topic_title}\n{post.last_error}",
                        severity="warning",
                        organic_post=post,
                        legacy_title_markers=("Slot Expired",),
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
                    # Combined preview notification already handles Render Completed + DRY_RUN Ready once.
                    _send_combined_preview_notification(ws, post)
                else:
                    ws_res["published"].append(
                        {"id": str(post.id), "ok": pub_res.get("ok"), "platform_post_id": pub_res.get("platform_post_id")}
                    )
                    if pub_res.get("ok") and not post.telegram_notified:
                        ig_id = str(post.platform_post_id or "live")
                        _send_organic_notification_once(
                            ws,
                            event_type="publish_success",
                            dedupe_key=f"organic:{ws.id}:{post.id}:publish_success:{ig_id}",
                            title=f"Organic {post.content_format.title()} Published",
                            message=f"{post.topic_title}\nIG ID: {post.platform_post_id}\n{post.published_url}",
                            severity="success",
                            organic_post=post,
                            render_generation=_organic_render_generation(post),
                            legacy_title_markers=("Published",),
                        )
                        post.telegram_notified = True
                        post.save(update_fields=["telegram_notified", "updated_at"])
                    elif not pub_res.get("ok") and not pub_res.get("deferred"):
                        err_text = str(pub_res.get("error", ""))
                        err_hash = hashlib.sha256(err_text.encode("utf-8")).hexdigest()[:12]
                        _send_organic_notification_once(
                            ws,
                            event_type="publish_failed",
                            dedupe_key=f"organic:{ws.id}:{post.id}:publish_failed:{err_hash}",
                            title=f"Organic {post.content_format.title()} Publish Failed",
                            message=f"{post.topic_title}\nError: {err_text}",
                            severity="warning",
                            organic_post=post,
                            render_generation=_organic_render_generation(post),
                            legacy_title_markers=("Publish Failed",),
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
        job = _queue_organic_render_job(post, allow_retry_suffix=True, retry_reason="manual_retry") if gate["passed"] else None
        job_payload = (job.payload if job and isinstance(job.payload, dict) else {})
        return {
            "ok": True,
            "action": "requeued_render",
            "post_id": str(post.id),
            "render_job_id": str(job.id) if job else None,
            "renderer_version": job_payload.get("renderer_version") or DEFAULT_ORGANIC_RENDERER_VERSION,
        }

    post.status = OrganicContentPost.Status.READY
    post.last_error = ""
    post.save(update_fields=["status", "last_error", "updated_at"])
    pub_res = publish_organic_post_to_instagram(post)
    return {"ok": bool(pub_res.get("ok")), "action": "retry_publish", "post_id": str(post.id), **pub_res}


def regenerate_organic_post(
    workspace: Workspace,
    id_or_prefix: str,
    *,
    actor=None,
    renderer_version: str | None = None,
) -> dict[str, Any]:
    """Queue a fresh Organic Content render with rotated style/layout while archiving previous media & history."""
    token = (id_or_prefix or "").strip().lower()
    if not token:
        return {"ok": False, "error": "Provide a post ID or prefix."}
    matches = [
        p
        for p in OrganicContentPost.objects.filter(workspace=workspace).order_by("-created_at")[:120]
        if str(p.id).lower().startswith(token)
    ]
    if not matches:
        return {"ok": False, "error": f"No organic post found matching '{id_or_prefix}'."}

    post = matches[0]
    if post.status == OrganicContentPost.Status.PUBLISHED and post.platform_post_id:
        return {"ok": False, "error": "Cannot regenerate a post that is already live-published to Instagram."}

    cfg = get_or_create_organic_config(workspace)
    prefs = ensure_effective_organic_preferences(cfg, persist=True)
    selection = resolve_organic_renderer_selection(
        config=cfg,
        preferences=prefs,
        requested_renderer=renderer_version,
    )
    req_renderer = selection["requested_renderer_version"]

    with transaction.atomic():
        locked = OrganicContentPost.objects.select_for_update().get(pk=post.pk)
        diag = dict(locked.diagnostics) if isinstance(locked.diagnostics, dict) else {}
        history = list(diag.get("media_history") or [])
        if locked.media_urls:
            history.append(
                {
                    "archived_at": timezone.now().isoformat(),
                    "media_urls": list(locked.media_urls),
                    "media_format": locked.media_format,
                    "duration_seconds": locked.duration_seconds,
                    "quality_score": locked.quality_score,
                    "quality_passed": locked.quality_passed,
                    "requested_renderer_version": diag.get("requested_renderer_version"),
                    "executed_renderer_version": diag.get("executed_renderer_version") or (diag.get("v2_renderer") or {}).get("version"),
                    "style_id": diag.get("style_id") or (diag.get("v2_renderer") or {}).get("style_id"),
                    "media_source_counts": diag.get("media_source_counts") or (diag.get("v2_media") or {}).get("counts") or {},
                    "unique_media_count": diag.get("unique_media_count"),
                    "duplicate_rejections": diag.get("duplicate_rejections"),
                    "quality_results": diag.get("quality_results") or diag.get("v2_quality") or {},
                    "audio_verified": diag.get("audio_verified"),
                    "subtitle_verified": diag.get("subtitle_verified"),
                    "render_duration": diag.get("render_duration"),
                    "worker_id": diag.get("worker_id"),
                    "retry_reason": diag.get("retry_reason"),
                    "v2_renderer": diag.get("v2_renderer") or {},
                    "v2_media": diag.get("v2_media") or {},
                    "v2_audio": diag.get("v2_audio") or {},
                    "v2_quality": diag.get("v2_quality") or {},
                }
            )
        diag["media_history"] = history[-10:]
        regen_count = int(diag.get("regeneration_count") or 0) + 1
        diag["regeneration_count"] = regen_count
        diag["requested_renderer_version"] = req_renderer
        diag["retry_reason"] = "regeneration"

        # Rotate editorial design style and slide layouts for a genuinely refreshed visual preview.
        style_ids = [s["id"] for s in DESIGN_STYLES]
        prev_style = None
        slides = [dict(s) for s in (locked.script_slides or []) if isinstance(s, dict)]
        if slides and slides[0].get("design_style"):
            prev_style = slides[0]["design_style"]
        if prev_style in style_ids:
            next_style = style_ids[(style_ids.index(prev_style) + 1) % len(style_ids)]
        else:
            next_style = style_ids[regen_count % len(style_ids)]
        diag["design_style"] = next_style
        diag["style_id"] = next_style

        if slides:
            total = len(slides)
            for idx, s in enumerate(slides):
                s["design_style"] = next_style
                if locked.content_format == OrganicContentPost.Format.CAROUSEL and 0 < idx < total - 1:
                    s["layout"] = CAROUSEL_CONTENT_LAYOUTS[(idx + regen_count) % len(CAROUSEL_CONTENT_LAYOUTS)]
            locked.script_slides = slides

        locked.diagnostics = diag
        locked.status = OrganicContentPost.Status.PREVIEW
        locked.last_error = ""
        locked.retry_count = 0
        locked.save(
            update_fields=["script_slides", "diagnostics", "status", "last_error", "retry_count", "updated_at"]
        )

    job_type = (
        AutomationJob.JobType.RENDER_VIDEO
        if locked.content_format == OrganicContentPost.Format.REEL
        else AutomationJob.JobType.RENDER_IMAGE
    )
    job, _ = enqueue_job(
        workspace=workspace,
        job_type=job_type,
        idempotency_key=f"organic_regen:{locked.id}:{uuid4().hex[:8]}",
        payload={
            "mode": "organic",
            "organic_post_id": str(locked.id),
            "content_format": locked.content_format,
            "language": locked.language,
            "category": locked.category,
            "design_style": next_style,
            "renderer_version": req_renderer,
            "executed_renderer_target": selection["executed_renderer_version"],
            "rendering_preferences": prefs,
            "regenerate": True,
            "regeneration_count": regen_count,
            "generation_number": regen_count,
            "retry_reason": "regeneration",
            "is_dry_run_regeneration": bool(locked.is_dry_run),
        },
        max_retries=3,
    )
    superseded_jobs = supersede_older_queued_organic_jobs(
        workspace=workspace,
        organic_post_id=str(locked.id),
        winner_job_id=str(job.id),
        reason="superseded_by_newer_generation",
    )
    AuditLog.objects.create(
        workspace=workspace,
        actor=actor if actor is not None and getattr(actor, "is_authenticated", False) else None,
        action="automation.organic.regenerated",
        resource_type="OrganicContentPost",
        resource_id=str(locked.id),
        summary=f"Queued {req_renderer} regeneration #{regen_count} (style={next_style}) preserving {len(history)} archived media version(s).",
        metadata={
            "job_id": str(job.id),
            "design_style": next_style,
            "archived_versions": len(history),
            "renderer_version": req_renderer,
            "regeneration_count": regen_count,
            "superseded_jobs_count": len(superseded_jobs),
        },
    )
    return {
        "ok": True,
        "post_id": str(locked.id),
        "short_id": str(locked.id)[:8],
        "render_job_id": str(job.id),
        "design_style": next_style,
        "regeneration_count": regen_count,
        "archived_versions": len(history),
        "renderer_version": req_renderer,
        "executed_renderer_target": selection["executed_renderer_version"],
        "retry_reason": "regeneration",
        "superseded_jobs_count": len(superseded_jobs),
    }


def serialize_organic_config(cfg: OrganicContentConfig) -> dict[str, Any]:
    gates = _get_server_live_gates()
    prefs = ensure_effective_organic_preferences(cfg, persist=True)
    selection = resolve_organic_renderer_selection(config=cfg, preferences=prefs)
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
        "renderer_version": selection["requested_renderer_version"],
        "executed_renderer_version": selection["executed_renderer_version"],
        "preferences": prefs,
        "catalog": {
            "categories": list(ORGANIC_CATEGORIES),
            "v3_formats": list(V3_CONTENT_FORMATS),
            "design_styles": [s["id"] for s in DESIGN_STYLES],
            "renderer_versions": ["organic-v3", "organic-v2", "organic-v1"],
        },
        "last_planned_date_ist": cfg.last_planned_date_ist.isoformat() if cfg.last_planned_date_ist else None,
        "last_run_at": cfg.last_run_at.isoformat() if cfg.last_run_at else None,
        "last_error": cfg.last_error,
        "notifications_enabled": get_organic_notifications_enabled(cfg.workspace),
        "server_gates": gates,
    }


def serialize_organic_post(post: OrganicContentPost) -> dict[str, Any]:
    diag = post.diagnostics if isinstance(post.diagnostics, dict) else {}
    v2_renderer = diag.get("v2_renderer") if isinstance(diag.get("v2_renderer"), dict) else {}
    v2_media = diag.get("v2_media") if isinstance(diag.get("v2_media"), dict) else {}
    media_counts = (
        diag.get("media_source_counts")
        if isinstance(diag.get("media_source_counts"), dict)
        else (v2_media.get("counts") if isinstance(v2_media.get("counts"), dict) else {})
    )
    unique_media = diag.get("unique_media_count")
    if unique_media is None:
        unique_media = media_counts.get("unique_media")
        if unique_media is None and isinstance(v2_media.get("used_asset_ids"), list):
            unique_media = len(v2_media["used_asset_ids"])
    publishing_status = (
        "published_live"
        if post.status == OrganicContentPost.Status.PUBLISHED and not post.is_dry_run
        else ("dry_run_preview" if post.is_dry_run else post.status)
    )
    return {
        "id": str(post.id),
        "short_id": str(post.id)[:8],
        "topic_key": post.topic_key,
        "topic_title": post.topic_title,
        "category": post.category,
        "language": post.language,
        "content_format": post.content_format,
        "v3_format": diag.get("v3_format") or "",
        "requested_renderer_version": diag.get("requested_renderer_version") or DEFAULT_ORGANIC_RENDERER_VERSION,
        "executed_renderer_version": diag.get("executed_renderer_version") or v2_renderer.get("version") or "",
        "style_id": diag.get("style_id") or diag.get("design_style") or v2_renderer.get("style_id") or "",
        "media_source_counts": media_counts,
        "unique_media_count": unique_media,
        "duplicate_rejections": diag.get("duplicate_rejections", media_counts.get("duplicate_rejections", 0)),
        "audio_verified": diag.get("audio_verified"),
        "subtitle_verified": diag.get("subtitle_verified"),
        "render_duration": diag.get("render_duration", v2_renderer.get("execution_seconds")),
        "worker_id": diag.get("worker_id") or v2_renderer.get("worker_id") or "",
        "retry_reason": diag.get("retry_reason") or "",
        "publishing_status": publishing_status,
        "regeneration_count": int(diag.get("regeneration_count") or 0),
        "archived_versions_count": len(diag.get("media_history") or []) if isinstance(diag.get("media_history"), list) else 0,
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
        "failure_classification": getattr(post, "failure_classification", "") or "",
        "next_eligible_at": post.next_eligible_at.isoformat() if getattr(post, "next_eligible_at", None) else None,
        "is_dry_run": post.is_dry_run,
        "retry_count": post.retry_count,
        "meta_creation_id": post.meta_creation_id,
        "meta_container_status": post.meta_container_status,
        "platform_post_id": post.platform_post_id,
        "published_url": post.published_url,
        "published_at": post.published_at.isoformat() if post.published_at else None,
        "last_error": post.last_error,
        "diagnostics": diag,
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
