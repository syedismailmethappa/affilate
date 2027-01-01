"""AffiliatePilot AI — Full Autopilot V6 Orchestrator (Affiliate Link Only Workflow).

The owner's only required daily manual task is submitting product-specific affiliate links
(via Telegram reply or `/addproduct <affiliate_url>`). When Autopilot V6 is enabled, all
downstream stages run automatically with strict safety, media-rights, zero-scraping, and
zero-migration guarantees:

1. Automatic Product Research (06:00, 12:00, 18:00 IST) -> Telegram opportunities.
2. Telegram Affiliate Link Intake -> shortlink SSRF expansion, tag preservation, ASIN extraction.
3. Automatic Product Info Acquisition -> authorized APIs/feeds only (never scrapes Amazon).
4. Automatic Product Media Acquisition -> authorized/licensed media only; cutout iff allow_modification=True;
   auto-skips + notifies Telegram if authorized media or verified specs are unavailable.
5. Automatic Product Validation -> replaces per-product manual approval ONLY when owner-enabled
   Autopilot V6 is active; logs automated policy decision in AuditLog (never falsely as human approval).
6. Automatic Image & Cinematic Music-Only Reel Generation -> 15 Unified Graphic-to-Video templates.
7. Automatic Bilingual EN + TA Caption Generation -> Gemini free tier + deterministic factual fallback.
8. Automatic Content Quality Gate -> verifies render, product image, non-blank Reel, safe areas,
   affiliate link, disclosures, media & music rights before scheduling.
9. Automatic Incremental Campaign Scheduling -> Today & Tomorrow IST slots respecting 6 img / 2 reel caps.
10. Automatic Live Instagram Publishing -> strictly requires explicit one-time owner live authorization,
    `execution_mode == 'autopilot_live'`, all server/workspace gates open, and `global_pause == False`.
    Never silently converts existing `is_dry_run=True` posts to live.
11. Automatic Storefront & AffiliateLink Tracking -> preserves owner's exact affiliate tag.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
import json
import re
from typing import Any
import uuid
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.accounts.models import AuditLog, BrandKit, Workspace
from apps.analytics.models import ClickEvent, CommissionRecord, Notification
from apps.analytics.services import send_workspace_telegram_message
from apps.commerce.connectors.amazon_creators import (
    AmazonCreatorsApiClient,
    AmazonCreatorsConfig,
)
from apps.commerce.discovery import ensure_trackable_affiliate_link
from apps.commerce.discovery_v2 import (
    DISCOVERY_V2_CATEGORY_MAP,
    infer_v2_category_slug,
    is_blocked_amazon_media_url,
    verify_media_identity_and_quality,
)
from apps.commerce.models import AffiliateAccount, AffiliateLink, Product, ProductMedia, ProductPriceHistory
from apps.content.models import ContentDraft, MediaAsset, VideoProject
from apps.content.services.gemini_service import (
    append_affiliate_disclosure,
    generate_marketing_content,
)
from apps.core.security import sanitize_error_message, validate_safe_external_url
from apps.media_pipeline.background_engine import select_background_preset
from apps.media_pipeline.cinematic_storyboard import RENDERER_VERSION as CINEMATIC_RENDERER_VERSION
from apps.media_pipeline.motion_engine import select_motion_style
from apps.media_pipeline.templates_library import (
    resolve_cinematic_template,
    select_graphic_video_template_for_product,
)
from .free_tier import check_free_tier_quota_for_generation, get_free_tier_usage_summary
from .models import AutomationJob, PublishedPost, PublishingSlot, ScheduledPost
from .queue import (
    build_bounded_idempotency_key,
    count_active_scheduled_posts,
    enqueue_job,
    find_duplicate_active_render_job,
    get_cancelled_post_ids_for_workspace,
    get_workspace_publishing_safeguards,
    is_live_publishing_allowed,
    seed_default_schedule,
)

IST = ZoneInfo("Asia/Kolkata")
DRY_RUN_SIMULATED_PREFIX = "DRY_RUN_SIMULATED:"

AUTOPILOT_V6_MODES = ("manual", "auto_dry_run", "autopilot_live")
LIVE_AUTH_CONFIRM_PHRASE = "ENABLE LIVE AUTOPILOT"

ACTION_V6_CONFIG_UPDATED = "autopilot_v6.config.updated"
ACTION_V6_LIVE_AUTHORIZED = "autopilot_v6.live_authorized"
ACTION_V6_PRODUCT_AUTO_VALIDATED = "autopilot_v6.product.auto_validated"
ACTION_V6_PRODUCT_AUTO_SKIPPED = "autopilot_v6.product.auto_skipped"
ACTION_V6_QUALITY_GATE_PASSED = "autopilot_v6.content.quality_gate_passed"
ACTION_V6_QUALITY_GATE_FAILED = "autopilot_v6.content.quality_gate_failed"
ACTION_V6_AUTO_SCHEDULED = "autopilot_v6.post.auto_scheduled"
ACTION_V6_AUTO_PUBLISHED_LIVE = "autopilot_v6.post.auto_published_live"
ACTION_V6_RECOVERY_EXECUTED = "autopilot_v6.recovery.executed"

OUTCOME_AUTOMATICALLY_SCHEDULED = "automatically_scheduled"
OUTCOME_DAILY_QUOTA_REACHED = "daily_quota_reached"
OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY = "product_already_scheduled_for_day"
OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE = "deferred_to_next_eligible_date"
OUTCOME_QUALITY_VALIDATION_BLOCKED = "quality_validation_blocked"
OUTCOME_RECOVERY_FAILED = "recovery_failed"

SCHEDULING_OUTCOME_LABELS: dict[str, str] = {
    OUTCOME_AUTOMATICALLY_SCHEDULED: "Automatically scheduled",
    OUTCOME_DAILY_QUOTA_REACHED: "Daily quota reached",
    OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY: "Product already scheduled for that day",
    OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE: "Deferred to next eligible date",
    OUTCOME_QUALITY_VALIDATION_BLOCKED: "Quality validation blocked",
    OUTCOME_RECOVERY_FAILED: "Recovery failed",
}


def _empty_reason_counts() -> dict[str, int]:
    return {key: 0 for key in SCHEDULING_OUTCOME_LABELS}

DEFAULT_AUTOPILOT_V6_CONFIG: dict[str, Any] = {
    "enabled": False,
    "execution_mode": "manual",  # "manual" | "auto_dry_run" | "autopilot_live"
    "auto_onboard_from_telegram": True,
    "auto_fetch_catalog_info": True,
    "auto_fetch_authorized_media": True,
    "auto_validate_products": True,
    "auto_generate_media_and_copy": True,
    "auto_quality_gate": True,
    "auto_schedule_incremental": True,
    "auto_add_to_storefront": True,
    "live_authorized": {
        "authorized": False,
        "authorized_by": None,
        "authorized_by_id": None,
        "authorized_at": None,
        "confirmation_phrase": "",
    },
}


def _ist_now() -> datetime:
    return timezone.now().astimezone(IST)


def _get_or_create_brand_kit(workspace: Workspace) -> BrandKit:
    brand, _ = BrandKit.objects.get_or_create(
        workspace=workspace,
        defaults={"store_name": workspace.name},
    )
    return brand


def get_autopilot_v6_config(workspace: Workspace | None) -> dict[str, Any]:
    """Read workspace Full Autopilot V6 configuration from BrandKit.social_links without migrations."""
    cfg = json.loads(json.dumps(DEFAULT_AUTOPILOT_V6_CONFIG))
    if not workspace:
        return cfg

    brand = BrandKit.objects.filter(workspace=workspace).first()
    raw = (
        brand.social_links.get("autopilot_v6")
        if brand and isinstance(brand.social_links, dict)
        else None
    )
    if isinstance(raw, dict):
        if isinstance(raw.get("enabled"), bool):
            cfg["enabled"] = raw["enabled"]
        mode = str(raw.get("execution_mode") or "").strip().lower()
        if mode in AUTOPILOT_V6_MODES:
            cfg["execution_mode"] = mode
        for flag in (
            "auto_onboard_from_telegram",
            "auto_fetch_catalog_info",
            "auto_fetch_authorized_media",
            "auto_validate_products",
            "auto_generate_media_and_copy",
            "auto_quality_gate",
            "auto_schedule_incremental",
            "auto_add_to_storefront",
        ):
            if isinstance(raw.get(flag), bool):
                cfg[flag] = raw[flag]
        la = raw.get("live_authorized")
        if isinstance(la, dict):
            cfg["live_authorized"] = {
                "authorized": bool(la.get("authorized")),
                "authorized_by": la.get("authorized_by"),
                "authorized_by_id": la.get("authorized_by_id"),
                "authorized_at": la.get("authorized_at"),
                "confirmation_phrase": str(la.get("confirmation_phrase") or ""),
            }

    # Enforce safety invariants:
    # - When master toggle is OFF, execution_mode must report "manual".
    # - "autopilot_live" is never active unless one-time owner authorization exists.
    if not cfg["enabled"]:
        cfg["execution_mode"] = "manual"
    elif cfg["execution_mode"] == "manual":
        cfg["execution_mode"] = "auto_dry_run"

    if cfg["execution_mode"] == "autopilot_live" and not cfg["live_authorized"].get("authorized"):
        cfg["execution_mode"] = "auto_dry_run"

    return cfg


def save_autopilot_v6_config(
    workspace: Workspace,
    updates: dict[str, Any],
    *,
    actor=None,
) -> dict[str, Any]:
    """Persist Autopilot V6 settings safely into BrandKit.social_links['autopilot_v6']."""
    brand = _get_or_create_brand_kit(workspace)
    current = get_autopilot_v6_config(workspace)

    if isinstance(updates.get("enabled"), bool):
        current["enabled"] = updates["enabled"]
        if current["enabled"] and current["execution_mode"] == "manual":
            current["execution_mode"] = "auto_dry_run"
        elif not current["enabled"]:
            current["execution_mode"] = "manual"

    if "execution_mode" in updates and updates["execution_mode"] is not None:
        req_mode = str(updates["execution_mode"]).strip().lower()
        if req_mode not in AUTOPILOT_V6_MODES:
            raise ValueError(f"Unsupported execution_mode '{req_mode}'. Choose manual, auto_dry_run, or autopilot_live.")
        if req_mode == "autopilot_live" and not current["live_authorized"].get("authorized"):
            raise PermissionError(
                "One-time owner live authorization is required before activating Full Autopilot LIVE mode."
            )
        if req_mode == "manual":
            current["enabled"] = False
            current["execution_mode"] = "manual"
        else:
            current["enabled"] = True
            current["execution_mode"] = req_mode

    for flag in (
        "auto_onboard_from_telegram",
        "auto_fetch_catalog_info",
        "auto_fetch_authorized_media",
        "auto_validate_products",
        "auto_generate_media_and_copy",
        "auto_quality_gate",
        "auto_schedule_incremental",
        "auto_add_to_storefront",
    ):
        if isinstance(updates.get(flag), bool):
            current[flag] = updates[flag]

    links = dict(brand.social_links) if isinstance(brand.social_links, dict) else {}
    links["autopilot_v6"] = current
    brand.social_links = links
    brand.save(update_fields=["social_links", "updated_at"])

    # If Autopilot V6 is enabled, ensure default schedule slots (6+2 IST) exist
    if current["enabled"] and not PublishingSlot.objects.filter(workspace=workspace).exists():
        seed_default_schedule(workspace)

    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action=ACTION_V6_CONFIG_UPDATED,
        resource_type="Workspace",
        resource_id=str(workspace.id),
        summary=f"Autopilot V6 updated: enabled={current['enabled']}, mode={current['execution_mode']}.",
        metadata={"config": current},
    )
    return get_autopilot_v6_config(workspace)


def authorize_autopilot_live_v6(
    workspace: Workspace,
    actor,
    *,
    confirm: bool = False,
    confirmation_phrase: str = "",
) -> dict[str, Any]:
    """Record explicit one-time owner authorization for Full Autopilot LIVE publishing.

    Does NOT bypass server env gates (`DRY_RUN`, `ALLOW_LIVE_PUBLISHING`, etc.) or `global_pause`;
    both must still allow live publishing at execution time.
    """
    if not confirm:
        raise ValueError("Explicit confirmation (confirm=true) is required to authorize Full Autopilot LIVE.")
    phrase = (confirmation_phrase or "").strip()
    if phrase.upper() != LIVE_AUTH_CONFIRM_PHRASE:
        raise ValueError(f"Confirmation phrase must match '{LIVE_AUTH_CONFIRM_PHRASE}'.")

    now_iso = timezone.now().isoformat()
    brand = _get_or_create_brand_kit(workspace)
    cfg = get_autopilot_v6_config(workspace)
    cfg["enabled"] = True
    cfg["execution_mode"] = "autopilot_live"
    cfg["live_authorized"] = {
        "authorized": True,
        "authorized_by": getattr(actor, "email", str(actor)),
        "authorized_by_id": str(getattr(actor, "id", "")),
        "authorized_at": now_iso,
        "confirmation_phrase": phrase or LIVE_AUTH_CONFIRM_PHRASE,
    }
    links = dict(brand.social_links) if isinstance(brand.social_links, dict) else {}
    links["autopilot_v6"] = cfg
    brand.social_links = links
    brand.save(update_fields=["social_links", "updated_at"])

    if not PublishingSlot.objects.filter(workspace=workspace).exists():
        seed_default_schedule(workspace)

    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action=ACTION_V6_LIVE_AUTHORIZED,
        resource_type="Workspace",
        resource_id=str(workspace.id),
        summary=f"Owner authorized one-time Full Autopilot LIVE publishing ({cfg['live_authorized']['authorized_by']}).",
        metadata={"live_authorized": cfg["live_authorized"]},
    )
    return get_autopilot_v6_config(workspace)


def is_autopilot_v6_enabled(workspace: Workspace | None) -> bool:
    return bool(get_autopilot_v6_config(workspace).get("enabled"))


def is_autopilot_live_authorized(workspace: Workspace | None) -> bool:
    cfg = get_autopilot_v6_config(workspace)
    return bool(
        cfg.get("enabled")
        and cfg.get("execution_mode") == "autopilot_live"
        and (cfg.get("live_authorized") or {}).get("authorized") is True
    )


def check_autopilot_live_publish_gate(workspace: Workspace) -> tuple[bool, list[str]]:
    """Return (permitted_now, blockers) for live automated Instagram publishing."""
    blockers: list[str] = []
    cfg = get_autopilot_v6_config(workspace)
    if not cfg.get("enabled"):
        blockers.append("Full Autopilot V6 toggle is OFF.")
    elif cfg.get("execution_mode") != "autopilot_live":
        blockers.append(f"Autopilot execution mode is '{cfg.get('execution_mode')}' (keeps posts in DRY_RUN).")
    if not (cfg.get("live_authorized") or {}).get("authorized"):
        blockers.append("One-time owner live Autopilot authorization is not recorded.")

    safeguards = get_workspace_publishing_safeguards(workspace)
    if not safeguards.get("live_publishing_allowed"):
        for b in safeguards.get("blockers") or []:
            if b not in blockers:
                blockers.append(b)
    return len(blockers) == 0, blockers


# ---------------------------------------------------------------------------
# Scheduler Heartbeat Persistence (Zero Migrations via BrandKit.social_links)
# ---------------------------------------------------------------------------
def record_scheduler_heartbeat(
    *,
    worker_id: str = "cloudflare-cron",
    summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist live scheduler heartbeat so Automation Control Center shows worker health."""
    now = timezone.now()
    now_ist = now.astimezone(IST)
    heartbeat = {
        "last_tick_at": now.isoformat(),
        "last_tick_ist": now_ist.isoformat(),
        "worker_id": str(worker_id or "scheduler")[:120],
        "summary": summary or {},
    }
    for ws in Workspace.objects.filter(automation_enabled=True).order_by("created_at")[:50]:
        brand = _get_or_create_brand_kit(ws)
        links = dict(brand.social_links) if isinstance(brand.social_links, dict) else {}
        prev = links.get("autopilot_v6_heartbeat") if isinstance(links.get("autopilot_v6_heartbeat"), dict) else {}
        count = int(prev.get("tick_count") or 0) + 1
        links["autopilot_v6_heartbeat"] = {**heartbeat, "tick_count": count}
        brand.social_links = links
        brand.save(update_fields=["social_links", "updated_at"])
    return heartbeat


def get_scheduler_heartbeat(workspace: Workspace) -> dict[str, Any]:
    brand = BrandKit.objects.filter(workspace=workspace).first()
    hb = (
        brand.social_links.get("autopilot_v6_heartbeat")
        if brand and isinstance(brand.social_links, dict)
        else None
    )
    if not isinstance(hb, dict) or not hb.get("last_tick_at"):
        return {
            "status": "awaiting_first_tick",
            "healthy": False,
            "last_tick_at": None,
            "last_tick_ist": None,
            "age_seconds": None,
            "worker_id": None,
            "tick_count": 0,
        }
    dt = parse_datetime(str(hb.get("last_tick_at")))
    age_s = int((timezone.now() - dt).total_seconds()) if dt else None
    healthy = age_s is not None and age_s <= 600
    return {
        "status": "healthy" if healthy else "stale",
        "healthy": healthy,
        "last_tick_at": hb.get("last_tick_at"),
        "last_tick_ist": hb.get("last_tick_ist"),
        "age_seconds": age_s,
        "worker_id": hb.get("worker_id"),
        "tick_count": int(hb.get("tick_count") or 0),
    }


# ---------------------------------------------------------------------------
# Automatic Product Info & Authorized Media Acquisition (Zero Amazon Scraping)
# ---------------------------------------------------------------------------
def _record_v6_product_meta(workspace: Workspace, product: Product, meta: dict[str, Any]) -> None:
    AuditLog.objects.create(
        workspace=workspace,
        actor=None,
        action="product.intake_v4.metadata",
        resource_type="Product",
        resource_id=str(product.id),
        summary=f"Autopilot V6 updated metadata from authorized source for '{product.title[:60]}'.",
        metadata=meta,
    )


_AUTOPILOT_FAILURE_STAGE_LABELS = {
    "link_resolution": "Link Resolution",
    "product_metadata": "Product Metadata",
    "authorized_media": "Authorized Media",
}


def _auto_skip_product_v6(
    workspace: Workspace,
    product: Product,
    reason: str,
    *,
    notify_telegram: bool = True,
    failure_stage: str = "authorized_media",
    next_action: str = "",
    resolved_url: str = "",
    sources_checked: list[str] | None = None,
    missing_fields: list[str] | None = None,
) -> dict[str, Any]:
    """Pause an unready/unverified product cleanly and send a stage-distinct Telegram explanation."""
    safe_reason = sanitize_error_message(reason, max_length=280)
    stage_label = _AUTOPILOT_FAILURE_STAGE_LABELS.get(failure_stage, "Verification")
    is_amazon = bool(product.is_amazon_product)
    merchant_label = (product.merchant or "merchant").strip() or "merchant"
    if is_amazon:
        default_actions = {
            "link_resolution": "Submit a working HTTPS Amazon link (link.amazon / amzn.to / amazon.in) resolving to a valid 10-character product ASIN.",
            "product_metadata": "Connect Amazon Creators API or provide verified product title, brand, model, and specifications in Product Intake / Telegram.",
            "authorized_media": "Upload an authorized, licensed, or user-owned product photo (minimum 400x400px, non-Amazon CDN) in Product Intake.",
        }
    else:
        default_actions = {
            "link_resolution": f"Submit a valid public HTTPS {merchant_label} product URL supported by an approved Cuelinks campaign.",
            "product_metadata": (
                f"Provide verified {merchant_label} product title, brand, model, and specifications, "
                "or configure an authorized merchant feed in Brand Kit."
            ),
            "authorized_media": (
                f"Upload an authorized, licensed, or user-owned {merchant_label} product photo "
                "(minimum 400x400px) in Product Intake. Public webpage images are not assumed licensed."
            ),
        }
    action_text = (next_action or default_actions.get(failure_stage) or default_actions["authorized_media"]).strip()

    if product.status != Product.Status.PAUSED:
        product.status = Product.Status.PAUSED
        product.save(update_fields=["status", "updated_at"])

    AuditLog.objects.create(
        workspace=workspace,
        actor=None,
        action=ACTION_V6_PRODUCT_AUTO_SKIPPED,
        resource_type="Product",
        resource_id=str(product.id),
        summary=f"Autopilot V6 skipped '{product.title[:60]}' [{stage_label}]: {safe_reason}",
        metadata={
            "automated_decision": True,
            "decision_basis": "autopilot_v6_policy",
            "failure_stage": failure_stage,
            "stage_label": stage_label,
            "product_title": product.title[:160],
            "asin": product.external_sku or "",
            "resolved_url": resolved_url[:400],
            "sources_checked": sources_checked or [],
            "missing_fields": missing_fields or [],
            "reason": safe_reason,
            "next_action": action_text,
        },
    )
    diag_lines = [f"Autopilot V6 Skipped Product [Stage: {stage_label}]"]
    asin_str = f" | ASIN: {product.external_sku}" if product.external_sku else ""
    diag_lines.append(f"Product: {product.title[:90]} ({str(product.id)[:8]}){asin_str}")
    if resolved_url:
        diag_lines.append(f"Resolved URL: {resolved_url[:140]}")
    if sources_checked:
        diag_lines.append(f"Sources Checked: {', '.join(sources_checked)}")
    if missing_fields:
        diag_lines.append(f"Missing: {', '.join(missing_fields[:6])}")
    diag_lines.append(f"Reason: {safe_reason}")
    diag_lines.append(f"Action: {action_text}")
    msg = "\n".join(diag_lines)

    delivered = False
    if notify_telegram:
        try:
            delivered = bool(send_workspace_telegram_message(workspace, msg))
        except Exception:
            delivered = False
    Notification.objects.create(
        workspace=workspace,
        event_type="autopilot_v6.product_skipped",
        severity=Notification.Severity.WARNING,
        title=f"Autopilot skipped ({stage_label}): {product.title[:60]}",
        message=msg,
        delivered_telegram=delivered,
    )
    return {
        "skipped": True,
        "failure_stage": failure_stage,
        "stage_label": stage_label,
        "reason": safe_reason,
        "next_action": action_text,
        "sources_checked": sources_checked or [],
        "missing_fields": missing_fields or [],
        "telegram_notified": delivered,
    }


def acquire_authorized_product_info_v6(
    workspace: Workspace,
    product: Product,
    *,
    asin: str | None = None,
    catalog_client: Any = None,
    resolve_dns: bool = True,
    http_get: Any = None,
) -> dict[str, Any]:
    """Fetch verified product info ONLY from authorized APIs/feeds/workspace catalog (never scrapes Amazon)."""
    resolved_asin = (asin or product.external_sku or "").strip().upper()
    sources_checked: list[str] = []
    enriched_fields: list[str] = []
    official_image_url = ""
    official_image_rights_source = ""

    # 1. Official Amazon Creators API (only if workspace has connected AffiliateAccount or test client injected)
    if resolved_asin and product.is_amazon_product:
        client = catalog_client
        account = None
        if client is None:
            account = (
                AffiliateAccount.objects.filter(
                    workspace=workspace,
                    network__supports_api=True,
                    status=AffiliateAccount.Status.CONNECTED,
                )
                .select_related("network")
                .order_by("-last_verified_at")
                .first()
            )
            if account:
                try:
                    raw_creds = account.get_credentials()
                    creds = json.loads(raw_creds) if raw_creds else {}
                    cfg = AmazonCreatorsConfig.from_credentials(creds, partner_tag=account.partner_tag)
                    if cfg.is_configured:
                        client = AmazonCreatorsApiClient(cfg)
                except Exception:
                    client = None

        if client is not None:
            sources_checked.append("amazon_creators_api")
            try:
                items = client.get_items_by_asin([resolved_asin], category=product.category)
            except Exception as exc:
                items = []
                AuditLog.objects.create(
                    workspace=workspace,
                    actor=None,
                    action="autopilot_v6.catalog_lookup_warning",
                    resource_type="Product",
                    resource_id=str(product.id),
                    summary=f"Authorized catalog API lookup failed cleanly for {resolved_asin}.",
                    metadata={"error": sanitize_error_message(str(exc), 200)},
                )
            if items:
                item = items[0]
                update_fields: list[str] = []
                if item.get("title") and (
                    not product.title or product.title.lower().startswith("unverified product")
                ):
                    product.title = str(item["title"])[:240]
                    update_fields.append("title")
                    enriched_fields.append("title")
                if item.get("description") and len(str(item["description"])) > len(product.description or ""):
                    product.description = str(item["description"])
                    update_fields.append("description")
                    enriched_fields.append("description")
                if item.get("source_url"):
                    product.source_url = str(item["source_url"])[:600]
                    update_fields.append("source_url")
                if account and not product.account_id:
                    product.account = account
                    update_fields.append("account")
                if item.get("availability"):
                    product.availability = str(item["availability"])
                    update_fields.append("availability")
                if item.get("current_price") is not None:
                    product.current_price = item["current_price"]
                    update_fields.append("current_price")
                    enriched_fields.append("price")
                    if item.get("original_price_verified") and item.get("original_price"):
                        product.original_price = item["original_price"]
                        product.original_price_verified = True
                        update_fields.extend(["original_price", "original_price_verified"])
                    ProductPriceHistory.objects.create(
                        product=product,
                        price=item["current_price"],
                        original_price=item.get("original_price"),
                        currency=item.get("currency") or "INR",
                        availability=product.availability,
                        source="official_api",
                    )

                cat_slug = infer_v2_category_slug(product.title, description=product.description)
                db_cat = DISCOVERY_V2_CATEGORY_MAP[cat_slug]["db_category"]
                if db_cat and product.category in ("other", "unknown", ""):
                    product.category = db_cat
                    update_fields.append("category")

                if update_fields:
                    product.save(update_fields=list(dict.fromkeys(update_fields + ["updated_at"])))

                brand_val = str(item.get("brand") or "").strip()
                model_val = resolved_asin
                if brand_val or product.description:
                    _record_v6_product_meta(
                        workspace,
                        product,
                        {
                            "brand": brand_val,
                            "model": model_val,
                            "specifications": product.description,
                            "asin": resolved_asin,
                            "identity_verified": True,
                            "source": "amazon_creators_api",
                        },
                    )
                if item.get("image_url"):
                    official_image_url = str(item["image_url"]).strip()
                    official_image_rights_source = str(item.get("media_rights_source") or "Amazon Creators API")

    # 2. Check existing verified same-ASIN product in workspace catalog (local authorized source)
    if resolved_asin and (
        not product.title
        or product.title.lower().startswith("unverified product")
        or not (product.description or "").strip()
    ):
        peer = (
            Product.objects.filter(
                workspace=workspace,
                external_sku__iexact=resolved_asin,
            )
            .exclude(id=product.id)
            .order_by("-verified_at", "-updated_at")
            .first()
        )
        if peer and peer.title and not peer.title.lower().startswith("unverified product"):
            sources_checked.append("workspace_catalog")
            peer_updates: list[str] = []
            if not product.title or product.title.lower().startswith("unverified product"):
                product.title = peer.title[:240]
                peer_updates.append("title")
                enriched_fields.append("title")
            if peer.description and len(peer.description) > len(product.description or ""):
                product.description = peer.description
                peer_updates.append("description")
                enriched_fields.append("description")
            if peer.category and product.category in ("other", "unknown", ""):
                product.category = peer.category
                peer_updates.append("category")
            if peer_updates:
                product.save(update_fields=list(dict.fromkeys(peer_updates + ["updated_at"])))
            peer_meta_log = (
                AuditLog.objects.filter(
                    workspace=workspace,
                    action="product.intake_v4.metadata",
                    resource_id=str(peer.id),
                )
                .order_by("-created_at")
                .first()
            )
            if peer_meta_log and isinstance(peer_meta_log.metadata, dict):
                pm = peer_meta_log.metadata
                _record_v6_product_meta(
                    workspace,
                    product,
                    {
                        "brand": pm.get("brand", ""),
                        "model": pm.get("model", "") or resolved_asin,
                        "specifications": product.description,
                        "asin": resolved_asin,
                        "identity_verified": True,
                        "source": "workspace_catalog",
                    },
                )

    # 3. Check existing verified research opportunity / metadata in workspace AuditLog
    sources_checked.append("workspace_audit_metadata")
    meta_logs = list(
        AuditLog.objects.filter(
            workspace=workspace,
            action="product.intake_v4.metadata",
            resource_id=str(product.id),
        ).order_by("created_at")
    )
    merged_meta: dict[str, Any] = {}
    for ml in meta_logs:
        if isinstance(ml.metadata, dict):
            for k, v in ml.metadata.items():
                if v not in (None, ""):
                    merged_meta[k] = v

    if official_image_url and not merged_meta.get("official_image_url"):
        _record_v6_product_meta(
            workspace,
            product,
            {
                "official_image_url": official_image_url,
                "official_image_rights_source": official_image_rights_source,
            },
        )
        merged_meta["official_image_url"] = official_image_url
        merged_meta["official_image_rights_source"] = official_image_rights_source
    elif not official_image_url and merged_meta.get("official_image_url"):
        official_image_url = str(merged_meta.get("official_image_url") or "")
        official_image_rights_source = str(merged_meta.get("official_image_rights_source") or "Amazon Creators API")

    # Derive brand/model conservatively ONLY from verified product title if already meaningful & non-placeholder
    if (
        not merged_meta.get("brand")
        and product.title
        and not product.title.lower().startswith("unverified product")
    ):
        words = [w for w in re.split(r"\s+", product.title.strip()) if w]
        if len(words) >= 2:
            merged_meta.setdefault("brand", words[0][:80])
            merged_meta.setdefault("model", " ".join(words[1:4])[:100])
            _record_v6_product_meta(
                workspace,
                product,
                {
                    "brand": merged_meta["brand"],
                    "model": merged_meta["model"],
                    "asin": resolved_asin,
                    "identity_verified": bool(resolved_asin or (merged_meta.get("brand") and merged_meta.get("model"))),
                },
            )

    # 1b. Non-Amazon authorized merchant enrichment (feeds, catalog peer, permitted structured metadata)
    if not product.is_amazon_product and product.source_url:
        try:
            from apps.commerce.merchant_enrichment import enrich_merchant_product

            enrich_res = enrich_merchant_product(
                workspace,
                product.source_url,
                merchant_label=product.merchant or "",
                resolve_dns=resolve_dns,
                http_get=http_get,
            )
            for src in enrich_res.get("sources_checked") or []:
                if src not in sources_checked:
                    sources_checked.append(src)
            if enrich_res.get("ok"):
                upd_fields: list[str] = []
                if enrich_res.get("title") and (
                    not product.title
                    or product.title.lower().startswith(("unverified product", "pending enrichment"))
                ):
                    product.title = str(enrich_res["title"])[:240]
                    upd_fields.append("title")
                    enriched_fields.append("title")
                if enrich_res.get("specifications") and len(str(enrich_res["specifications"])) > len(product.description or ""):
                    product.description = str(enrich_res["specifications"])
                    upd_fields.append("description")
                    enriched_fields.append("description")
                if enrich_res.get("sku") and not product.external_sku:
                    product.external_sku = str(enrich_res["sku"])[:120]
                    upd_fields.append("external_sku")
                if enrich_res.get("price") is not None and (not product.current_price or product.current_price <= 0):
                    product.current_price = enrich_res["price"]
                    upd_fields.append("current_price")
                    enriched_fields.append("price")
                    ProductPriceHistory.objects.create(
                        product=product,
                        price=enrich_res["price"],
                        currency=enrich_res.get("currency") or "INR",
                        availability=enrich_res.get("availability") or "unknown",
                        source=str(enrich_res.get("metadata_status") or "merchant_metadata")[:64],
                    )
                if enrich_res.get("availability") and enrich_res["availability"] != "unknown":
                    product.availability = str(enrich_res["availability"])
                    upd_fields.append("availability")
                if upd_fields:
                    product.save(update_fields=list(dict.fromkeys(upd_fields + ["updated_at"])))
                meta_patch = {
                    k: v
                    for k, v in {
                        "brand": enrich_res.get("brand"),
                        "model": enrich_res.get("model"),
                        "specifications": enrich_res.get("specifications"),
                        "exact_match": bool(enrich_res.get("exact_match")),
                        "enrichment_source": enrich_res.get("metadata_status"),
                    }.items()
                    if v not in (None, "")
                }
                if enrich_res.get("candidate_image_urls"):
                    meta_patch["unverified_candidate_images"] = list(enrich_res["candidate_image_urls"])
                if meta_patch:
                    _record_v6_product_meta(workspace, product, meta_patch)
                    merged_meta.update(meta_patch)
            if enrich_res.get("authorized_image_url") and not official_image_url:
                official_image_url = str(enrich_res["authorized_image_url"])
                official_image_rights_source = str(
                    enrich_res.get("authorized_image_rights_source") or "Authorized merchant feed"
                )
        except Exception:
            pass

    return {
        "sources_checked": list(dict.fromkeys(sources_checked)),
        "enriched_fields": enriched_fields,
        "metadata": merged_meta,
        "official_image_url": official_image_url,
        "official_image_rights_source": official_image_rights_source,
    }


def acquire_authorized_product_media_v6(
    workspace: Workspace,
    product: Product,
    *,
    official_image_url: str = "",
    official_rights_source: str = "",
) -> dict[str, Any]:
    """Ensure authorized product photo is attached cleanly; never use unverified/restricted media."""
    media_check = verify_media_identity_and_quality(product)
    if media_check.get("ready_for_content"):
        allow_mod = bool(media_check.get("allow_modification"))
        return {
            "ok": True,
            "media_check": media_check,
            "allow_modification": allow_mod,
            "allow_cutout": allow_mod,
            "source": "existing_authorized_media",
        }

    # Check if authorized catalog API returned an image URL that passes SSRF & non-blocked checks
    candidate_url = (official_image_url or "").strip()
    if candidate_url:
        try:
            safe_url = validate_safe_external_url(candidate_url, resolve_dns=False)
        except ValueError:
            safe_url = ""
        if safe_url and not is_blocked_amazon_media_url(safe_url):
            with transaction.atomic():
                ProductMedia.objects.filter(product=product, is_primary=True).update(is_primary=False)
                mi = ProductMedia.objects.create(
                    product=product,
                    image_url=safe_url[:1000],
                    rights_status=ProductMedia.RightsStatus.AUTHORIZED,
                    rights_source=(official_rights_source or "Authorized Catalog API")[:240],
                    allow_modification=False,
                    is_primary=True,
                )
                AuditLog.objects.create(
                    workspace=workspace,
                    actor=None,
                    action="product.intake_v4.media_uploaded",
                    resource_type="Product",
                    resource_id=str(product.id),
                    summary=f"Autopilot V6 attached authorized catalog image for '{product.title[:60]}'.",
                    metadata={
                        "media_id": str(mi.id),
                        "rights_status": mi.rights_status,
                        "rights_source": mi.rights_source,
                        "allow_modification": False,
                        "exact_product_confirmed": True,
                        "automated_decision": True,
                    },
                )
            fresh_check = verify_media_identity_and_quality(product)
            if fresh_check.get("ready_for_content"):
                allow_mod = bool(fresh_check.get("allow_modification"))
                return {
                    "ok": True,
                    "media_check": fresh_check,
                    "allow_modification": allow_mod,
                    "allow_cutout": allow_mod,
                    "source": "catalog_api_media",
                }

    # Check if a verified MediaAsset with the same ASIN already exists in workspace preauthorized pool
    asin = (product.external_sku or "").strip().upper()
    if asin:
        for existing_mi in ProductMedia.objects.filter(
            product__workspace=workspace,
            product__external_sku__iexact=asin,
            rights_status__in=[
                ProductMedia.RightsStatus.AUTHORIZED,
                ProductMedia.RightsStatus.LICENSED,
                ProductMedia.RightsStatus.USER_OWNED,
            ],
        ).order_by("-created_at"):
            if existing_mi.image_url and not is_blocked_amazon_media_url(existing_mi.image_url):
                mi = ProductMedia.objects.create(
                    product=product,
                    image_url=existing_mi.image_url[:1000],
                    rights_status=existing_mi.rights_status,
                    rights_source=existing_mi.rights_source or "Preauthorized Workspace Catalog",
                    allow_modification=bool(existing_mi.allow_modification),
                    is_primary=True,
                )
                AuditLog.objects.create(
                    workspace=workspace,
                    actor=None,
                    action="product.intake_v4.media_uploaded",
                    resource_type="Product",
                    resource_id=str(product.id),
                    summary=f"Autopilot V6 reused preauthorized ASIN {asin} product media.",
                    metadata={
                        "media_id": str(mi.id),
                        "rights_status": mi.rights_status,
                        "rights_source": mi.rights_source,
                        "allow_modification": bool(mi.allow_modification),
                        "exact_product_confirmed": True,
                        "automated_decision": True,
                    },
                )
                fresh_check = verify_media_identity_and_quality(product)
                if fresh_check.get("ready_for_content"):
                    allow_mod = bool(fresh_check.get("allow_modification"))
                    return {
                        "ok": True,
                        "media_check": fresh_check,
                        "allow_modification": allow_mod,
                        "allow_cutout": allow_mod,
                        "source": "preauthorized_asin_pool",
                    }

    reason = (
        media_check.get("reason")
        or "; ".join(media_check.get("warnings") or [])
        or "No authorized or licensed product image is available."
    )
    return {"ok": False, "reason": reason, "media_check": media_check}


# ---------------------------------------------------------------------------
# Automatic Product Validation (Replaces per-product human approval in V6)
# ---------------------------------------------------------------------------
def auto_validate_product_v6(
    workspace: Workspace,
    product: Product,
    *,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Automatically validate product eligibility under owner-authorized Autopilot V6 policy.

    Strictly records `AuditLog` as an automated policy decision (`actor=None`, `automated_decision=True`)
    and NEVER fabricates a human approval log.
    """
    from apps.commerce.intake_v4 import _load_intake_v4_state, verify_product_completeness_v4

    if product.workspace_id != workspace.id:
        return {"ok": False, "reason": "Product belongs to another workspace."}
    if product.merchant_restricted:
        return {"ok": False, "reason": "Merchant restrictions block automated promotion."}
    if product.availability == Product.Availability.OUT_OF_STOCK:
        return {"ok": False, "reason": "Product is marked out of stock."}
    if product.is_offer_expired:
        return {"ok": False, "reason": "Product offer has expired."}

    state = _load_intake_v4_state(workspace)
    pid = str(product.id)
    merged_meta = dict(state["meta_by_product"].get(pid, {}))
    if metadata:
        merged_meta.update({k: v for k, v in metadata.items() if v not in (None, "")})

    media_check = verify_media_identity_and_quality(product)
    exact_media = (
        pid in state["media_verified_ids"]
        or bool(media_check.get("identity_verified"))
    )
    verification = verify_product_completeness_v4(
        product,
        metadata=merged_meta,
        media_check=media_check,
        exact_media_confirmed=exact_media,
    )
    if not verification["verified"]:
        return {
            "ok": False,
            "reason": "Missing verified details: " + ", ".join(verification["missing_fields"]),
            "missing_fields": verification["missing_fields"],
        }

    # Ensure non-Amazon products have valid >0 price; Amazon without PA-API stays valid with fallback display
    if product.current_price <= 0 and not product.is_amazon_product:
        return {"ok": False, "reason": "Verified price must be greater than zero for non-Amazon products."}

    # Ensure storefront tracked link exists preserving owner affiliate URL without inventing tags
    link_obj, _ = ensure_trackable_affiliate_link(
        workspace,
        product,
        source_url_override=product.affiliate_url,
        partner_tag_override=None,
    )

    product.status = Product.Status.APPROVED
    product.verified_at = timezone.now()
    product.save(update_fields=["status", "verified_at", "updated_at"])

    # Enable storefront visibility if BrandKit exists
    brand = _get_or_create_brand_kit(workspace)
    if not brand.storefront_enabled:
        brand.storefront_enabled = True
        brand.save(update_fields=["storefront_enabled", "updated_at"])

    AuditLog.objects.create(
        workspace=workspace,
        actor=None,
        action=ACTION_V6_PRODUCT_AUTO_VALIDATED,
        resource_type="Product",
        resource_id=pid,
        summary=f"Autopilot V6 validated '{product.title[:60]}' under owner-authorized policy.",
        metadata={
            "automated_decision": True,
            "decision_basis": "autopilot_v6_owner_authorized_policy",
            "asin": verification.get("asin"),
            "short_code": link_obj.short_code if link_obj else None,
            "allow_modification": bool(media_check.get("allow_modification")),
        },
    )
    return {
        "ok": True,
        "product_id": pid,
        "short_code": link_obj.short_code if link_obj else None,
        "allow_modification": bool(media_check.get("allow_modification")),
        "verification": verification,
    }


# ---------------------------------------------------------------------------
# Automatic Content Quality Gate
# ---------------------------------------------------------------------------
def evaluate_creative_quality_gate_v6(
    *,
    workspace: Workspace,
    product: Product | None,
    draft: ContentDraft | None,
    asset: MediaAsset | None,
    content_kind: str = "image",
    post: ScheduledPost | None = None,
) -> dict[str, Any]:
    """Verify completed image/Reel, non-blank duration, caption, disclosure, and media/music rights.

    Works both post-render (when `post` is initially None) and pre-publish (when `post` exists).
    Updates draft metadata honestly with `approval_basis='autopilot_v6_policy'` and `review_state='auto_validated'`
    without ever altering `draft.approval_status` or fabricating human approval.
    """
    errors: list[str] = []
    checks: dict[str, Any] = {}

    if (
        not product
        or product.workspace_id != workspace.id
        or product.status != Product.Status.APPROVED
        or product.merchant_restricted
    ):
        errors.append("Product is not verified/approved or is merchant-restricted.")
    if not product or not product.affiliate_url or "pending-affiliate-link" in product.affiliate_url.lower():
        checks["valid_affiliate_link"] = False
        errors.append("Valid product affiliate link is missing.")
    else:
        try:
            validate_safe_external_url(product.affiliate_url, resolve_dns=False)
            checks["valid_affiliate_link"] = True
        except ValueError as exc:
            checks["valid_affiliate_link"] = False
            errors.append(f"Invalid affiliate link: {exc}")

    if not draft or draft.workspace_id != workspace.id or draft.approval_status == ContentDraft.ApprovalStatus.REJECTED:
        checks["caption_and_disclosure"] = False
        errors.append("Content draft is missing or rejected.")
    else:
        body = (draft.short_caption or "").strip()
        disc = (draft.affiliate_disclosure or "").strip()
        ta_ok = True if draft.language != "ta" else bool(draft.script_validation_passed)
        checks["caption_and_disclosure"] = bool(body and disc and ta_ok)
        if not body:
            errors.append("Caption is empty.")
        if not disc:
            errors.append("Affiliate disclosure is missing.")
        if not ta_ok:
            errors.append("Tamil script check failed.")

    if not asset or asset.workspace_id != workspace.id or not asset.storage_url:
        checks["render_completed"] = False
        errors.append("Rendered media asset is missing.")
    else:
        checks["render_completed"] = True
        codec = asset.codec_info if isinstance(asset.codec_info, dict) else {}
        if codec.get("kind") == "product_media":
            checks["product_image_present"] = False
            errors.append("Raw product source media cannot be published; render a promotional image or Reel first.")
        elif asset.used_text_only_fallback:
            checks["product_image_present"] = False
            errors.append("Render fell back to text-only mode without authorized product image.")
        else:
            checks["product_image_present"] = True

        if content_kind == "reel":
            dur = float(asset.duration_seconds or 0.0)
            dims_ok = (not asset.width or int(asset.width) == 1080) and (not asset.height or int(asset.height) == 1920)
            dur_ok = dur >= 15.0
            music_ok = bool(codec.get("music_only", True)) and bool(codec.get("music_track_id") or codec.get("music_style"))
            checks["reel_specs"] = bool(dims_ok and dur_ok and music_ok)
            if asset.asset_type != MediaAsset.AssetType.VIDEO:
                errors.append(f"Expected a video media asset for Reel (got '{asset.asset_type}').")
            if not dims_ok:
                errors.append(f"Reel dimensions invalid ({asset.width}x{asset.height}).")
            if not dur_ok:
                errors.append(f"Reel duration too short ({dur}s < 15s).")
            if not music_ok:
                errors.append("Music-only soundtrack metadata missing.")
        else:
            dims_ok = (not asset.width or int(asset.width) >= 1080) and (not asset.height or int(asset.height) >= 1080)
            checks["image_specs"] = dims_ok
            if asset.asset_type != MediaAsset.AssetType.IMAGE:
                errors.append(f"Expected an image media asset for Image post (got '{asset.asset_type}').")
            if not dims_ok:
                errors.append(f"Image resolution invalid ({asset.width}x{asset.height}).")

    media_check = verify_media_identity_and_quality(product) if product else {"ready_for_content": False}
    checks["authorized_product_media"] = bool(media_check.get("ready_for_content"))
    if not checks["authorized_product_media"]:
        errors.append("Product lacks verified authorized source media.")

    passed = len(errors) == 0
    asset_id_str = str(asset.id) if asset else ""
    prev_asset_id = ""
    prev_passed = None

    if draft:
        meta = dict(draft.advantages_limitations) if isinstance(draft.advantages_limitations, dict) else {}
        prev_asset_id = str(meta.get("quality_gate_media_asset_id") or "")
        prev_passed = meta.get("automated_quality_gate_passed") if "automated_quality_gate_passed" in meta else None

        if asset_id_str and not meta.get("media_asset_id"):
            meta["media_asset_id"] = asset_id_str
        meta["automated_quality_gate_passed"] = passed
        meta["quality_gate_checked_at"] = timezone.now().isoformat()
        meta["quality_gate_checks"] = checks
        meta["quality_gate_content_kind"] = content_kind
        meta["quality_gate_media_asset_id"] = asset_id_str
        if passed:
            meta["approval_basis"] = "autopilot_v6_policy"
            meta.pop("quality_gate_errors", None)
            if draft.approval_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW:
                meta["review_state"] = "auto_validated"
        else:
            meta["quality_gate_errors"] = errors
            if draft.approval_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW:
                meta["review_state"] = "quality_gate_failed"
        draft.advantages_limitations = meta
        draft.save(update_fields=["advantages_limitations", "updated_at"])

    should_log = not (
        asset_id_str
        and prev_asset_id == asset_id_str
        and prev_passed is passed
    )
    if should_log:
        res_type = "ScheduledPost" if post else ("ContentDraft" if draft else "MediaAsset")
        res_id = str(post.id if post else (draft.id if draft else (asset.id if asset else workspace.id)))
        prod_label = product.title[:50] if product else "product"
        AuditLog.objects.create(
            workspace=workspace,
            actor=None,
            action=ACTION_V6_QUALITY_GATE_PASSED if passed else ACTION_V6_QUALITY_GATE_FAILED,
            resource_type=res_type,
            resource_id=res_id,
            summary=(
                f"Autopilot V6 quality gate {'PASSED' if passed else 'FAILED'} for {content_kind} ({prod_label})."
            ),
            metadata={
                "automated_decision": True,
                "approval_basis": "autopilot_v6_policy" if passed else "",
                "passed": passed,
                "content_kind": content_kind,
                "media_asset_id": asset_id_str or None,
                "draft_id": str(draft.id) if draft else None,
                "scheduled_post_id": str(post.id) if post else None,
                "checks": checks,
                "errors": errors,
            },
        )
    return {"passed": passed, "checks": checks, "errors": errors}


def evaluate_content_quality_gate_v6(post: ScheduledPost) -> dict[str, Any]:
    """Verify completed image/Reel, non-blank duration, caption, disclosure, and media/music rights."""
    return evaluate_creative_quality_gate_v6(
        workspace=post.workspace,
        product=post.product,
        draft=post.draft,
        asset=post.media_asset,
        content_kind=post.content_kind or "image",
        post=post,
    )


# ---------------------------------------------------------------------------
# End-to-End Autopilot V6 Onboarding Orchestrator (Telegram Link -> Ready/Scheduled)
# ---------------------------------------------------------------------------
def _build_unique_campaign_idempotency_key(
    workspace: Workspace,
    target_date: date,
    slot: PublishingSlot,
) -> str:
    """Return campaign idempotency_key, minting a retry suffix only if a SKIPPED post holds the base key."""
    base = f"campaign:{workspace.id}:{target_date.isoformat()}:{slot.id}"
    existing = ScheduledPost.objects.filter(workspace=workspace, idempotency_key=base).only("id", "status").first()
    if not existing or existing.status != ScheduledPost.Status.SKIPPED:
        return base
    for idx in range(1, 25):
        cand = f"{base}:r{idx}"
        row = ScheduledPost.objects.filter(workspace=workspace, idempotency_key=cand).only("id", "status").first()
        if not row or row.status != ScheduledPost.Status.SKIPPED:
            return cand
    return f"{base}:r{uuid.uuid4().hex[:8]}"


def _completed_and_cancelled_post_ids(
    workspace: Workspace,
    post_ids: list[str],
) -> tuple[set[str], set[str], set[str]]:
    """Return (completed_publish_job_post_ids, published_post_ids, cancelled_post_ids) for given ScheduledPosts."""
    target_set = {str(pid) for pid in post_ids if pid}
    if not target_set:
        return set(), set(), set()

    cancelled_ids = get_cancelled_post_ids_for_workspace(workspace, list(target_set))
    published_post_ids = {
        str(pid)
        for pid in PublishedPost.objects.filter(
            workspace=workspace,
            scheduled_post_id__in=list(target_set),
        ).values_list("scheduled_post_id", flat=True)
        if pid
    }

    completed_publish_ids: set[str] = set()
    completed_jobs = (
        AutomationJob.objects.filter(
            workspace=workspace,
            job_type=AutomationJob.JobType.PUBLISH_POST,
            status=AutomationJob.Status.COMPLETED,
        )
        .order_by("-updated_at")
        .only("idempotency_key", "payload")[:250]
    )
    for cjob in completed_jobs:
        payload = cjob.payload if isinstance(cjob.payload, dict) else {}
        pid = payload.get("scheduled_post_id")
        if not pid:
            idem = str(cjob.idempotency_key or "")
            if idem.startswith("publish_post:"):
                pid = idem[len("publish_post:"):]
        if pid and str(pid) in target_set:
            completed_publish_ids.add(str(pid))

    return completed_publish_ids, published_post_ids, cancelled_ids


def _is_active_future_scheduled_post(
    post: ScheduledPost,
    *,
    now_ist: datetime,
    completed_publish_ids: set[str],
    published_post_ids: set[str],
    cancelled_ids: set[str],
) -> bool:
    """True only for genuinely pending/upcoming ScheduledPosts (not completed DRY_RUN, cancelled, or stale past)."""
    if post.status not in (
        ScheduledPost.Status.PLANNED,
        ScheduledPost.Status.PREPARING,
        ScheduledPost.Status.READY,
        ScheduledPost.Status.PUBLISHING,
    ):
        return False

    pid = str(post.id)
    if pid in cancelled_ids or pid in published_post_ids or pid in completed_publish_ids:
        return False

    if bool(post.is_dry_run) and str(post.skip_reason or "").strip().startswith(DRY_RUN_SIMULATED_PREFIX):
        return False

    if not post.scheduled_for:
        return False

    sched_ist = post.scheduled_for.astimezone(IST)
    if post.status == ScheduledPost.Status.PUBLISHING:
        return sched_ist > (now_ist - timedelta(minutes=30))
    return sched_ist > now_ist


def _find_blocking_active_future_post(
    workspace: Workspace,
    product: Product,
    content_kind: str,
    *,
    now_ist: datetime | None = None,
) -> ScheduledPost | None:
    """Return an active future ScheduledPost for (product, content_kind), ignoring completed DRY_RUN/stale rows."""
    ref_ist = now_ist or _ist_now()
    candidates = list(
        ScheduledPost.objects.filter(
            workspace=workspace,
            product=product,
            content_kind=content_kind,
            status__in=[
                ScheduledPost.Status.PLANNED,
                ScheduledPost.Status.PREPARING,
                ScheduledPost.Status.READY,
                ScheduledPost.Status.PUBLISHING,
            ],
        ).order_by("scheduled_for")[:40]
    )
    if not candidates:
        return None
    completed_ids, published_ids, cancelled_ids = _completed_and_cancelled_post_ids(
        workspace, [str(p.id) for p in candidates]
    )
    for cand in candidates:
        if _is_active_future_scheduled_post(
            cand,
            now_ist=ref_ist,
            completed_publish_ids=completed_ids,
            published_post_ids=published_ids,
            cancelled_ids=cancelled_ids,
        ):
            return cand
    return None


def _find_reusable_unattached_future_post(
    workspace: Workspace,
    product: Product,
    content_kind: str,
    *,
    draft: ContentDraft | None = None,
    now_ist: datetime | None = None,
) -> ScheduledPost | None:
    """Return an active future ScheduledPost lacking a media_asset (preferring exact draft match)."""
    ref_ist = now_ist or _ist_now()
    candidates = list(
        ScheduledPost.objects.filter(
            workspace=workspace,
            product=product,
            content_kind=content_kind,
            media_asset__isnull=True,
            status__in=[
                ScheduledPost.Status.PLANNED,
                ScheduledPost.Status.PREPARING,
                ScheduledPost.Status.READY,
            ],
        ).order_by("scheduled_for")[:40]
    )
    if not candidates:
        return None
    completed_ids, published_ids, cancelled_ids = _completed_and_cancelled_post_ids(
        workspace, [str(p.id) for p in candidates]
    )
    active_unattached = [
        cand
        for cand in candidates
        if _is_active_future_scheduled_post(
            cand,
            now_ist=ref_ist,
            completed_publish_ids=completed_ids,
            published_post_ids=published_ids,
            cancelled_ids=cancelled_ids,
        )
    ]
    if not active_unattached:
        return None
    if draft is not None:
        for cand in active_unattached:
            if cand.draft_id == draft.id:
                return cand
    return active_unattached[0]


def _search_open_future_slot_for_product(
    workspace: Workspace,
    product: Product,
    content_kind: str,
    *,
    max_days_ahead: int = 7,
) -> dict[str, Any]:
    """Search the next 7 IST calendar days for an eligible slot and return full scheduling diagnostics."""
    if not PublishingSlot.objects.filter(workspace=workspace).exists():
        seed_default_schedule(workspace)

    now_ist = _ist_now()
    today_date = now_ist.date()
    day_checks: list[dict[str, Any]] = []
    horizon = max(1, int(max_days_ahead))

    for day_offset in range(0, horizon):
        target_date = today_date + timedelta(days=day_offset)
        date_str = target_date.isoformat()
        day_start = datetime.combine(target_date, time(0, 0), tzinfo=IST)
        day_end = day_start + timedelta(days=1)

        # Rule 1: Never repeat the same product on the candidate IST calendar date
        same_day_post_ids = [
            str(pid)
            for pid in ScheduledPost.objects.filter(
                workspace=workspace,
                product=product,
                scheduled_for__gte=day_start,
                scheduled_for__lt=day_end,
            )
            .exclude(status=ScheduledPost.Status.SKIPPED)
            .values_list("id", flat=True)
        ]
        if same_day_post_ids:
            cancelled_same_day = get_cancelled_post_ids_for_workspace(workspace, same_day_post_ids)
            same_day_active_ids = [pid for pid in same_day_post_ids if pid not in cancelled_same_day]
        else:
            same_day_active_ids = []

        if same_day_active_ids:
            day_checks.append(
                {
                    "date_ist": date_str,
                    "day_offset": day_offset,
                    "status": "blocked",
                    "outcome": OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY,
                    "reason": f"Product already scheduled on {date_str} (IST).",
                }
            )
            continue

        # Rule 2: Enforce workspace daily Image/Reel quota
        day_ref = datetime.combine(target_date, time(12, 0), tzinfo=IST)
        active_count = count_active_scheduled_posts(workspace, content_kind, target_dt=day_ref)
        limit = (
            int(workspace.max_reels_per_day or 2)
            if content_kind == "reel"
            else int(workspace.max_images_per_day or 6)
        )
        if active_count >= limit:
            day_checks.append(
                {
                    "date_ist": date_str,
                    "day_offset": day_offset,
                    "status": "blocked",
                    "outcome": OUTCOME_DAILY_QUOTA_REACHED,
                    "active_count": active_count,
                    "limit": limit,
                    "reason": f"Daily {content_kind} quota reached on {date_str} ({active_count}/{limit}).",
                }
            )
            continue

        # Rule 3: Locate earliest open future slot (> now_ist + 5 min)
        slots = list(
            PublishingSlot.objects.filter(
                workspace=workspace,
                is_active=True,
                content_kind=content_kind,
            ).order_by("time_ist")
        )
        if not slots:
            day_checks.append(
                {
                    "date_ist": date_str,
                    "day_offset": day_offset,
                    "status": "blocked",
                    "outcome": OUTCOME_RECOVERY_FAILED,
                    "reason": f"No active {content_kind} publishing slots configured.",
                }
            )
            continue

        passed_windows = 0
        claimed_slots = 0
        for slot in slots:
            slot_dt_ist = datetime.combine(target_date, slot.time_ist, tzinfo=IST)
            if slot_dt_ist <= now_ist + timedelta(minutes=5):
                passed_windows += 1
                continue
            idem = f"campaign:{workspace.id}:{date_str}:{slot.id}"
            slot_taken = (
                ScheduledPost.objects.filter(
                    workspace=workspace,
                    slot=slot,
                    scheduled_for__gte=day_start,
                    scheduled_for__lt=day_end,
                )
                .exclude(status=ScheduledPost.Status.SKIPPED)
                .exists()
            )
            idem_taken = (
                ScheduledPost.objects.filter(workspace=workspace, idempotency_key=idem)
                .exclude(status=ScheduledPost.Status.SKIPPED)
                .exists()
            )
            if slot_taken or idem_taken:
                claimed_slots += 1
                continue

            deferred_from_today = day_offset > 0
            if deferred_from_today:
                today_notes = [c["reason"] for c in day_checks if c.get("day_offset") == 0]
                prefix = today_notes[0] if today_notes else "Today IST slots unavailable"
                outcome = OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
                reason = (
                    f"{prefix}; assigned next eligible IST slot on "
                    f"{date_str} {slot.time_ist.strftime('%H:%M')} IST."
                )
            else:
                outcome = OUTCOME_AUTOMATICALLY_SCHEDULED
                reason = f"Assigned open IST slot on {date_str} {slot.time_ist.strftime('%H:%M')} IST."

            day_checks.append(
                {
                    "date_ist": date_str,
                    "day_offset": day_offset,
                    "status": "open",
                    "outcome": outcome,
                    "time_ist": slot.time_ist.strftime("%H:%M"),
                    "reason": reason,
                }
            )
            blocking_dates = [c["date_ist"] for c in day_checks if c.get("status") == "blocked"]
            return {
                "found": True,
                "target_date": target_date,
                "slot": slot,
                "day_offset": day_offset,
                "deferred_from_today": deferred_from_today,
                "outcome": outcome,
                "outcome_label": SCHEDULING_OUTCOME_LABELS[outcome],
                "reason": reason,
                "day_checks": day_checks,
                "blocking_dates": blocking_dates,
                "next_eligible_date_ist": date_str,
            }

        day_outcome = (
            OUTCOME_DAILY_QUOTA_REACHED
            if claimed_slots >= len(slots)
            else (
                OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
                if passed_windows > 0 and claimed_slots == 0
                else OUTCOME_DAILY_QUOTA_REACHED
            )
        )
        day_reason = (
            f"Today {content_kind} slot windows on {date_str} already passed."
            if passed_windows > 0 and claimed_slots == 0
            else f"All {content_kind} slots on {date_str} already claimed."
        )
        day_checks.append(
            {
                "date_ist": date_str,
                "day_offset": day_offset,
                "status": "blocked",
                "outcome": day_outcome,
                "reason": day_reason,
            }
        )

    outcomes_seen = [c.get("outcome") for c in day_checks]
    if OUTCOME_RECOVERY_FAILED in outcomes_seen and all(o == OUTCOME_RECOVERY_FAILED for o in outcomes_seen):
        blocking_outcome = OUTCOME_RECOVERY_FAILED
        blocking_reason = day_checks[0]["reason"]
    elif OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY in outcomes_seen and not all(
        o == OUTCOME_DAILY_QUOTA_REACHED for o in outcomes_seen
    ):
        blocking_outcome = OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY
        first_match = next(c for c in day_checks if c.get("outcome") == OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY)
        blocking_reason = (
            f"{first_match['reason']} No open {content_kind} slot without repeating the product "
            f"across the next {horizon} IST days."
        )
    elif OUTCOME_DAILY_QUOTA_REACHED in outcomes_seen:
        blocking_outcome = OUTCOME_DAILY_QUOTA_REACHED
        blocking_reason = (
            f"Daily {content_kind} quota reached across all {horizon} upcoming IST calendar days; "
            f"completed media preserved without rerendering."
        )
    else:
        blocking_outcome = OUTCOME_RECOVERY_FAILED
        blocking_reason = f"No eligible {content_kind} slot available in the next {horizon} IST days."

    blocking_dates = [c["date_ist"] for c in day_checks if c.get("status") == "blocked"]
    return {
        "found": False,
        "target_date": None,
        "slot": None,
        "day_offset": None,
        "deferred_from_today": False,
        "outcome": blocking_outcome,
        "outcome_label": SCHEDULING_OUTCOME_LABELS[blocking_outcome],
        "reason": blocking_reason,
        "day_checks": day_checks,
        "blocking_dates": blocking_dates,
        "next_eligible_date_ist": None,
    }


def _find_open_future_slot_for_product(
    workspace: Workspace,
    product: Product,
    content_kind: str,
    *,
    max_days_ahead: int = 7,
) -> tuple[date, PublishingSlot] | None:
    """Locate earliest open future IST slot (Today through +max_days_ahead-1) respecting caps & non-repetition."""
    search = _search_open_future_slot_for_product(
        workspace,
        product,
        content_kind,
        max_days_ahead=max_days_ahead,
    )
    if search["found"] and search["target_date"] and search["slot"]:
        return search["target_date"], search["slot"]
    return None


def _is_valid_completed_creative_asset(asset: MediaAsset, content_kind: str) -> bool:
    """Validate that a rendered MediaAsset is complete, non-fallback, and matches the target content_kind."""
    if not asset or not asset.storage_url or asset.used_text_only_fallback:
        return False
    codec = asset.codec_info if isinstance(asset.codec_info, dict) else {}
    if codec.get("kind") == "product_media":
        return False
    if content_kind == "reel":
        if asset.asset_type != MediaAsset.AssetType.VIDEO:
            return False
        if (asset.width and int(asset.width) != 1080) or (asset.height and int(asset.height) != 1920):
            return False
        if float(asset.duration_seconds or 0.0) < 15.0:
            return False
        if not bool(codec.get("music_only", True)):
            return False
        if not (codec.get("music_track_id") or codec.get("music_style")):
            return False
        return True
    if asset.asset_type != MediaAsset.AssetType.IMAGE:
        return False
    if (asset.width and int(asset.width) < 1080) or (asset.height and int(asset.height) < 1080):
        return False
    return True


def find_reusable_completed_media_v6(
    workspace: Workspace,
    product: Product,
    content_kind: str,
) -> MediaAsset | None:
    """Return an existing unused completed MediaAsset for (workspace, product, kind) to avoid duplicate renders."""
    expected_type = MediaAsset.AssetType.VIDEO if content_kind == "reel" else MediaAsset.AssetType.IMAGE
    candidates = list(
        MediaAsset.objects.filter(
            workspace=workspace,
            product=product,
            asset_type=expected_type,
            used_text_only_fallback=False,
        )
        .exclude(storage_url="")
        .order_by("-created_at")[:30]
    )
    for asset in candidates:
        if not _is_valid_completed_creative_asset(asset, content_kind):
            continue
        # Reuse assets that haven't already been published or attached to another post
        already_used = ScheduledPost.objects.filter(
            workspace=workspace,
            media_asset=asset,
        ).exists()
        if not already_used:
            return asset
    return None


def _resolve_draft_for_asset_v6(
    workspace: Workspace,
    product: Product,
    asset: MediaAsset,
    *,
    draft: ContentDraft | None = None,
    job: AutomationJob | None = None,
    scheduled_post: ScheduledPost | None = None,
) -> ContentDraft | None:
    """Locate the matching non-rejected ContentDraft for a rendered creative."""
    if scheduled_post and scheduled_post.draft_id:
        return scheduled_post.draft
    if draft and draft.workspace_id == workspace.id:
        return draft
    if job and isinstance(job.payload, dict) and job.payload.get("draft_id"):
        found = ContentDraft.objects.filter(
            id=job.payload["draft_id"],
            workspace=workspace,
        ).first()
        if found:
            return found
    if asset.asset_type == MediaAsset.AssetType.VIDEO:
        vp = (
            VideoProject.objects.filter(workspace=workspace, video_asset=asset)
            .select_related("draft")
            .order_by("-created_at")
            .first()
        )
        if vp and vp.draft:
            return vp.draft

    codec = asset.codec_info if isinstance(asset.codec_info, dict) else {}
    pref_lang = str(codec.get("language") or "").strip().lower()
    qs = ContentDraft.objects.filter(
        workspace=workspace,
        product=product,
    ).exclude(approval_status=ContentDraft.ApprovalStatus.REJECTED)
    if pref_lang in ("en", "ta"):
        lang_match = qs.filter(language=pref_lang).order_by("-created_at").first()
        if lang_match:
            return lang_match
    return qs.order_by("-created_at").first()


def _schedule_validated_creative_v6(
    workspace: Workspace,
    *,
    product: Product,
    draft: ContentDraft,
    asset: MediaAsset,
    content_kind: str,
    job: AutomationJob | None = None,
) -> dict[str, Any]:
    """Attach creative to an active unattached post or assign the next eligible future IST slot."""
    cfg = get_autopilot_v6_config(workspace)

    now_ist = _ist_now()

    # 1. Reuse if this exact asset already has a post, or attach to an unattached active future post
    existing = (
        ScheduledPost.objects.filter(workspace=workspace, media_asset=asset)
        .exclude(status=ScheduledPost.Status.SKIPPED)
        .first()
    )
    if not existing:
        existing = _find_reusable_unattached_future_post(
            workspace,
            product,
            content_kind,
            draft=draft,
            now_ist=now_ist,
        )

    if existing:
        updated_fields = []
        if existing.media_asset_id != asset.id:
            existing.media_asset = asset
            updated_fields.append("media_asset")
        if existing.draft_id is None and draft:
            existing.draft = draft
            updated_fields.append("draft")
        if updated_fields:
            updated_fields.append("updated_at")
            existing.save(update_fields=updated_fields)

        existing_date = existing.scheduled_for.astimezone(IST).date().isoformat()
        existing_time = existing.scheduled_for.astimezone(IST).strftime("%H:%M")
        dmeta = dict(draft.advantages_limitations or {})
        dmeta["scheduled_post_id"] = str(existing.id)
        dmeta["campaign_date_ist"] = existing_date
        dmeta["campaign_time_ist"] = existing_time
        dmeta.pop("auto_schedule_deferred", None)
        dmeta.pop("auto_schedule_deferred_reason", None)
        draft.advantages_limitations = dmeta
        draft.save(update_fields=["advantages_limitations", "updated_at"])

        if job is not None:
            jpay = dict(job.payload or {})
            if jpay.get("scheduled_post_id") != str(existing.id):
                jpay["scheduled_post_id"] = str(existing.id)
                job.payload = jpay
                job.save(update_fields=["payload", "updated_at"])

        existing_outcome = (
            OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
            if existing.scheduled_for.astimezone(IST).date() > now_ist.date()
            else OUTCOME_AUTOMATICALLY_SCHEDULED
        )
        return {
            "scheduled": True,
            "created_post": False,
            "deferred": False,
            "outcome": existing_outcome,
            "outcome_label": SCHEDULING_OUTCOME_LABELS[existing_outcome],
            "reason": (
                f"Attached completed {content_kind} to existing scheduled slot on "
                f"{existing_date} {existing_time} IST."
            ),
            "scheduled_post_id": str(existing.id),
            "date_ist": existing_date,
            "time_ist": existing_time,
            "blocking_dates": [],
            "next_eligible_date_ist": existing_date,
            "is_dry_run": existing.is_dry_run,
        }

    # 2. Prevent duplicates only when a genuinely active FUTURE post for (product, content_kind) is queued
    active_same_kind = _find_blocking_active_future_post(
        workspace,
        product,
        content_kind,
        now_ist=now_ist,
    )
    if active_same_kind:
        active_dt_ist = active_same_kind.scheduled_for.astimezone(IST)
        active_date_str = active_dt_ist.date().isoformat()
        return {
            "scheduled": True,
            "created_post": False,
            "deferred": False,
            "duplicate_prevented": True,
            "outcome": OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY,
            "outcome_label": SCHEDULING_OUTCOME_LABELS[OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY],
            "reason": (
                f"Product already has an active {content_kind} post scheduled for "
                f"{active_date_str} {active_dt_ist.strftime('%H:%M')} IST."
            ),
            "scheduled_post_id": str(active_same_kind.id),
            "date_ist": active_date_str,
            "time_ist": active_dt_ist.strftime("%H:%M"),
            "blocking_dates": [active_date_str],
            "next_eligible_date_ist": None,
            "is_dry_run": active_same_kind.is_dry_run,
        }

    if not cfg.get("auto_schedule_incremental", True) or workspace.global_pause or not workspace.automation_enabled:
        reason = "Workspace automation is paused or incremental auto-scheduling is disabled; media preserved for next eligible date."
        dmeta = dict(draft.advantages_limitations or {})
        dmeta["auto_schedule_deferred"] = True
        dmeta["auto_schedule_deferred_reason"] = reason
        dmeta["auto_schedule_outcome"] = OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
        draft.advantages_limitations = dmeta
        draft.save(update_fields=["advantages_limitations", "updated_at"])
        return {
            "scheduled": False,
            "created_post": False,
            "deferred": True,
            "outcome": OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE,
            "outcome_label": SCHEDULING_OUTCOME_LABELS[OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE],
            "reason": reason,
            "blocking_dates": [],
            "next_eligible_date_ist": None,
        }

    slot_search = _search_open_future_slot_for_product(workspace, product, content_kind, max_days_ahead=7)
    if not slot_search["found"]:
        reason = slot_search["reason"]
        block_outcome = slot_search["outcome"]
        dmeta = dict(draft.advantages_limitations or {})
        dmeta["auto_schedule_deferred"] = True
        dmeta["auto_schedule_deferred_reason"] = reason
        dmeta["auto_schedule_outcome"] = block_outcome
        dmeta["auto_schedule_blocking_dates"] = slot_search["blocking_dates"]
        draft.advantages_limitations = dmeta
        draft.save(update_fields=["advantages_limitations", "updated_at"])
        return {
            "scheduled": False,
            "created_post": False,
            "deferred": True,
            "outcome": block_outcome,
            "outcome_label": SCHEDULING_OUTCOME_LABELS[block_outcome],
            "reason": reason,
            "day_checks": slot_search["day_checks"],
            "blocking_dates": slot_search["blocking_dates"],
            "next_eligible_date_ist": None,
        }

    target_date = slot_search["target_date"]
    slot = slot_search["slot"]
    date_str = target_date.isoformat()
    slot_dt_ist = datetime.combine(target_date, slot.time_ist, tzinfo=IST)
    prep_lead = max(10, int(slot.prep_lead_minutes or workspace.prep_lead_minutes or 35))
    prepare_after = slot_dt_ist - timedelta(minutes=prep_lead)
    idem = _build_unique_campaign_idempotency_key(workspace, target_date, slot)

    live_permitted, _ = check_autopilot_live_publish_gate(workspace)
    is_dry_run = not live_permitted

    with transaction.atomic():
        post, created = ScheduledPost.objects.get_or_create(
            idempotency_key=idem,
            defaults={
                "workspace": workspace,
                "product": product,
                "draft": draft,
                "media_asset": asset,
                "slot": slot,
                "channel": "instagram",
                "content_kind": content_kind,
                "scheduled_for": slot_dt_ist,
                "prepare_after": prepare_after,
                "status": ScheduledPost.Status.PLANNED,
                "is_dry_run": is_dry_run,
            },
        )
        if not created:
            return {
                "scheduled": False,
                "created_post": False,
                "deferred": True,
                "outcome": OUTCOME_RECOVERY_FAILED,
                "outcome_label": SCHEDULING_OUTCOME_LABELS[OUTCOME_RECOVERY_FAILED],
                "reason": "Slot claimed concurrently before scheduling completed.",
            }

        outcome_key = slot_search["outcome"]
        dmeta = dict(draft.advantages_limitations or {})
        dmeta["scheduled_post_id"] = str(post.id)
        dmeta["campaign_date_ist"] = date_str
        dmeta["campaign_time_ist"] = slot.time_ist.strftime("%H:%M")
        dmeta["auto_schedule_outcome"] = outcome_key
        dmeta.pop("auto_schedule_deferred", None)
        dmeta.pop("auto_schedule_deferred_reason", None)
        draft.advantages_limitations = dmeta
        draft.save(update_fields=["advantages_limitations", "updated_at"])

        product.last_promoted_at = timezone.now()
        product.save(update_fields=["last_promoted_at", "updated_at"])

        enqueue_job(
            workspace,
            AutomationJob.JobType.PREPARE_PUBLISHING,
            idempotency_key=f"prepare_publishing:{post.id}",
            scheduled_for=prepare_after,
            payload={
                "daily_campaign": True,
                "autopilot_v6": True,
                "campaign_date_ist": date_str,
                "scheduled_post_id": str(post.id),
                "product_id": str(product.id),
                "product_title": product.title[:120],
                "draft_id": str(draft.id),
                "media_asset_id": str(asset.id),
                "channel": "instagram",
                "content_kind": content_kind,
                "is_dry_run": post.is_dry_run,
                "scheduled_for_ist": slot_dt_ist.isoformat(),
                "stage": "queued",
                "progress_pct": 0,
            },
        )
        AuditLog.objects.create(
            workspace=workspace,
            actor=None,
            action=ACTION_V6_AUTO_SCHEDULED,
            resource_type="ScheduledPost",
            resource_id=str(post.id),
            summary=(
                f"Autopilot V6 post-render scheduled {content_kind} for "
                f"{date_str} {slot.time_ist.strftime('%H:%M')} IST (dry_run={post.is_dry_run})."
            ),
            metadata={
                "automated_decision": True,
                "product_id": str(product.id),
                "media_asset_id": str(asset.id),
                "is_dry_run": post.is_dry_run,
                "outcome": outcome_key,
                "outcome_label": SCHEDULING_OUTCOME_LABELS[outcome_key],
                "deferred_to_next_date": bool(slot_search["deferred_from_today"]),
                "blocking_dates": slot_search["blocking_dates"],
                "next_eligible_date_ist": date_str,
            },
        )

    if job is not None:
        jpay = dict(job.payload or {})
        jpay["scheduled_post_id"] = str(post.id)
        jpay["autopilot_v6_finalized"] = True
        job.payload = jpay
        job.save(update_fields=["payload", "updated_at"])

    return {
        "scheduled": True,
        "created_post": True,
        "deferred": False,
        "deferred_to_next_date": bool(slot_search["deferred_from_today"]),
        "outcome": slot_search["outcome"],
        "outcome_label": slot_search["outcome_label"],
        "reason": slot_search["reason"],
        "day_checks": slot_search["day_checks"],
        "blocking_dates": slot_search["blocking_dates"],
        "next_eligible_date_ist": date_str,
        "scheduled_post_id": str(post.id),
        "date_ist": date_str,
        "time_ist": slot.time_ist.strftime("%H:%M"),
        "is_dry_run": post.is_dry_run,
    }


def finalize_autopilot_v6_rendered_creative(
    workspace: Workspace,
    *,
    asset: MediaAsset,
    draft: ContentDraft | None = None,
    scheduled_post: ScheduledPost | None = None,
    job: AutomationJob | None = None,
) -> dict[str, Any]:
    """Validate and auto-schedule a completed Image or Reel in Autopilot V6, even if scheduled_post_id was null."""
    if not is_autopilot_v6_enabled(workspace):
        return {"autopilot_v6": False, "ran": False}

    if asset.workspace_id != workspace.id:
        return {
            "autopilot_v6": True,
            "ran": False,
            "ok": False,
            "outcome": OUTCOME_RECOVERY_FAILED,
            "outcome_label": SCHEDULING_OUTCOME_LABELS[OUTCOME_RECOVERY_FAILED],
            "reason": "Asset belongs to another workspace.",
        }

    product = (
        (scheduled_post.product if scheduled_post and scheduled_post.product_id else None)
        or (draft.product if draft and draft.product_id else None)
        or asset.product
    )
    if not product or product.workspace_id != workspace.id:
        return {
            "autopilot_v6": True,
            "ran": False,
            "ok": False,
            "outcome": OUTCOME_RECOVERY_FAILED,
            "outcome_label": SCHEDULING_OUTCOME_LABELS[OUTCOME_RECOVERY_FAILED],
            "reason": "Product not found in workspace.",
        }

    content_kind = "reel" if asset.asset_type == MediaAsset.AssetType.VIDEO else "image"
    resolved_draft = _resolve_draft_for_asset_v6(
        workspace,
        product,
        asset,
        draft=draft,
        job=job,
        scheduled_post=scheduled_post,
    )

    if resolved_draft:
        dmeta = dict(resolved_draft.advantages_limitations or {})
        if dmeta.get("media_asset_id") != str(asset.id):
            dmeta["media_asset_id"] = str(asset.id)
            resolved_draft.advantages_limitations = dmeta
            resolved_draft.save(update_fields=["advantages_limitations", "updated_at"])

    # Resolve linked ScheduledPost only for this asset or an unattached active future slot
    target_post = scheduled_post
    if target_post is None:
        target_post = (
            ScheduledPost.objects.filter(workspace=workspace, media_asset=asset)
            .exclude(status=ScheduledPost.Status.SKIPPED)
            .first()
        )
    if target_post is None:
        target_post = _find_reusable_unattached_future_post(
            workspace,
            product,
            content_kind,
            draft=resolved_draft,
            now_ist=_ist_now(),
        )
    if target_post is not None and target_post.status not in (
        ScheduledPost.Status.PUBLISHED,
        ScheduledPost.Status.SKIPPED,
    ):
        upd = []
        if target_post.media_asset_id != asset.id:
            target_post.media_asset = asset
            upd.append("media_asset")
        if target_post.draft_id is None and resolved_draft:
            target_post.draft = resolved_draft
            upd.append("draft")
        if upd:
            upd.append("updated_at")
            target_post.save(update_fields=upd)

    if not resolved_draft:
        if job is not None:
            jpay = dict(job.payload or {})
            jpay["autopilot_v6_finalized"] = True
            jpay["quality_gate_passed"] = False
            jpay["recovery_failed_reason"] = "Missing ContentDraft for completed creative."
            job.payload = jpay
            job.save(update_fields=["payload", "updated_at"])
        return {
            "autopilot_v6": True,
            "ran": True,
            "ok": False,
            "quality_gate": {"passed": False, "checks": {}, "errors": []},
            "scheduled": False,
            "outcome": OUTCOME_RECOVERY_FAILED,
            "outcome_label": SCHEDULING_OUTCOME_LABELS[OUTCOME_RECOVERY_FAILED],
            "reason": "Missing ContentDraft for completed creative.",
        }

    gate_res = evaluate_creative_quality_gate_v6(
        workspace=workspace,
        product=product,
        draft=resolved_draft,
        asset=asset,
        content_kind=content_kind,
        post=target_post,
    )
    if not gate_res["passed"]:
        if job is not None:
            jpay = dict(job.payload or {})
            jpay["autopilot_v6_finalized"] = True
            jpay["quality_gate_passed"] = False
            job.payload = jpay
            job.save(update_fields=["payload", "updated_at"])
        err_summary = "; ".join(gate_res.get("errors") or ["Quality gate validation failed."])
        return {
            "autopilot_v6": True,
            "ran": True,
            "ok": False,
            "quality_gate": gate_res,
            "scheduled": False,
            "outcome": OUTCOME_QUALITY_VALIDATION_BLOCKED,
            "outcome_label": SCHEDULING_OUTCOME_LABELS[OUTCOME_QUALITY_VALIDATION_BLOCKED],
            "reason": err_summary,
        }

    if target_post is not None:
        # Ensure PREPARE_PUBLISHING job exists for this post
        if target_post.status == ScheduledPost.Status.PLANNED:
            prep_after = target_post.prepare_after or (target_post.scheduled_for - timedelta(minutes=35))
            enqueue_job(
                workspace,
                AutomationJob.JobType.PREPARE_PUBLISHING,
                idempotency_key=f"prepare_publishing:{target_post.id}",
                scheduled_for=prep_after,
                payload={
                    "daily_campaign": True,
                    "autopilot_v6": True,
                    "campaign_date_ist": target_post.scheduled_for.astimezone(IST).date().isoformat(),
                    "scheduled_post_id": str(target_post.id),
                    "product_id": str(product.id),
                    "product_title": product.title[:120],
                    "draft_id": str(resolved_draft.id) if resolved_draft else None,
                    "media_asset_id": str(asset.id),
                    "channel": target_post.channel,
                    "content_kind": content_kind,
                    "is_dry_run": target_post.is_dry_run,
                    "scheduled_for_ist": target_post.scheduled_for.astimezone(IST).isoformat(),
                    "stage": "queued",
                    "progress_pct": 0,
                },
            )
        if job is not None:
            jpay = dict(job.payload or {})
            jpay["autopilot_v6_finalized"] = True
            jpay["quality_gate_passed"] = True
            jpay["scheduled_post_id"] = str(target_post.id)
            job.payload = jpay
            job.save(update_fields=["payload", "updated_at"])
        post_dt_ist = target_post.scheduled_for.astimezone(IST)
        post_outcome = (
            OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
            if post_dt_ist.date() > _ist_now().date()
            else OUTCOME_AUTOMATICALLY_SCHEDULED
        )
        return {
            "autopilot_v6": True,
            "ran": True,
            "ok": True,
            "quality_gate": gate_res,
            "scheduled": True,
            "created_post": False,
            "outcome": post_outcome,
            "outcome_label": SCHEDULING_OUTCOME_LABELS[post_outcome],
            "reason": (
                f"Attached completed {content_kind} to scheduled slot on "
                f"{post_dt_ist.date().isoformat()} {post_dt_ist.strftime('%H:%M')} IST."
            ),
            "date_ist": post_dt_ist.date().isoformat(),
            "time_ist": post_dt_ist.strftime("%H:%M"),
            "scheduled_post_id": str(target_post.id),
        }

    sched_res = _schedule_validated_creative_v6(
        workspace,
        product=product,
        draft=resolved_draft,
        asset=asset,
        content_kind=content_kind,
        job=job,
    )
    if job is not None:
        jpay = dict(job.payload or {})
        jpay["autopilot_v6_finalized"] = True
        jpay["quality_gate_passed"] = True
        if sched_res.get("scheduled_post_id"):
            jpay["scheduled_post_id"] = sched_res["scheduled_post_id"]
        job.payload = jpay
        job.save(update_fields=["payload", "updated_at"])

    return {
        "autopilot_v6": True,
        "ran": True,
        "ok": True,
        "quality_gate": gate_res,
        **sched_res,
    }


def _collect_completed_creative_candidates(
    workspace: Workspace,
    *,
    lookback_days: int = 60,
) -> tuple[list[MediaAsset], dict[str, AutomationJob]]:
    """Collect completed rendered Image/Reel MediaAssets (excluding raw product_media) + linked jobs."""
    cutoff = timezone.now() - timedelta(days=max(1, int(lookback_days)))
    completed_jobs = list(
        AutomationJob.objects.filter(
            workspace=workspace,
            job_type__in=[AutomationJob.JobType.RENDER_IMAGE, AutomationJob.JobType.RENDER_VIDEO],
            status=AutomationJob.Status.COMPLETED,
            updated_at__gte=cutoff,
        ).order_by("-updated_at")[:80]
    )
    job_by_asset_id: dict[str, AutomationJob] = {}
    for cj in completed_jobs:
        pl = cj.payload if isinstance(cj.payload, dict) else {}
        aid = pl.get("media_asset_id")
        if aid and str(aid) not in job_by_asset_id:
            job_by_asset_id[str(aid)] = cj

    recent_assets = list(
        MediaAsset.objects.filter(
            workspace=workspace,
            asset_type__in=[MediaAsset.AssetType.IMAGE, MediaAsset.AssetType.VIDEO],
            created_at__gte=cutoff,
        )
        .exclude(storage_url="")
        .select_related("product")
        .order_by("-created_at")[:150]
    )
    seen_ids = {str(a.id) for a in recent_assets}
    extra_ids: list[str] = [aid for aid in job_by_asset_id if aid not in seen_ids]
    completed_vps = (
        VideoProject.objects.filter(
            workspace=workspace,
            render_status=VideoProject.RenderStatus.COMPLETED,
            video_asset__isnull=False,
            updated_at__gte=cutoff,
        )
        .only("video_asset_id")
        .order_by("-updated_at")[:50]
    )
    for vp in completed_vps:
        vid = str(vp.video_asset_id)
        if vid not in seen_ids and vid not in extra_ids:
            extra_ids.append(vid)

    if extra_ids:
        extra_assets = list(
            MediaAsset.objects.filter(
                workspace=workspace,
                id__in=extra_ids,
                asset_type__in=[MediaAsset.AssetType.IMAGE, MediaAsset.AssetType.VIDEO],
            )
            .exclude(storage_url="")
            .select_related("product")
        )
        recent_assets.extend(extra_assets)

    creative_assets = [
        a
        for a in recent_assets
        if (a.codec_info if isinstance(a.codec_info, dict) else {}).get("kind") != "product_media"
    ]
    return creative_assets, job_by_asset_id


def diagnose_unscheduled_completed_creatives_v6(
    workspace: Workspace,
    *,
    lookback_days: int = 60,
) -> dict[str, Any]:
    """Read-only diagnostic summary of every completed unscheduled creative and its scheduling outcome."""
    cfg = get_autopilot_v6_config(workspace)
    creative_assets, job_by_asset_id = _collect_completed_creative_candidates(
        workspace, lookback_days=lookback_days
    )
    reason_counts = _empty_reason_counts()
    items: list[dict[str, Any]] = []
    seen_product_kinds: set[tuple[str, str]] = set()

    for asset in creative_assets:
        if ScheduledPost.objects.filter(workspace=workspace, media_asset=asset).exists():
            continue

        kind = "reel" if asset.asset_type == MediaAsset.AssetType.VIDEO else "image"
        product = asset.product
        prod_title = product.title if product else "Unknown product"

        if not product or product.workspace_id != workspace.id:
            outcome = OUTCOME_RECOVERY_FAILED
            reason = "Product not found in workspace."
            reason_counts[outcome] += 1
            items.append(
                {
                    "asset_id": str(asset.id),
                    "product_id": str(asset.product_id) if asset.product_id else None,
                    "product_title": prod_title,
                    "content_kind": kind,
                    "storage_url": asset.storage_url,
                    "width": asset.width,
                    "height": asset.height,
                    "duration_seconds": asset.duration_seconds,
                    "created_at": asset.created_at.astimezone(IST).isoformat() if asset.created_at else None,
                    "outcome": outcome,
                    "outcome_label": SCHEDULING_OUTCOME_LABELS[outcome],
                    "reason": reason,
                    "quality_gate_passed": False,
                    "quality_errors": [reason],
                    "blocking_dates": [],
                    "next_eligible_date_ist": None,
                    "candidate_next_date_ist": None,
                    "candidate_next_time_ist": None,
                }
            )
            continue

        pk = (str(product.id), kind)
        if pk in seen_product_kinds:
            continue
        seen_product_kinds.add(pk)

        linked_job = job_by_asset_id.get(str(asset.id))
        resolved_draft = _resolve_draft_for_asset_v6(
            workspace,
            product,
            asset,
            job=linked_job,
        )

        if not resolved_draft:
            outcome = OUTCOME_RECOVERY_FAILED
            reason = "Missing ContentDraft for completed creative."
            reason_counts[outcome] += 1
            items.append(
                {
                    "asset_id": str(asset.id),
                    "product_id": str(product.id),
                    "product_title": prod_title,
                    "content_kind": kind,
                    "storage_url": asset.storage_url,
                    "width": asset.width,
                    "height": asset.height,
                    "duration_seconds": asset.duration_seconds,
                    "created_at": asset.created_at.astimezone(IST).isoformat() if asset.created_at else None,
                    "outcome": outcome,
                    "outcome_label": SCHEDULING_OUTCOME_LABELS[outcome],
                    "reason": reason,
                    "quality_gate_passed": False,
                    "quality_errors": [],
                    "blocking_dates": [],
                    "next_eligible_date_ist": None,
                    "candidate_next_date_ist": None,
                    "candidate_next_time_ist": None,
                }
            )
            continue

        # Read-only quality checks matching evaluate_creative_quality_gate_v6
        q_errors: list[str] = []
        if product.status != Product.Status.APPROVED or product.merchant_restricted:
            q_errors.append("Product is not verified/approved or is merchant-restricted.")
        if not product.affiliate_url or "pending-affiliate-link" in product.affiliate_url.lower():
            q_errors.append("Valid product affiliate link is missing.")
        if resolved_draft.approval_status == ContentDraft.ApprovalStatus.REJECTED:
            q_errors.append("Content draft is rejected.")
        else:
            if not (resolved_draft.short_caption or "").strip():
                q_errors.append("Caption is empty.")
            if not (resolved_draft.affiliate_disclosure or "").strip():
                q_errors.append("Affiliate disclosure is missing.")
            if resolved_draft.language == "ta" and not bool(resolved_draft.script_validation_passed):
                q_errors.append("Tamil script check failed.")

        codec = asset.codec_info if isinstance(asset.codec_info, dict) else {}
        if asset.used_text_only_fallback:
            q_errors.append("Render fell back to text-only mode without authorized product image.")
        if kind == "reel":
            if (asset.width and int(asset.width) != 1080) or (asset.height and int(asset.height) != 1920):
                q_errors.append(f"Reel dimensions invalid ({asset.width}x{asset.height}).")
            if float(asset.duration_seconds or 0.0) < 15.0:
                q_errors.append(f"Reel duration too short ({asset.duration_seconds or 0}s < 15s).")
            if not (bool(codec.get("music_only", True)) and bool(codec.get("music_track_id") or codec.get("music_style"))):
                q_errors.append("Music-only soundtrack metadata missing.")
        else:
            if (asset.width and int(asset.width) < 1080) or (asset.height and int(asset.height) < 1080):
                q_errors.append(f"Image resolution invalid ({asset.width}x{asset.height}).")

        media_check = verify_media_identity_and_quality(product)
        if not bool(media_check.get("ready_for_content")):
            q_errors.append("Product lacks verified authorized source media.")

        if q_errors:
            outcome = OUTCOME_QUALITY_VALIDATION_BLOCKED
            reason_counts[outcome] += 1
            items.append(
                {
                    "asset_id": str(asset.id),
                    "product_id": str(product.id),
                    "product_title": prod_title,
                    "content_kind": kind,
                    "storage_url": asset.storage_url,
                    "width": asset.width,
                    "height": asset.height,
                    "duration_seconds": asset.duration_seconds,
                    "created_at": asset.created_at.astimezone(IST).isoformat() if asset.created_at else None,
                    "outcome": outcome,
                    "outcome_label": SCHEDULING_OUTCOME_LABELS[outcome],
                    "reason": "; ".join(q_errors),
                    "quality_gate_passed": False,
                    "quality_errors": q_errors,
                    "blocking_dates": [],
                    "next_eligible_date_ist": None,
                    "candidate_next_date_ist": None,
                    "candidate_next_time_ist": None,
                }
            )
            continue

        # Check active future post of same kind awaiting attachment vs another active future post already carrying media
        now_ist = _ist_now()
        unattached_post = _find_reusable_unattached_future_post(
            workspace,
            product,
            kind,
            draft=resolved_draft,
            now_ist=now_ist,
        )
        if unattached_post:
            p_dt = unattached_post.scheduled_for.astimezone(IST)
            outcome = (
                OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
                if p_dt.date() > now_ist.date()
                else OUTCOME_AUTOMATICALLY_SCHEDULED
            )
            reason_counts[outcome] += 1
            items.append(
                {
                    "asset_id": str(asset.id),
                    "product_id": str(product.id),
                    "product_title": prod_title,
                    "content_kind": kind,
                    "storage_url": asset.storage_url,
                    "width": asset.width,
                    "height": asset.height,
                    "duration_seconds": asset.duration_seconds,
                    "created_at": asset.created_at.astimezone(IST).isoformat() if asset.created_at else None,
                    "outcome": outcome,
                    "outcome_label": SCHEDULING_OUTCOME_LABELS[outcome],
                    "reason": (
                        f"Ready to attach to existing scheduled {kind} slot on "
                        f"{p_dt.date().isoformat()} {p_dt.strftime('%H:%M')} IST."
                    ),
                    "quality_gate_passed": True,
                    "quality_errors": [],
                    "blocking_dates": [],
                    "next_eligible_date_ist": p_dt.date().isoformat(),
                    "candidate_next_date_ist": p_dt.date().isoformat(),
                    "candidate_next_time_ist": p_dt.strftime("%H:%M"),
                }
            )
            continue

        active_same_kind = _find_blocking_active_future_post(
            workspace,
            product,
            kind,
            now_ist=now_ist,
        )
        if active_same_kind:
            a_dt = active_same_kind.scheduled_for.astimezone(IST)
            a_date_str = a_dt.date().isoformat()
            outcome = OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY
            reason_counts[outcome] += 1
            items.append(
                {
                    "asset_id": str(asset.id),
                    "product_id": str(product.id),
                    "product_title": prod_title,
                    "content_kind": kind,
                    "storage_url": asset.storage_url,
                    "width": asset.width,
                    "height": asset.height,
                    "duration_seconds": asset.duration_seconds,
                    "created_at": asset.created_at.astimezone(IST).isoformat() if asset.created_at else None,
                    "outcome": outcome,
                    "outcome_label": SCHEDULING_OUTCOME_LABELS[outcome],
                    "reason": (
                        f"Product already has an active {kind} post scheduled for "
                        f"{a_date_str} {a_dt.strftime('%H:%M')} IST."
                    ),
                    "quality_gate_passed": True,
                    "quality_errors": [],
                    "blocking_dates": [a_date_str],
                    "next_eligible_date_ist": None,
                    "candidate_next_date_ist": a_date_str,
                    "candidate_next_time_ist": a_dt.strftime("%H:%M"),
                }
            )
            continue

        search = _search_open_future_slot_for_product(workspace, product, kind, max_days_ahead=7)
        if not search["found"]:
            outcome = search["outcome"]
            reason_counts[outcome] += 1
            items.append(
                {
                    "asset_id": str(asset.id),
                    "product_id": str(product.id),
                    "product_title": prod_title,
                    "content_kind": kind,
                    "storage_url": asset.storage_url,
                    "width": asset.width,
                    "height": asset.height,
                    "duration_seconds": asset.duration_seconds,
                    "created_at": asset.created_at.astimezone(IST).isoformat() if asset.created_at else None,
                    "outcome": outcome,
                    "outcome_label": SCHEDULING_OUTCOME_LABELS[outcome],
                    "reason": search["reason"],
                    "quality_gate_passed": True,
                    "quality_errors": [],
                    "checked_days": search["day_checks"],
                    "blocking_dates": search["blocking_dates"],
                    "next_eligible_date_ist": None,
                    "candidate_next_date_ist": None,
                    "candidate_next_time_ist": None,
                }
            )
            continue

        next_date_str = search["target_date"].isoformat()
        next_time_str = search["slot"].time_ist.strftime("%H:%M")
        if not cfg.get("enabled") or not cfg.get("auto_schedule_incremental", True) or workspace.global_pause or not workspace.automation_enabled:
            outcome = OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
            reason = (
                f"Workspace automation paused or disabled; next eligible IST slot is "
                f"{next_date_str} {next_time_str} IST."
            )
        else:
            outcome = search["outcome"]
            reason = search["reason"]

        reason_counts[outcome] += 1
        items.append(
            {
                "asset_id": str(asset.id),
                "product_id": str(product.id),
                "product_title": prod_title,
                "content_kind": kind,
                "storage_url": asset.storage_url,
                "width": asset.width,
                "height": asset.height,
                "duration_seconds": asset.duration_seconds,
                "created_at": asset.created_at.astimezone(IST).isoformat() if asset.created_at else None,
                "outcome": outcome,
                "outcome_label": SCHEDULING_OUTCOME_LABELS[outcome],
                "reason": reason,
                "quality_gate_passed": True,
                "quality_errors": [],
                "checked_days": search["day_checks"],
                "blocking_dates": search["blocking_dates"],
                "next_eligible_date_ist": next_date_str,
                "candidate_next_date_ist": next_date_str,
                "candidate_next_time_ist": next_time_str,
            }
        )

    return {
        "unscheduled_creatives_count": len(items),
        "unscheduled_creatives": items,
        "reason_counts": reason_counts,
        "outcome_labels": SCHEDULING_OUTCOME_LABELS,
    }


def _record_recovery_audit_log_v6(
    workspace: Workspace,
    *,
    worker_id: str,
    evaluated_count: int,
    attached_posts: int,
    validated_count: int,
    scheduled_count: int,
    deferred_count: int,
    blocked_count: int,
    failed_count: int,
    reason_counts: dict[str, int],
    creatives: list[dict[str, Any]],
) -> None:
    """Persist Autopilot V6 recovery results and reason counts to AuditLog without noisy duplicate chatter."""
    has_activity = bool(
        evaluated_count
        or attached_posts
        or scheduled_count
        or deferred_count
        or blocked_count
        or failed_count
        or worker_id == "autopilot_v6_manual"
    )
    if not has_activity:
        return

    latest = (
        AuditLog.objects.filter(workspace=workspace, action=ACTION_V6_RECOVERY_EXECUTED)
        .order_by("-created_at")
        .first()
    )
    if (
        latest
        and worker_id != "autopilot_v6_manual"
        and scheduled_count == 0
        and attached_posts == 0
        and (timezone.now() - latest.created_at) < timedelta(minutes=15)
    ):
        prev_meta = latest.metadata if isinstance(latest.metadata, dict) else {}
        if prev_meta.get("reason_counts") == reason_counts and prev_meta.get("evaluated_count") == evaluated_count:
            return

    AuditLog.objects.create(
        workspace=workspace,
        actor=None,
        action=ACTION_V6_RECOVERY_EXECUTED,
        resource_type="Workspace",
        resource_id=str(workspace.id),
        summary=(
            f"Autopilot V6 recovery evaluated {evaluated_count} creative(s): "
            f"{scheduled_count + attached_posts} scheduled, {deferred_count} deferred, "
            f"{blocked_count} quality-blocked, {failed_count} failed."
        ),
        metadata={
            "automated_decision": worker_id != "autopilot_v6_manual",
            "worker_id": worker_id,
            "evaluated_count": evaluated_count,
            "attached_posts": attached_posts,
            "validated_count": validated_count,
            "scheduled_count": scheduled_count,
            "deferred_count": deferred_count,
            "blocked_count": blocked_count,
            "failed_count": failed_count,
            "reason_counts": reason_counts,
            "outcome_labels": SCHEDULING_OUTCOME_LABELS,
            "creatives": creatives[:25],
        },
    )


def recover_and_schedule_autopilot_v6_creatives(
    workspace: Workspace,
    *,
    worker_id: str = "scheduler",
    lookback_days: int = 60,
) -> dict[str, Any]:
    """Reevaluate completed unscheduled Autopilot creatives across 7 IST days and record per-creative outcomes."""
    if not is_autopilot_v6_enabled(workspace):
        return {
            "workspace_id": str(workspace.id),
            "skipped": True,
            "reason": "Autopilot V6 disabled.",
            "evaluated_count": 0,
            "attached_posts": 0,
            "validated_count": 0,
            "scheduled_count": 0,
            "deferred_count": 0,
            "blocked_count": 0,
            "failed_count": 0,
            "reason_counts": _empty_reason_counts(),
            "outcome_labels": SCHEDULING_OUTCOME_LABELS,
            "creatives": [],
        }

    attached_posts = 0
    validated_count = 0
    scheduled_count = 0
    deferred_count = 0
    blocked_count = 0
    failed_count = 0
    reason_counts = _empty_reason_counts()
    creatives: list[dict[str, Any]] = []
    processed_asset_ids: set[str] = set()

    now_ist = _ist_now()

    # 1. Attach any valid completed MediaAssets to active future PLANNED ScheduledPosts lacking media_asset
    unattached_candidates = list(
        ScheduledPost.objects.filter(
            workspace=workspace,
            status=ScheduledPost.Status.PLANNED,
            media_asset__isnull=True,
        )
        .select_related("workspace", "product", "draft")
        .order_by("scheduled_for")[:40]
    )
    unattached_completed, unattached_published, unattached_cancelled = _completed_and_cancelled_post_ids(
        workspace, [str(p.id) for p in unattached_candidates]
    )
    unattached_posts = [
        p
        for p in unattached_candidates
        if _is_active_future_scheduled_post(
            p,
            now_ist=now_ist,
            completed_publish_ids=unattached_completed,
            published_post_ids=unattached_published,
            cancelled_ids=unattached_cancelled,
        )
    ][:20]
    for post in unattached_posts:
        kind = post.content_kind or "image"
        reusable = find_reusable_completed_media_v6(workspace, post.product, kind)
        if not reusable:
            continue
        processed_asset_ids.add(str(reusable.id))
        try:
            res = finalize_autopilot_v6_rendered_creative(
                workspace,
                asset=reusable,
                draft=post.draft,
                scheduled_post=post,
            )
            outcome = res.get("outcome") or (
                OUTCOME_QUALITY_VALIDATION_BLOCKED
                if not res.get("quality_gate", {}).get("passed", True)
                else OUTCOME_AUTOMATICALLY_SCHEDULED
            )
            if res.get("ok"):
                attached_posts += 1
                if res.get("quality_gate", {}).get("passed"):
                    validated_count += 1
            elif outcome == OUTCOME_QUALITY_VALIDATION_BLOCKED:
                blocked_count += 1
            else:
                failed_count += 1

            post_date_ist = res.get("date_ist") or post.scheduled_for.astimezone(IST).date().isoformat()
            reason_counts[outcome] = reason_counts.get(outcome, 0) + 1
            creatives.append(
                {
                    "asset_id": str(reusable.id),
                    "product_id": str(post.product_id),
                    "product_title": post.product.title if post.product else "Product",
                    "content_kind": kind,
                    "outcome": outcome,
                    "outcome_label": SCHEDULING_OUTCOME_LABELS.get(outcome, outcome),
                    "reason": res.get("reason") or SCHEDULING_OUTCOME_LABELS.get(outcome, ""),
                    "scheduled_post_id": str(post.id),
                    "date_ist": post_date_ist,
                    "time_ist": res.get("time_ist") or post.scheduled_for.astimezone(IST).strftime("%H:%M"),
                    "blocking_dates": res.get("blocking_dates") or [],
                    "next_eligible_date_ist": res.get("next_eligible_date_ist") or (post_date_ist if res.get("ok") else None),
                    "quality_errors": (res.get("quality_gate") or {}).get("errors") or [],
                }
            )
        except Exception as exc:
            failed_count += 1
            reason_counts[OUTCOME_RECOVERY_FAILED] += 1
            creatives.append(
                {
                    "asset_id": str(reusable.id),
                    "product_id": str(post.product_id),
                    "product_title": post.product.title if post.product else "Product",
                    "content_kind": kind,
                    "outcome": OUTCOME_RECOVERY_FAILED,
                    "outcome_label": SCHEDULING_OUTCOME_LABELS[OUTCOME_RECOVERY_FAILED],
                    "reason": sanitize_error_message(str(exc)),
                    "scheduled_post_id": str(post.id),
                    "date_ist": None,
                    "time_ist": None,
                    "blocking_dates": [],
                    "next_eligible_date_ist": None,
                    "quality_errors": [],
                }
            )

    # 2. Recover completed MediaAssets (from RENDER_IMAGE / RENDER_VIDEO jobs, VideoProjects, or direct assets)
    recent_assets, job_by_asset_id = _collect_completed_creative_candidates(
        workspace, lookback_days=lookback_days
    )
    seen_product_kinds: set[tuple[str, str]] = set()

    for asset in recent_assets:
        if str(asset.id) in processed_asset_ids:
            continue
        processed_asset_ids.add(str(asset.id))
        kind = "reel" if asset.asset_type == MediaAsset.AssetType.VIDEO else "image"

        # Skip assets already linked to any ScheduledPost (active, published, or explicitly cancelled)
        if ScheduledPost.objects.filter(workspace=workspace, media_asset=asset).exists():
            continue

        if not asset.product_id or not asset.product:
            failed_count += 1
            reason_counts[OUTCOME_RECOVERY_FAILED] += 1
            creatives.append(
                {
                    "asset_id": str(asset.id),
                    "product_id": None,
                    "product_title": "Unknown product",
                    "content_kind": kind,
                    "outcome": OUTCOME_RECOVERY_FAILED,
                    "outcome_label": SCHEDULING_OUTCOME_LABELS[OUTCOME_RECOVERY_FAILED],
                    "reason": "Product not found in workspace.",
                    "scheduled_post_id": None,
                    "date_ist": None,
                    "time_ist": None,
                    "blocking_dates": [],
                    "next_eligible_date_ist": None,
                    "quality_errors": ["Product not found in workspace."],
                }
            )
            continue

        pk = (str(asset.product_id), kind)
        if pk in seen_product_kinds:
            continue
        seen_product_kinds.add(pk)

        # Record diagnostic & skip creating duplicates only when an active FUTURE post of same kind is queued
        active_same_kind = _find_blocking_active_future_post(
            workspace,
            asset.product,
            kind,
            now_ist=now_ist,
        )
        if active_same_kind:
            active_dt = active_same_kind.scheduled_for.astimezone(IST)
            active_date_str = active_dt.date().isoformat()
            reason_counts[OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY] += 1
            creatives.append(
                {
                    "asset_id": str(asset.id),
                    "product_id": str(asset.product_id),
                    "product_title": asset.product.title,
                    "content_kind": kind,
                    "outcome": OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY,
                    "outcome_label": SCHEDULING_OUTCOME_LABELS[OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY],
                    "reason": (
                        f"Product already has an active {kind} post scheduled for "
                        f"{active_date_str} {active_dt.strftime('%H:%M')} IST."
                    ),
                    "scheduled_post_id": str(active_same_kind.id),
                    "date_ist": active_date_str,
                    "time_ist": active_dt.strftime("%H:%M"),
                    "blocking_dates": [active_date_str],
                    "next_eligible_date_ist": None,
                    "quality_errors": [],
                }
            )
            continue

        linked_job = job_by_asset_id.get(str(asset.id))
        try:
            res = finalize_autopilot_v6_rendered_creative(
                workspace,
                asset=asset,
                job=linked_job,
            )
            gate = res.get("quality_gate") or {}
            if gate.get("passed"):
                validated_count += 1

            outcome = res.get("outcome")
            if not outcome:
                if not gate.get("passed", True):
                    outcome = OUTCOME_QUALITY_VALIDATION_BLOCKED
                elif res.get("created_post"):
                    outcome = (
                        OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
                        if res.get("deferred_to_next_date")
                        else OUTCOME_AUTOMATICALLY_SCHEDULED
                    )
                elif res.get("deferred"):
                    outcome = OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
                else:
                    outcome = OUTCOME_RECOVERY_FAILED

            if res.get("created_post"):
                scheduled_count += 1
            elif outcome == OUTCOME_QUALITY_VALIDATION_BLOCKED:
                blocked_count += 1
            elif outcome == OUTCOME_RECOVERY_FAILED:
                failed_count += 1
            elif res.get("deferred"):
                deferred_count += 1

            reason_counts[outcome] = reason_counts.get(outcome, 0) + 1
            creatives.append(
                {
                    "asset_id": str(asset.id),
                    "product_id": str(asset.product_id),
                    "product_title": asset.product.title,
                    "content_kind": kind,
                    "outcome": outcome,
                    "outcome_label": SCHEDULING_OUTCOME_LABELS.get(outcome, outcome),
                    "reason": res.get("reason") or SCHEDULING_OUTCOME_LABELS.get(outcome, ""),
                    "scheduled_post_id": res.get("scheduled_post_id"),
                    "date_ist": res.get("date_ist"),
                    "time_ist": res.get("time_ist"),
                    "blocking_dates": res.get("blocking_dates") or [],
                    "next_eligible_date_ist": res.get("next_eligible_date_ist") or res.get("date_ist"),
                    "quality_errors": gate.get("errors") or [],
                }
            )
        except Exception as exc:
            failed_count += 1
            reason_counts[OUTCOME_RECOVERY_FAILED] += 1
            creatives.append(
                {
                    "asset_id": str(asset.id),
                    "product_id": str(asset.product_id),
                    "product_title": asset.product.title,
                    "content_kind": kind,
                    "outcome": OUTCOME_RECOVERY_FAILED,
                    "outcome_label": SCHEDULING_OUTCOME_LABELS[OUTCOME_RECOVERY_FAILED],
                    "reason": sanitize_error_message(str(exc)),
                    "scheduled_post_id": None,
                    "date_ist": None,
                    "time_ist": None,
                    "quality_errors": [],
                }
            )

    _record_recovery_audit_log_v6(
        workspace,
        worker_id=worker_id,
        evaluated_count=len(creatives),
        attached_posts=attached_posts,
        validated_count=validated_count,
        scheduled_count=scheduled_count,
        deferred_count=deferred_count,
        blocked_count=blocked_count,
        failed_count=failed_count,
        reason_counts=reason_counts,
        creatives=creatives,
    )

    return {
        "workspace_id": str(workspace.id),
        "worker_id": worker_id,
        "skipped": False,
        "evaluated_count": len(creatives),
        "attached_posts": attached_posts,
        "validated_count": validated_count,
        "scheduled_count": scheduled_count,
        "deferred_count": deferred_count,
        "blocked_count": blocked_count,
        "failed_count": failed_count,
        "reason_counts": reason_counts,
        "outcome_labels": SCHEDULING_OUTCOME_LABELS,
        "creatives": creatives,
    }


def _build_tracked_storefront_link(workspace: Workspace, product: Product) -> dict[str, str]:
    from urllib.parse import quote

    frontend_base = (getattr(settings, "FRONTEND_URL", "") or "http://localhost:3000").rstrip("/")
    link_obj, _ = ensure_trackable_affiliate_link(workspace, product)
    short_code = link_obj.short_code if link_obj else ""
    storefront_url = f"{frontend_base}/?storefront={quote(workspace.slug)}&product={product.id}"
    if short_code:
        storefront_url += f"&ref={quote(short_code)}"
    return {"short_code": short_code, "storefront_url": storefront_url}


def run_autopilot_v6_for_product(
    workspace: Workspace,
    product: Product,
    *,
    asin: str | None = None,
    catalog_client: Any = None,
    http_get: Any = None,
    resolve_dns: bool = True,
    notify_telegram: bool = True,
) -> dict[str, Any]:
    """Execute end-to-end Autopilot V6 pipeline after owner submits an affiliate link.

    1. Resolve any unexpanded shortlink (e.g. legacy link.amazon) -> classify link resolution errors cleanly.
    2. Acquire authorized product info (never scrapes Amazon) -> classify metadata gaps cleanly.
    3. Acquire & verify authorized product image -> classify authorized media errors cleanly.
    4. Auto-validate product under owner-authorized policy (no fabricated human log).
    5. Generate bilingual EN/TA captions (Gemini free tier + deterministic fallback).
    6. Queue Pillow graphic + FFmpeg music-only Reel renders using all 15 unified presets.
    7. Schedule incrementally into open Today/Tomorrow IST slots (capped at 6 img / 2 reel).
    """
    from apps.commerce.intake_v4 import (
        _is_shortlink_host,
        extract_normalized_amazon_asin,
        resolve_shortlink_safely,
        verify_product_completeness_v4,
    )

    cfg = get_autopilot_v6_config(workspace)
    if not cfg.get("enabled"):
        return {"ran": False, "reason": "Autopilot V6 is disabled (Manual mode active)."}

    pid = str(product.id)
    summary: dict[str, Any] = {
        "ok": True,
        "ran": True,
        "skipped": False,
        "product_id": pid,
        "execution_mode": cfg["execution_mode"],
        "stages_completed": [],
        "draft_ids": [],
        "job_ids": [],
        "scheduled_posts": [],
    }

    # Step 0: Resolve unexpanded shortlink candidates cleanly (e.g., legacy link.amazon records)
    resolved_asin = (asin or product.external_sku or "").strip().upper() or None
    candidate_link = (product.affiliate_url or product.source_url or "").strip()
    if not resolved_asin and candidate_link and _is_shortlink_host(candidate_link):
        link_res = resolve_shortlink_safely(
            candidate_link,
            resolve_dns=resolve_dns,
            http_get=http_get,
        )
        if not link_res.get("ok"):
            skip_res = _auto_skip_product_v6(
                workspace,
                product,
                str(link_res.get("error") or "Shortlink could not be expanded to an authorized merchant product."),
                notify_telegram=notify_telegram,
                failure_stage="link_resolution",
                resolved_url=str(link_res.get("resolved_url") or ""),
            )
            return {
                **summary,
                **skip_res,
                "stage": "link_resolution",
                "resolution_status": link_res.get("resolution_status"),
            }
        resolved_asin = link_res.get("asin") or extract_normalized_amazon_asin(link_res.get("resolved_url", ""))
        resolved_dest = str(link_res.get("resolved_url") or "")
        upd: list[str] = []
        if resolved_asin and not product.external_sku:
            product.external_sku = resolved_asin[:120]
            upd.append("external_sku")
        if resolved_dest and (not product.source_url or _is_shortlink_host(product.source_url)):
            product.source_url = resolved_dest[:600]
            upd.append("source_url")
        if resolved_asin and (product.title or "").lower().startswith("unverified product —"):
            product.title = f"Unverified product ({resolved_asin})"[:240]
            upd.append("title")
        if upd:
            product.save(update_fields=list(dict.fromkeys(upd + ["updated_at"])))
        summary["stages_completed"].append("link_resolved")

    # Step 1: Authorized Product Info
    info_res: dict[str, Any] = {"sources_checked": [], "enriched_fields": [], "metadata": {}, "official_image_url": "", "official_image_rights_source": ""}
    if cfg.get("auto_fetch_catalog_info", True):
        info_res = acquire_authorized_product_info_v6(
            workspace,
            product,
            asin=resolved_asin,
            catalog_client=catalog_client,
            resolve_dns=resolve_dns,
            http_get=http_get,
        )
        summary["stages_completed"].append("product_info_checked")

    # Check product metadata completeness separately from media availability so Telegram & logs distinguish them
    meta_check = verify_product_completeness_v4(
        product,
        metadata=info_res.get("metadata"),
        exact_media_confirmed=False,
    )
    if not meta_check.get("metadata_verified"):
        meta_missing = [
            f for f in (meta_check.get("missing_fields") or [])
            if "photo" not in f.lower() and "media" not in f.lower() and "rights_source" not in f.lower()
        ]
        skip_res = _auto_skip_product_v6(
            workspace,
            product,
            "Product metadata unavailable from authorized sources: " + (", ".join(meta_missing) or "missing title/specs"),
            notify_telegram=notify_telegram,
            failure_stage="product_metadata",
            resolved_url=str((info_res.get("metadata") or {}).get("resolved_url") or product.source_url or ""),
            sources_checked=list(info_res.get("sources_checked") or []),
            missing_fields=meta_missing,
        )
        return {
            **summary,
            **skip_res,
            "stage": "verification_required",
            "asin": resolved_asin,
        }

    # Step 2: Authorized Product Media
    if cfg.get("auto_fetch_authorized_media", True):
        media_res = acquire_authorized_product_media_v6(
            workspace,
            product,
            official_image_url=info_res.get("official_image_url", ""),
            official_rights_source=info_res.get("official_image_rights_source", ""),
        )
        if not media_res.get("ok"):
            skip_res = _auto_skip_product_v6(
                workspace,
                product,
                f"Authorized product media unavailable: {media_res.get('reason', 'unverified media')}",
                notify_telegram=notify_telegram,
                failure_stage="authorized_media",
                resolved_url=str((info_res.get("metadata") or {}).get("resolved_url") or product.source_url or ""),
                sources_checked=list(info_res.get("sources_checked") or []),
                missing_fields=["Authorized product photograph with usage-rights evidence"],
            )
            return {
                **summary,
                **skip_res,
                "stage": "media_required",
                "asin": resolved_asin,
            }
        summary["stages_completed"].append("authorized_media_verified")

    # Step 3: Automatic Product Validation (Policy-based)
    if cfg.get("auto_validate_products", True):
        val_res = auto_validate_product_v6(workspace, product, metadata=info_res.get("metadata"))
        if not val_res.get("ok"):
            skip_res = _auto_skip_product_v6(
                workspace,
                product,
                str(val_res.get("reason") or "Product validation incomplete."),
                notify_telegram=notify_telegram,
                failure_stage="product_metadata",
                resolved_url=str((info_res.get("metadata") or {}).get("resolved_url") or product.source_url or ""),
                sources_checked=list(info_res.get("sources_checked") or []),
                missing_fields=list(val_res.get("missing_fields") or []),
            )
            return {**summary, **skip_res, "stage": "verification_required", "asin": resolved_asin}
        summary["stages_completed"].append("product_auto_validated")
    elif product.status != Product.Status.APPROVED:
        return {**summary, "skipped": True, "reason": "Product awaits manual approval."}

    if not cfg.get("auto_generate_media_and_copy", True):
        return summary

    # Step 4 & 5: Bilingual Captions (Gemini free-tier + deterministic fallback) & Renders
    quota_gate = check_free_tier_quota_for_generation(workspace, resource_scope="render", record_alert=True)
    if not quota_gate.get("allowed"):
        summary["deferred_by_free_quota"] = True
        summary["reason"] = quota_gate.get("reason", "Paused by Free Quota Guard.")
        return summary

    tracked_link = _build_tracked_storefront_link(workspace, product)
    live_permitted, _ = check_autopilot_live_publish_gate(workspace)
    is_dry_run = not live_permitted

    # Pick creative presets across the 15 Unified Graphic-to-Video templates without repeating recent ones
    recent_videos = list(
        MediaAsset.objects.filter(workspace=workspace, asset_type=MediaAsset.AssetType.VIDEO).order_by("-created_at")[:6]
    )
    recent_tpls = [
        str((v.codec_info or {}).get("graphic_template_id") or "")
        for v in recent_videos
        if (v.codec_info or {}).get("graphic_template_id")
    ]
    graphic_tpl = select_graphic_video_template_for_product(
        category=product.category,
        has_specs=len((product.description or "").strip()) >= 12,
        recent_template_ids=recent_tpls,
    )
    cinematic_tpl = resolve_cinematic_template(graphic_tpl["cinematic_template_id"])
    motion = select_motion_style(category=product.category, seed=pid)
    background = select_background_preset(category=product.category, seed=pid)

    drafts_by_lang: dict[str, ContentDraft] = {}
    for lang in ("en", "ta"):
        generated = generate_marketing_content(
            product,
            language=lang,
            allow_deterministic_fallback=True,
        )
        raw_cap = (generated.get("short_caption") or "").strip()
        sf_url = tracked_link["storefront_url"]
        if sf_url and sf_url not in raw_cap:
            lbl = "கடை இணைப்பு" if lang == "ta" else "Verified Storefront Link"
            raw_cap = f"{raw_cap}\n\n{lbl}: {sf_url}".strip()
        final_cap = append_affiliate_disclosure(raw_cap, lang, workspace)
        disclosure = (
            workspace.affiliate_disclosure_ta if lang == "ta" else workspace.affiliate_disclosure_en
        ).strip()
        adv = generated.get("advantages_limitations") if isinstance(generated.get("advantages_limitations"), dict) else {}
        adv = dict(adv)
        adv.update(
            {
                "autopilot_v6": True,
                "approval_basis": "autopilot_v6_policy",
                "automated_quality_gate_passed": False,
                "tracked_storefront_url": sf_url,
                "tracked_short_code": tracked_link["short_code"],
                "template_preset": graphic_tpl["id"],
                "music_only": True,
                "animation_style": motion["id"],
                "live_publish_confirmed": bool(live_permitted),
            }
        )
        draft = ContentDraft.objects.create(
            workspace=workspace,
            product=product,
            language=lang,
            recommendation=generated.get("recommendation", ""),
            short_caption=final_cap,
            features_summary=generated.get("features_summary", []),
            comparison_notes=generated.get("comparison_notes", ""),
            advantages_limitations=adv,
            call_to_action=generated.get("call_to_action", ""),
            hashtags=generated.get("hashtags", []),
            reel_narration="",
            story_content=generated.get("story_content", ""),
            affiliate_disclosure=disclosure or generated.get("affiliate_disclosure", ""),
            script_validation_passed=bool(generated.get("script_validation_passed", True)),
            script_validation_errors=generated.get("script_validation_errors", []),
            model_used=generated.get("model_used", ""),
            approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
            approved_by=None,
        )
        drafts_by_lang[lang] = draft
        summary["draft_ids"].append(str(draft.id))

    summary["stages_completed"].append("captions_generated")

    summary["reused_media_ids"] = []
    # Schedule incrementally into open Image / Reel slots (respecting 6/2 daily caps)
    now_utc = timezone.now()
    for content_kind in ("image", "reel"):
        slot_choice = (
            _find_open_future_slot_for_product(workspace, product, content_kind, max_days_ahead=7)
            if cfg.get("auto_schedule_incremental", True)
            else None
        )
        target_date, slot = slot_choice if slot_choice else (None, None)
        lang = (slot.language if slot and slot.language in ("en", "ta") else ("ta" if content_kind == "reel" else "en"))
        draft = drafts_by_lang[lang]
        reusable_asset = find_reusable_completed_media_v6(workspace, product, content_kind)

        post = None
        if target_date and slot:
            date_str = target_date.isoformat()
            slot_dt_ist = datetime.combine(target_date, slot.time_ist, tzinfo=IST)
            prep_lead = max(10, int(slot.prep_lead_minutes or workspace.prep_lead_minutes or 35))
            prepare_after = slot_dt_ist - timedelta(minutes=prep_lead)
            idem = _build_unique_campaign_idempotency_key(workspace, target_date, slot)

            with transaction.atomic():
                post, created = ScheduledPost.objects.get_or_create(
                    idempotency_key=idem,
                    defaults={
                        "workspace": workspace,
                        "product": product,
                        "draft": draft,
                        "media_asset": reusable_asset,
                        "slot": slot,
                        "channel": "instagram",
                        "content_kind": content_kind,
                        "scheduled_for": slot_dt_ist,
                        "prepare_after": prepare_after,
                        "status": ScheduledPost.Status.PLANNED,
                        "is_dry_run": is_dry_run,
                    },
                )
                if created:
                    dmeta = dict(draft.advantages_limitations or {})
                    dmeta["scheduled_post_id"] = str(post.id)
                    dmeta["campaign_date_ist"] = date_str
                    dmeta["campaign_time_ist"] = slot.time_ist.strftime("%H:%M")
                    if reusable_asset:
                        dmeta["media_asset_id"] = str(reusable_asset.id)
                    draft.advantages_limitations = dmeta
                    draft.save(update_fields=["advantages_limitations", "updated_at"])

                    product.last_promoted_at = now_utc
                    product.save(update_fields=["last_promoted_at", "updated_at"])

                    enqueue_job(
                        workspace,
                        AutomationJob.JobType.PREPARE_PUBLISHING,
                        idempotency_key=f"prepare_publishing:{post.id}",
                        scheduled_for=prepare_after,
                        payload={
                            "daily_campaign": True,
                            "autopilot_v6": True,
                            "campaign_date_ist": date_str,
                            "scheduled_post_id": str(post.id),
                            "product_id": pid,
                            "product_title": product.title[:120],
                            "draft_id": str(draft.id),
                            "channel": "instagram",
                            "content_kind": content_kind,
                            "is_dry_run": post.is_dry_run,
                            "scheduled_for_ist": slot_dt_ist.isoformat(),
                            "stage": "queued",
                            "progress_pct": 0,
                        },
                    )
                    summary["scheduled_posts"].append(
                        {
                            "scheduled_post_id": str(post.id),
                            "content_kind": content_kind,
                            "time_ist": slot.time_ist.strftime("%H:%M"),
                            "date_ist": date_str,
                            "is_dry_run": post.is_dry_run,
                        }
                    )
                    AuditLog.objects.create(
                        workspace=workspace,
                        actor=None,
                        action=ACTION_V6_AUTO_SCHEDULED,
                        resource_type="ScheduledPost",
                        resource_id=str(post.id),
                        summary=f"Autopilot V6 scheduled {content_kind} for {date_str} {slot.time_ist.strftime('%H:%M')} IST (dry_run={post.is_dry_run}).",
                        metadata={"automated_decision": True, "product_id": pid, "is_dry_run": post.is_dry_run},
                    )

        # Reuse existing valid completed creative instead of queuing a duplicate render job
        if reusable_asset:
            summary["reused_media_ids"].append(str(reusable_asset.id))
            evaluate_creative_quality_gate_v6(
                workspace=workspace,
                product=product,
                draft=draft,
                asset=reusable_asset,
                content_kind=content_kind,
                post=post,
            )
            continue

        # Queue Image or Video render job atomically
        if content_kind == "image":
            dedupe = f"autopilot_v6_img:{workspace.id}:{pid}"
            if not find_duplicate_active_render_job(workspace, AutomationJob.JobType.RENDER_IMAGE, dedupe):
                rjob, _ = enqueue_job(
                    workspace,
                    AutomationJob.JobType.RENDER_IMAGE,
                    idempotency_key=build_bounded_idempotency_key(
                        "autopilot_v6_img",
                        dedupe,
                        nonce=uuid.uuid4().hex[:12],
                    ),
                    scheduled_for=now_utc,
                    payload={
                        "dedupe_key": dedupe,
                        "autopilot_v6": True,
                        "scheduled_post_id": str(post.id) if post else None,
                        "product_id": pid,
                        "product_title": product.title[:120],
                        "draft_id": str(draft.id),
                        "format_type": "1080x1080",
                        "preset_key": graphic_tpl["id"],
                        "language": lang,
                        "background_config": {"mode": "auto", "preset_id": background["id"]},
                        "has_authorized_media": True,
                        "stage": "queued",
                        "progress_pct": 0,
                    },
                )
                summary["job_ids"].append(str(rjob.id))
        else:
            dedupe = f"autopilot_v6_reel:{workspace.id}:{pid}"
            if not find_duplicate_active_render_job(workspace, AutomationJob.JobType.RENDER_VIDEO, dedupe):
                with transaction.atomic():
                    vp = VideoProject.objects.create(
                        workspace=workspace,
                        product=product,
                        draft=draft,
                        language=lang,
                        voice_name=VideoProject.Voice.TA_VALLUVAR if lang == "ta" else VideoProject.Voice.EN_NEERJA,
                        narration_script="",
                        normalized_script="",
                        duration_target_seconds=20,
                        render_status=VideoProject.RenderStatus.PENDING,
                    )
                    vjob, _ = enqueue_job(
                        workspace,
                        AutomationJob.JobType.RENDER_VIDEO,
                        idempotency_key=build_bounded_idempotency_key(
                            "autopilot_v6_reel",
                            dedupe,
                            nonce=vp.id.hex[:12],
                        ),
                        scheduled_for=now_utc,
                        payload={
                            "dedupe_key": dedupe,
                            "autopilot_v6": True,
                            "scheduled_post_id": str(post.id) if post else None,
                            "product_id": pid,
                            "product_title": product.title[:120],
                            "project_id": str(vp.id),
                            "draft_id": str(draft.id),
                            "language": lang,
                            "music_only": True,
                            "tts_skipped": True,
                            "animation_style": motion["id"],
                            "motion_config": {"mode": "auto", "style": motion["id"], "speed": 1.0, "intensity": 0.78},
                            "music_style": "upbeat_tech",
                            "duration_target_seconds": 20,
                            "preset_key": graphic_tpl["id"],
                            "graphic_template_id": graphic_tpl["id"],
                            "template_id": cinematic_tpl["id"],
                            "background_config": {"mode": "auto", "preset_id": background["id"]},
                            "layered_composition": True,
                            "renderer_version": CINEMATIC_RENDERER_VERSION,
                            "has_authorized_media": True,
                            "stage": "queued",
                            "progress_pct": 0,
                        },
                    )
                summary["job_ids"].append(str(vjob.id))

    summary["ok"] = True
    summary["skipped"] = False
    summary["stages_completed"].append("renders_queued")
    if notify_telegram:
        slot_txt = (
            ", ".join(f"{s['content_kind'].upper()}@{s['time_ist']} IST ({'DRY_RUN' if s['is_dry_run'] else 'LIVE'})" for s in summary["scheduled_posts"])
            or "Renders queued (awaiting next open IST slot)"
        )
        msg = (
            f"Autopilot V6 Pipeline Started\n"
            f"Product: {product.title[:80]} ({pid[:8]})\n"
            f"Mode: {cfg['execution_mode']}\n"
            f"Schedule: {slot_txt}\n"
            f"Storefront Link: {tracked_link['storefront_url']}"
        )
        try:
            send_workspace_telegram_message(workspace, msg)
        except Exception:
            pass
    return summary


# ---------------------------------------------------------------------------
# Control Center Status Telemetry
# ---------------------------------------------------------------------------
def get_autopilot_v6_status(workspace: Workspace) -> dict[str, Any]:
    """Assemble live Automation Control Center telemetry from real DB queries."""
    from apps.commerce.discovery_v2 import get_due_research_slot_ist, get_workspace_discovery_v2_config
    from apps.commerce.intake_v4 import build_onboarding_pipeline_v4

    now_ist = _ist_now()
    today_start = datetime.combine(now_ist.date(), time(0, 0), tzinfo=IST)
    today_end = today_start + timedelta(days=1)

    cfg = get_autopilot_v6_config(workspace)
    safeguards = get_workspace_publishing_safeguards(workspace)
    live_permitted, live_blockers = check_autopilot_live_publish_gate(workspace)
    heartbeat = get_scheduler_heartbeat(workspace)
    free_tier = get_free_tier_usage_summary(workspace)
    v2_cfg = get_workspace_discovery_v2_config(workspace)
    slots_ist = sorted(str(s) for s in (v2_cfg.get("research_slots_ist") or ["06:00", "12:00", "18:00"]))

    # Compute next scheduled research IST time
    next_research_ist = None
    now_hhmm = now_ist.strftime("%H:%M")
    for s in slots_ist:
        if s > now_hhmm:
            next_research_ist = f"{now_ist.date().isoformat()} {s} IST"
            break
    if not next_research_ist and slots_ist:
        tomorrow_d = (now_ist.date() + timedelta(days=1)).isoformat()
        next_research_ist = f"{tomorrow_d} {slots_ist[0]} IST"

    # Real workspace counts
    pipeline_v4 = build_onboarding_pipeline_v4(workspace)
    aff_required_count = int((pipeline_v4.get("stage_counts") or {}).get("affiliate_link_required", 0))

    auto_validated_total = AuditLog.objects.filter(
        workspace=workspace,
        action=ACTION_V6_PRODUCT_AUTO_VALIDATED,
    ).count()
    auto_validated_today = AuditLog.objects.filter(
        workspace=workspace,
        action=ACTION_V6_PRODUCT_AUTO_VALIDATED,
        created_at__gte=today_start,
        created_at__lt=today_end,
    ).count()

    generating_images = AutomationJob.objects.filter(
        workspace=workspace,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        status__in=[AutomationJob.Status.QUEUED, AutomationJob.Status.RUNNING],
    ).count()
    generating_reels = AutomationJob.objects.filter(
        workspace=workspace,
        job_type=AutomationJob.JobType.RENDER_VIDEO,
        status__in=[AutomationJob.Status.QUEUED, AutomationJob.Status.RUNNING],
    ).count()

    scheduled_today_posts = ScheduledPost.objects.filter(
        workspace=workspace,
        scheduled_for__gte=today_start,
        scheduled_for__lt=today_end,
    ).exclude(status__in=[ScheduledPost.Status.SKIPPED, ScheduledPost.Status.PUBLISHED]).count()

    published_today_live = PublishedPost.objects.filter(
        workspace=workspace,
        is_dry_run=False,
        published_at__gte=today_start,
        published_at__lt=today_end,
    ).count()
    dry_run_today = AutomationJob.objects.filter(
        workspace=workspace,
        job_type=AutomationJob.JobType.PUBLISH_POST,
        status=AutomationJob.Status.COMPLETED,
        payload__simulated=True,
        updated_at__gte=today_start,
        updated_at__lt=today_end,
    ).count()

    skipped_logs = list(
        AuditLog.objects.filter(
            workspace=workspace,
            action=ACTION_V6_PRODUCT_AUTO_SKIPPED,
        ).order_by("-created_at")[:15]
    )
    skipped_products = [
        {
            "product_id": log.resource_id,
            "product_title": (log.metadata or {}).get("product_title") or log.summary,
            "reason": (log.metadata or {}).get("reason") or log.summary,
            "skipped_at": log.created_at.astimezone(IST).isoformat(),
        }
        for log in skipped_logs
    ]

    recent_failed_jobs = list(
        AutomationJob.objects.filter(
            workspace=workspace,
            status__in=[AutomationJob.Status.FAILED, AutomationJob.Status.AWAITING_REVIEW],
        ).order_by("-updated_at")[:10]
    )
    errors = [
        {
            "job_id": str(j.id),
            "job_type": j.job_type,
            "error_class": j.error_class,
            "reason": j.failure_reason,
            "updated_at": j.updated_at.astimezone(IST).isoformat(),
        }
        for j in recent_failed_jobs
    ]

    # Calculate remaining free-tier allowances cleanly
    quotas = free_tier.get("quotas") or {}
    gh = quotas.get("github_actions") or {}
    cld = quotas.get("cloudinary") or {}
    gem = quotas.get("gemini_free_tier") or {}

    live_diag = diagnose_unscheduled_completed_creatives_v6(workspace)
    latest_recovery_log = (
        AuditLog.objects.filter(workspace=workspace, action=ACTION_V6_RECOVERY_EXECUTED)
        .order_by("-created_at")
        .first()
    )
    last_recovery_meta = (
        latest_recovery_log.metadata if latest_recovery_log and isinstance(latest_recovery_log.metadata, dict) else {}
    )
    last_recovery = (
        {
            "ran_at": latest_recovery_log.created_at.astimezone(IST).isoformat(),
            "worker_id": last_recovery_meta.get("worker_id") or "scheduler",
            "summary": latest_recovery_log.summary,
            "evaluated_count": int(last_recovery_meta.get("evaluated_count") or 0),
            "attached_posts": int(last_recovery_meta.get("attached_posts") or 0),
            "validated_count": int(last_recovery_meta.get("validated_count") or 0),
            "scheduled_count": int(last_recovery_meta.get("scheduled_count") or 0),
            "deferred_count": int(last_recovery_meta.get("deferred_count") or 0),
            "blocked_count": int(last_recovery_meta.get("blocked_count") or 0),
            "failed_count": int(last_recovery_meta.get("failed_count") or 0),
            "reason_counts": {
                **_empty_reason_counts(),
                **(
                    last_recovery_meta.get("reason_counts")
                    if isinstance(last_recovery_meta.get("reason_counts"), dict)
                    else {}
                ),
            },
            "creatives": last_recovery_meta.get("creatives") if isinstance(last_recovery_meta.get("creatives"), list) else [],
        }
        if latest_recovery_log
        else None
    )

    return {
        "workspace_id": str(workspace.id),
        "version": "autopilot_v6",
        "now_ist": now_ist.isoformat(),
        "config": cfg,
        "execution_mode": cfg["execution_mode"],
        "live_publishing_permitted": live_permitted,
        "live_blockers": live_blockers,
        "safeguards": safeguards,
        "scheduler": {
            "research_slots_ist": slots_ist,
            "next_research_ist": next_research_ist,
            "due_slot_now_ist": get_due_research_slot_ist(slots_ist, now=now_ist),
            "heartbeat": heartbeat,
        },
        "metrics": {
            "affiliate_links_required": aff_required_count,
            "products_auto_validated_total": auto_validated_total,
            "products_auto_validated_today": auto_validated_today,
            "images_generating": generating_images,
            "reels_generating": generating_reels,
            "scheduled_posts_pending": scheduled_today_posts,
            "published_posts_today_live": published_today_live,
            "dry_run_simulations_today": dry_run_today,
            "auto_skipped_count": len(skipped_products),
            "active_errors_count": len(errors),
            "unscheduled_creatives_count": live_diag["unscheduled_creatives_count"],
        },
        "scheduling_diagnostics": {
            "search_window_days_ist": 7,
            "unscheduled_creatives_count": live_diag["unscheduled_creatives_count"],
            "unscheduled_creatives": live_diag["unscheduled_creatives"],
            "reason_counts": live_diag["reason_counts"],
            "outcome_labels": SCHEDULING_OUTCOME_LABELS,
            "last_recovery": last_recovery,
        },
        "auto_skipped_products": skipped_products,
        "recent_errors": errors,
        "free_tier_quotas_remaining": {
            "github_actions_minutes_remaining": max(0, round(float(gh.get("limit", 0)) - float(gh.get("used", 0)), 1)),
            "cloudinary_uploads_remaining": max(0, int(cld.get("monthly_uploads_limit", 0)) - int(cld.get("monthly_uploads", 0))),
            "gemini_requests_remaining_today": max(0, int(gem.get("limit", 0)) - int(gem.get("used", 0))),
            "generation_paused": bool(free_tier.get("generation_paused")),
            "pause_reasons": free_tier.get("pause_reasons", []),
        },
    }


def get_autopilot_v6_daily_report_metrics(workspace: Workspace, report_date_ist: date) -> dict[str, Any]:
    """Return real Autopilot V6 counts & free-tier summary for the 22:00 IST Telegram report."""
    day_start = datetime.combine(report_date_ist, time(0, 0), tzinfo=IST)
    day_end = day_start + timedelta(days=1)

    research_sent = AuditLog.objects.filter(
        workspace=workspace,
        action__in=[
            "product.research_v3.telegram_recommendation",
            "product.research_v3.telegram_sent",
            "product.discovery_v2.trend_telegram_sent",
            "product.discovery_v2.telegram_recommendations",
        ],
        created_at__gte=day_start,
        created_at__lt=day_end,
    ).count()
    links_received = AuditLog.objects.filter(
        workspace=workspace,
        action__in=[
            "product.affiliate_link_submitted",
            "product.intake_v4.link_processed",
        ],
        created_at__gte=day_start,
        created_at__lt=day_end,
    ).count()
    skipped_logs = list(
        AuditLog.objects.filter(
            workspace=workspace,
            action=ACTION_V6_PRODUCT_AUTO_SKIPPED,
            created_at__gte=day_start,
            created_at__lt=day_end,
        ).order_by("-created_at")[:10]
    )
    free_tier = get_free_tier_usage_summary(workspace)
    quotas = free_tier.get("quotas") or {}

    return {
        "research_recommendations_batches_today": research_sent,
        "affiliate_links_received_today": links_received,
        "auto_skipped_products_today": [
            {
                "title": (l.metadata or {}).get("product_title") or l.summary,
                "reason": (l.metadata or {}).get("reason") or l.summary,
            }
            for l in skipped_logs
        ],
        "free_tier_usage": {
            "github_actions_pct": (quotas.get("github_actions") or {}).get("usage_pct", 0),
            "cloudinary_pct": (quotas.get("cloudinary") or {}).get("usage_pct", 0),
            "gemini_pct": (quotas.get("gemini_free_tier") or {}).get("usage_pct", 0),
        },
    }
