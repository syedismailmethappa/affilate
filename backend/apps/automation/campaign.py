"""Daily Campaign Automation planner, advance preparation, approval reminders, and 22:00 IST reports.

Safeguards:
- Strictly workspace-isolated and idempotent per (workspace, date_ist, slot).
- Never fabricates prices, discounts, ratings, or specifications (uses verified DB fields only).
- Supports manual Amazon affiliate links without PA-API access ("Check price on Amazon").
- Never auto-approves generated drafts (always created as AWAITING_REVIEW).
- Never converts existing DRY_RUN ScheduledPosts to live posts.
- Skips unapproved campaign posts cleanly instead of publishing them.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
import random
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.accounts.models import AuditLog, Workspace
from apps.analytics.models import (
    AnalyticsSnapshot,
    ClickEvent,
    CommissionRecord,
    Notification,
    NotificationChannel,
    ReportRun,
)
from apps.analytics.services import get_telegram_workspace_status, send_workspace_telegram_message
from apps.commerce.discovery import (
    ensure_trackable_affiliate_link,
    exclude_expired_and_unavailable,
    get_workspace_scoring_config,
    score_product_eligibility,
)
from apps.commerce.models import Product
from apps.content.models import ContentDraft, MediaAsset, VideoProject
from apps.content.services.gemini_service import append_affiliate_disclosure, generate_marketing_content
from apps.media_pipeline.background_engine import select_background_preset
from apps.media_pipeline.cinematic_storyboard import RENDERER_VERSION as CINEMATIC_RENDERER_VERSION
from apps.media_pipeline.motion_engine import select_motion_style
from apps.media_pipeline.image_renderer import PRESET_PALETTES
from apps.media_pipeline.media_acquisition import mark_product_media_required
from apps.media_pipeline.music_library import BUILTIN_TRACKS, MUSIC_STYLES
from apps.media_pipeline.templates_library import (
    select_cinematic_template_for_product,
    select_graphic_video_template_for_product,
)
from apps.media_pipeline.video_renderer import ANIMATION_STYLES
from .free_tier import check_free_tier_quota_for_generation, get_free_tier_usage_summary
from .models import AutomationJob, PublishedPost, PublishingSlot, ScheduledPost
from .queue import (
    build_bounded_idempotency_key,
    count_active_scheduled_posts,
    enqueue_job,
    find_duplicate_active_render_job,
    get_cancelled_post_ids_for_workspace,
    get_workspace_publishing_safeguards,
    seed_default_schedule,
)

IST = ZoneInfo("Asia/Kolkata")

CAMPAIGN_IMAGE_TEMPLATES = [
    k
    for k in PRESET_PALETTES.keys()
    if k
    not in (
        "featured_product",
        "electronics_spotlight",
        "budget_pick",
        "fashion_promotion",
        "new_arrival",
        "product_comparison",
        "deal_of_the_day",
    )
] or list(PRESET_PALETTES.keys())

CAMPAIGN_ANIMATION_STYLES = list(ANIMATION_STYLES.keys())


def get_ist_now() -> datetime:
    return timezone.now().astimezone(IST)


def resolve_target_date_ist(target: str | date | None = None) -> date:
    """Resolve 'today', 'tomorrow', or YYYY-MM-DD in Asia/Kolkata (defaults to tomorrow)."""
    now_ist = get_ist_now()
    if isinstance(target, date) and not isinstance(target, datetime):
        return target
    cleaned = str(target or "tomorrow").strip().lower()
    if cleaned == "today":
        return now_ist.date()
    if cleaned == "tomorrow" or not cleaned:
        return now_ist.date() + timedelta(days=1)
    return date.fromisoformat(cleaned)


def _build_tracked_storefront_link(workspace: Workspace, product: Product) -> dict[str, str]:
    """Maintain trackable AffiliateLink and return tracked URLs without altering merchant restrictions."""
    frontend_base = (getattr(settings, "FRONTEND_URL", "") or "http://localhost:3000").rstrip("/")
    short_code = ""
    tracked_affiliate_url = ""
    try:
        link, _ = ensure_trackable_affiliate_link(workspace, product)
        short_code = link.short_code
        tracked_affiliate_url = f"/api/v1/commerce/r/{link.short_code}/"
    except Exception:
        short_code = ""
        tracked_affiliate_url = ""

    storefront_url = f"{frontend_base}/?storefront={quote(workspace.slug)}&product={product.id}"
    if short_code:
        storefront_url += f"&ref={quote(short_code)}"
    return {
        "short_code": short_code,
        "storefront_url": storefront_url,
        "trackable_path": tracked_affiliate_url,
    }


def _choose_varied_image_preset(workspace: Workspace, used_today: list[str]) -> str:
    """Select a premium template preset without immediately repeating recent image templates."""
    recent_assets = list(
        MediaAsset.objects.filter(workspace=workspace, asset_type=MediaAsset.AssetType.IMAGE)
        .order_by("-created_at")[:6]
    )
    recent_presets = [
        str((a.codec_info or {}).get("preset_key") or "").strip()
        for a in recent_assets
        if (a.codec_info or {}).get("preset_key")
    ]
    avoid = set(used_today[-6:] + recent_presets[:4])
    pool = [p for p in CAMPAIGN_IMAGE_TEMPLATES if p not in avoid]
    if not pool:
        pool = [p for p in CAMPAIGN_IMAGE_TEMPLATES if p not in set(used_today[-2:])] or CAMPAIGN_IMAGE_TEMPLATES
    return pool[len(used_today) % len(pool)]


def _choose_music_and_animation(
    workspace: Workspace,
    category: str,
    used_track_ids: list[str],
    used_animations: list[str],
    rng: random.Random | None = None,
    used_backgrounds: list[str] | None = None,
) -> dict[str, Any]:
    """Randomize commercial/original music track and animation style for music-only Reels."""
    rand = rng or random.SystemRandom()

    uploaded_assets = list(
        MediaAsset.objects.filter(workspace=workspace, asset_type=MediaAsset.AssetType.AUDIO).order_by("-created_at")[:30]
    )
    track_pool: list[dict[str, Any]] = []
    for asset in uploaded_assets:
        ci = asset.codec_info or {}
        if ci.get("kind") != "music_track" or not ci.get("commercial_use_allowed"):
            continue
        track_pool.append(
            {
                "id": str(asset.id),
                "title": str(ci.get("title") or "Workspace Track"),
                "style": str(ci.get("style") or "upbeat_tech"),
            }
        )

    for raw_track in BUILTIN_TRACKS:
        track = raw_track.to_dict() if hasattr(raw_track, "to_dict") else dict(raw_track)
        track_pool.append(
            {
                "id": track["id"],
                "title": track["title"],
                "style": track["style"],
                "recommended_categories": track.get("recommended_categories", []),
            }
        )

    recent_videos = list(
        MediaAsset.objects.filter(workspace=workspace, asset_type=MediaAsset.AssetType.VIDEO)
        .order_by("-created_at")[:5]
    )
    recent_tracks = [
        str((v.codec_info or {}).get("music_track_id") or "")
        for v in recent_videos
        if (v.codec_info or {}).get("music_track_id")
    ]
    recent_anims = [
        str((v.codec_info or {}).get("motion_style") or (v.codec_info or {}).get("animation_style") or "")
        for v in recent_videos
        if (v.codec_info or {}).get("motion_style") or (v.codec_info or {}).get("animation_style")
    ]

    avoid_tracks = set(used_track_ids + recent_tracks[:3])
    fresh_tracks = [t for t in track_pool if t["id"] not in avoid_tracks]
    category_matched = [
        t for t in (fresh_tracks or track_pool)
        if category in (t.get("recommended_categories") or [])
    ]
    chosen_track = rand.choice(category_matched or fresh_tracks or track_pool)

    avoid_anims = list(used_animations[-8:]) + recent_anims[:6]
    chosen_motion = select_motion_style(
        category=category,
        recent_styles=avoid_anims,
        randomize=True,
    )
    chosen_anim = str(chosen_motion["id"])

    music_style = str(chosen_track.get("style") or "upbeat_tech")
    if music_style not in MUSIC_STYLES:
        music_style = "upbeat_tech"

    recent_templates = [
        str((v.codec_info or {}).get("graphic_template_id") or (v.codec_info or {}).get("template_id") or "")
        for v in recent_videos
        if (v.codec_info or {}).get("graphic_template_id") or (v.codec_info or {}).get("template_id")
    ]
    chosen_graphic = select_graphic_video_template_for_product(
        category=category,
        recent_template_ids=recent_templates[:5],
    )
    recent_bgs = list(used_backgrounds or []) + [
        str((v.codec_info or {}).get("background_preset_id") or "")
        for v in recent_videos
        if (v.codec_info or {}).get("background_preset_id")
    ]
    chosen_bg = select_background_preset(
        category=category,
        recent_background_ids=recent_bgs[:8],
        randomize=True,
    )
    bg_preset_id = str(
        chosen_graphic.get("default_background_preset_id")
        if chosen_graphic.get("default_background_preset_id") not in set(recent_bgs[:8])
        else chosen_bg["id"]
    )
    default_anim = str(chosen_graphic.get("default_animation") or chosen_anim)
    if default_anim not in avoid_anims:
        chosen_anim = default_anim

    return {
        "music_only": True,
        "music_track_id": chosen_track["id"],
        "music_track_title": chosen_track["title"],
        "music_style": music_style,
        "animation_style": chosen_anim,
        "motion_style": chosen_anim,
        "motion_config": {
            "mode": "auto",
            "style": chosen_anim,
            "speed": 1.0,
            "intensity": 0.78,
        },
        "preset_key": chosen_graphic["id"],
        "graphic_template_id": chosen_graphic["id"],
        "template_id": chosen_graphic["cinematic_template_id"],
        "background_preset_id": bg_preset_id,
        "background_config": {
            "mode": "auto",
            "preset_id": bg_preset_id,
            "gradient_intensity": 0.78,
            "spotlight_position": chosen_bg["spotlight_default"],
            "bg_blur": chosen_bg["blur_default"],
        },
        "layered_composition": True,
        "renderer_version": CINEMATIC_RENDERER_VERSION,
    }


def _select_campaign_products(
    workspace: Workspace,
    target_date_ist: date,
    image_slots_needed: int,
    reel_slots_needed: int,
) -> dict[str, Any]:
    """Select eligible products with fair rotation, verified facts/media priority, and zero repetition."""
    exclusions = exclude_expired_and_unavailable(workspace, dry_run=False)
    scoring_config = get_workspace_scoring_config(workspace)
    now = timezone.now()

    day_start = datetime.combine(target_date_ist, time(0, 0), tzinfo=IST)
    day_end = day_start + timedelta(days=1)

    already_day_product_ids = set(
        str(pid)
        for pid in ScheduledPost.objects.filter(
            workspace=workspace,
            scheduled_for__gte=day_start,
            scheduled_for__lt=day_end,
        )
        .exclude(status=ScheduledPost.Status.SKIPPED)
        .values_list("product_id", flat=True)
    )

    recent_cutoff = now - timedelta(days=3)
    recently_scheduled_ids = set(
        str(pid)
        for pid in ScheduledPost.objects.filter(
            workspace=workspace,
            scheduled_for__gte=recent_cutoff,
        )
        .exclude(status=ScheduledPost.Status.SKIPPED)
        .values_list("product_id", flat=True)
    )

    products = list(
        Product.objects.filter(
            workspace=workspace,
            status=Product.Status.APPROVED,
            merchant_restricted=False,
        )
        .exclude(availability=Product.Availability.OUT_OF_STOCK)
        .select_related("network", "account", "workspace")
        .prefetch_related("media_items", "price_history")
        .order_by("last_promoted_at", "-verified_at", "-created_at")
    )

    preferred_cats = set(workspace.preferred_categories or [])
    candidates: list[dict[str, Any]] = []
    skipped_reasons: list[dict[str, Any]] = []

    for p in products:
        pid = str(p.id)
        if pid in already_day_product_ids:
            skipped_reasons.append({"product_id": pid, "title": p.title, "reason": "Already scheduled for this IST date."})
            continue
        if p.offer_expires_at and p.offer_expires_at <= now:
            skipped_reasons.append({"product_id": pid, "title": p.title, "reason": "Offer expired."})
            continue

        eval_res = score_product_eligibility(
            p,
            scoring_config,
            has_recent_content=False,
            has_active_link=bool(p.affiliate_url),
        )
        # Keep manual Amazon products eligible without API access; block restricted/unapproved/invalid URL.
        hard_blockers = [
            b
            for b in eval_res["blockers"]
            if "approval required" in b.lower()
            or "merchant restriction" in b.lower()
            or "expired" in b.lower()
            or "availability" in b.lower()
            or "affiliate url" in b.lower()
            or "restricted media" in b.lower()
            or "media is required" in b.lower()
        ]
        if p.current_price <= 0 and not (p.is_amazon_product and not p.is_price_authorized):
            hard_blockers.append("Verified price must be greater than zero.")

        if hard_blockers:
            skipped_reasons.append({"product_id": pid, "title": p.title, "reason": hard_blockers[0]})
            continue

        has_auth_media = bool(eval_res["has_authorized_media"])
        has_verified_price = bool(p.verified_at) and (not p.is_amazon_product or p.is_price_authorized)
        was_promoted_recently = pid in recently_scheduled_ids
        promo_epoch = p.last_promoted_at.timestamp() if p.last_promoted_at else 0.0

        candidates.append(
            {
                "product": p,
                "pid": pid,
                "category": p.category,
                "has_auth_media": has_auth_media,
                "has_verified_info": bool(p.verified_at) and bool(eval_res["specs_complete"]),
                "has_verified_price": has_verified_price,
                "preferred_category": p.category in preferred_cats,
                "was_promoted_recently": was_promoted_recently,
                "promo_epoch": promo_epoch,
                "score": eval_res["score"],
            }
        )

    # Sort primarily by NOT recently scheduled -> oldest last_promoted_at -> verified specs -> authorized media -> score
    candidates.sort(
        key=lambda c: (
            1 if c["was_promoted_recently"] else 0,
            c["promo_epoch"],
            0 if c["has_auth_media"] else 1,
            0 if c["has_verified_info"] else 1,
            0 if c["preferred_category"] else 1,
            -c["score"],
        )
    )

    used_pids: set[str] = set()

    def _pick_rotating(needed: int, *, prefer_media: bool = False) -> list[Product]:
        picked: list[Product] = []
        last_cat: str | None = None
        pool = [c for c in candidates if c["pid"] not in used_pids]
        if prefer_media:
            pool.sort(
                key=lambda c: (
                    1 if c["was_promoted_recently"] else 0,
                    0 if c["has_auth_media"] else 1,
                    c["promo_epoch"],
                    0 if c["has_verified_info"] else 1,
                    -c["score"],
                )
            )
        while len(picked) < needed and pool:
            idx = next(
                (i for i, row in enumerate(pool) if row["category"] != last_cat),
                0,
            )
            chosen = pool.pop(idx)
            if prefer_media and not chosen["has_auth_media"]:
                mark_product_media_required(
                    workspace,
                    chosen["product"],
                    reason="Product lacks authorized media required for automated Reel generation.",
                    source="campaign",
                )
                skipped_reasons.append({
                    "product_id": chosen["pid"],
                    "title": chosen["product"].title,
                    "reason": "Media Required: Excluded from automated Reel generation due to missing authorized media.",
                })
                continue
            used_pids.add(chosen["pid"])
            last_cat = chosen["category"]
            picked.append(chosen["product"])
        return picked

    # Reserve Reels first (best with authorized visual media), then fill Images without repeating products.
    reel_products = _pick_rotating(reel_slots_needed, prefer_media=True)
    image_products = _pick_rotating(image_slots_needed, prefer_media=False)

    return {
        "exclusions": exclusions,
        "image_products": image_products,
        "reel_products": reel_products,
        "skipped_products": skipped_reasons,
        "eligible_pool_size": len(candidates),
    }


def _generate_campaign_draft(
    workspace: Workspace,
    product: Product,
    *,
    language: str,
    content_kind: str,
    target_date_ist: date,
    slot: PublishingSlot,
    tracked_link: dict[str, str],
    template_preset: str,
    reel_meta: dict[str, Any] | None = None,
) -> ContentDraft:
    """Generate Gemini EN/TA copy (with deterministic V6 fallback when Autopilot V6 is active)."""
    try:
        generated = generate_marketing_content(product, language=language)
    except RuntimeError:
        from .autopilot_v6 import is_autopilot_v6_enabled

        if not is_autopilot_v6_enabled(workspace):
            raise
        from apps.content.services.gemini_service import generate_deterministic_marketing_content

        generated = generate_deterministic_marketing_content(product, language=language)

    raw_caption = (generated.get("short_caption") or "").strip()
    storefront_url = tracked_link["storefront_url"]
    if storefront_url and storefront_url not in raw_caption:
        link_label = "கடை இணைப்பு" if language == "ta" else "Verified Storefront Link"
        raw_caption = f"{raw_caption}\n\n{link_label}: {storefront_url}".strip()

    final_caption = append_affiliate_disclosure(raw_caption, language, workspace)
    disclosure = (
        workspace.affiliate_disclosure_ta if language == "ta" else workspace.affiliate_disclosure_en
    ).strip()

    adv_lim = generated.get("advantages_limitations")
    meta = dict(adv_lim) if isinstance(adv_lim, dict) else {}
    meta.update(
        {
            "campaign_date_ist": target_date_ist.isoformat(),
            "campaign_slot_id": str(slot.id),
            "campaign_time_ist": slot.time_ist.strftime("%H:%M"),
            "campaign_content_kind": content_kind,
            "tracked_storefront_url": storefront_url,
            "tracked_short_code": tracked_link["short_code"],
            "template_preset": template_preset,
            "music_only": True if content_kind == "reel" else False,
            "review_state": ContentDraft.ApprovalStatus.AWAITING_REVIEW,
            "submitted_for_review_at": timezone.now().isoformat(),
            "live_publish_confirmed": False,
        }
    )
    if reel_meta:
        meta.update(
            {
                "animation_style": reel_meta["animation_style"],
                "music_style": reel_meta["music_style"],
                "music_track_id": reel_meta["music_track_id"],
                "music_track_title": reel_meta["music_track_title"],
            }
        )

    # Reels default to music-only showcase without TTS/narration.
    reel_narration = "" if content_kind == "reel" else (generated.get("reel_narration") or "")

    return ContentDraft.objects.create(
        workspace=workspace,
        product=product,
        language=language,
        recommendation=generated.get("recommendation", ""),
        short_caption=final_caption,
        features_summary=generated.get("features_summary", []),
        comparison_notes=generated.get("comparison_notes", ""),
        advantages_limitations=meta,
        call_to_action=generated.get("call_to_action", ""),
        hashtags=generated.get("hashtags", []),
        reel_narration=reel_narration,
        story_content=generated.get("story_content", ""),
        affiliate_disclosure=disclosure or generated.get("affiliate_disclosure", ""),
        script_validation_passed=bool(generated.get("script_validation_passed", True)),
        script_validation_errors=generated.get("script_validation_errors", []),
        model_used=generated.get("model_used", ""),
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        approved_by=None,
    )


def prepare_daily_campaign(
    workspace: Workspace,
    *,
    target_date_ist: str | date | None = None,
    actor=None,
    source: str = "scheduler",
    allow_while_paused: bool = False,
) -> dict[str, Any]:
    """Idempotently plan slots, generate Gemini EN/TA drafts, and queue image & music-only Reel renders.

    - Never auto-approves drafts (always AWAITING_REVIEW).
    - Never creates duplicate ScheduledPosts for the same (workspace, target_date_ist, slot).
    - Generates fewer posts when insufficient eligible products exist.
    """
    target_date = resolve_target_date_ist(target_date_ist)
    date_str = target_date.isoformat()

    if not allow_while_paused and (workspace.global_pause or not workspace.automation_enabled):
        return {
            "workspace_id": str(workspace.id),
            "target_date_ist": date_str,
            "skipped": True,
            "reason": "Workspace automation is paused or disabled.",
            "planned_count": 0,
            "posts": [],
            "errors": [],
        }

    quota_gate = check_free_tier_quota_for_generation(
        workspace,
        resource_scope="campaign",
        record_alert=True,
    )
    if not quota_gate["allowed"]:
        return {
            "workspace_id": str(workspace.id),
            "target_date_ist": date_str,
            "skipped": True,
            "paused_by_free_quota": True,
            "paused_resources": quota_gate["paused_resources"],
            "reason": quota_gate["reason"] or "Generation auto-paused before exceeding free-tier quota.",
            "planned_count": 0,
            "posts": [],
            "errors": [],
        }

    if not PublishingSlot.objects.filter(workspace=workspace).exists():
        seed_default_schedule(workspace)

    active_slots = list(
        PublishingSlot.objects.filter(
            workspace=workspace,
            is_active=True,
            content_kind__in=[PublishingSlot.ContentKind.IMAGE, PublishingSlot.ContentKind.REEL],
        ).order_by("time_ist")
    )

    now_utc = timezone.now()
    day_ref_dt = datetime.combine(target_date, time(12, 0), tzinfo=IST)
    active_img_count = count_active_scheduled_posts(workspace, "image", target_dt=day_ref_dt)
    active_reel_count = count_active_scheduled_posts(workspace, "reel", target_dt=day_ref_dt)

    max_images = int(workspace.max_images_per_day if workspace.max_images_per_day is not None else 6)
    max_reels = int(workspace.max_reels_per_day if workspace.max_reels_per_day is not None else 2)
    remaining_img_quota = max(0, max_images - active_img_count)
    remaining_reel_quota = max(0, max_reels - active_reel_count)

    # Filter slots that aren't already planned for target_date and aren't in the past
    eligible_img_slots: list[PublishingSlot] = []
    eligible_reel_slots: list[PublishingSlot] = []

    for slot in active_slots:
        idem_key = f"campaign:{workspace.id}:{date_str}:{slot.id}"
        if ScheduledPost.objects.filter(workspace=workspace, idempotency_key=idem_key).exists():
            continue
        slot_dt_ist = datetime.combine(target_date, slot.time_ist, tzinfo=IST)
        if slot_dt_ist <= now_utc.astimezone(IST) + timedelta(minutes=5):
            continue
        if slot.content_kind == PublishingSlot.ContentKind.IMAGE:
            if len(eligible_img_slots) < remaining_img_quota:
                eligible_img_slots.append(slot)
        elif slot.content_kind == PublishingSlot.ContentKind.REEL:
            if len(eligible_reel_slots) < remaining_reel_quota:
                eligible_reel_slots.append(slot)

    if not eligible_img_slots and not eligible_reel_slots:
        return {
            "workspace_id": str(workspace.id),
            "target_date_ist": date_str,
            "skipped": False,
            "reason": "All enabled future IST slots are already planned or daily quota reached.",
            "planned_count": 0,
            "posts": [],
            "errors": [],
        }

    selection = _select_campaign_products(
        workspace,
        target_date,
        len(eligible_img_slots),
        len(eligible_reel_slots),
    )

    safeguards = get_workspace_publishing_safeguards(workspace)
    from .autopilot_v6 import check_autopilot_live_publish_gate, is_autopilot_v6_enabled

    if is_autopilot_v6_enabled(workspace):
        v6_live_ok, _ = check_autopilot_live_publish_gate(workspace)
        live_allowed = bool(v6_live_ok)
    else:
        live_allowed = bool(safeguards["live_publishing_allowed"])

    used_presets: list[str] = []
    used_tracks: list[str] = []
    used_anims: list[str] = []
    used_backgrounds: list[str] = []
    created_posts: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    plan_pairs: list[tuple[PublishingSlot, Product, str]] = []
    for slot, product in zip(eligible_img_slots, selection["image_products"]):
        plan_pairs.append((slot, product, "image"))
    for slot, product in zip(eligible_reel_slots, selection["reel_products"]):
        plan_pairs.append((slot, product, "reel"))

    plan_pairs.sort(key=lambda item: item[0].time_ist)

    for slot, product, kind in plan_pairs:
        idem_key = f"campaign:{workspace.id}:{date_str}:{slot.id}"
        slot_dt_ist = datetime.combine(target_date, slot.time_ist, tzinfo=IST)
        prep_lead = max(10, int(slot.prep_lead_minutes or workspace.prep_lead_minutes or 35))
        prepare_after = slot_dt_ist - timedelta(minutes=prep_lead)
        lang = "ta" if slot.language == "ta" else "en"

        tracked_link = _build_tracked_storefront_link(workspace, product)
        preset_key = _choose_varied_image_preset(workspace, used_presets)
        used_presets.append(preset_key)

        reel_meta = None
        if kind == "reel":
            reel_meta = _choose_music_and_animation(
                workspace,
                product.category,
                used_tracks,
                used_anims,
                used_backgrounds=used_backgrounds,
            )
            used_tracks.append(reel_meta["music_track_id"])
            used_anims.append(reel_meta["animation_style"])
            if reel_meta.get("background_preset_id"):
                used_backgrounds.append(str(reel_meta["background_preset_id"]))

        try:
            draft = _generate_campaign_draft(
                workspace,
                product,
                language=lang,
                content_kind=kind,
                target_date_ist=target_date,
                slot=slot,
                tracked_link=tracked_link,
                template_preset=preset_key,
                reel_meta=reel_meta,
            )
        except Exception as exc:
            errors.append(
                {
                    "slot_id": str(slot.id),
                    "time_ist": slot.time_ist.strftime("%H:%M"),
                    "product_id": str(product.id),
                    "product_title": product.title,
                    "error": str(exc)[:300],
                }
            )
            continue

        with transaction.atomic():
            post, post_created = ScheduledPost.objects.get_or_create(
                idempotency_key=idem_key,
                defaults={
                    "workspace": workspace,
                    "product": product,
                    "draft": draft,
                    "media_asset": None,
                    "slot": slot,
                    "channel": "instagram",
                    "content_kind": kind,
                    "scheduled_for": slot_dt_ist,
                    "prepare_after": prepare_after,
                    "status": ScheduledPost.Status.PLANNED,
                    # Default to safe DRY_RUN unless workspace live gates are open;
                    # even when is_dry_run=False, owner/admin explicit approval + live confirm is still enforced.
                    "is_dry_run": not live_allowed,
                },
            )
            if not post_created:
                continue

            # Persist scheduled_post_id on draft metadata for instant UI linking
            draft_meta = dict(draft.advantages_limitations or {})
            draft_meta["scheduled_post_id"] = str(post.id)
            draft.advantages_limitations = draft_meta
            draft.save(update_fields=["advantages_limitations", "updated_at"])

            # Rotate fair promotion order
            product.last_promoted_at = now_utc
            product.save(update_fields=["last_promoted_at", "updated_at"])

            has_rights = any(m.can_use_in_render for m in product.media_items.all())
            render_job = None
            reusable_asset = None
            if is_autopilot_v6_enabled(workspace):
                from .autopilot_v6 import evaluate_content_quality_gate_v6, find_reusable_completed_media_v6

                reusable_asset = find_reusable_completed_media_v6(workspace, product, kind)
                if reusable_asset:
                    post.media_asset = reusable_asset
                    post.save(update_fields=["media_asset", "updated_at"])
                    draft_meta = dict(draft.advantages_limitations or {})
                    draft_meta["media_asset_id"] = str(reusable_asset.id)
                    draft.advantages_limitations = draft_meta
                    draft.save(update_fields=["advantages_limitations", "updated_at"])
                    evaluate_content_quality_gate_v6(post)

            if reusable_asset is None and kind == "image":
                dedupe_key = f"campaign_render_image:{workspace.id}:{date_str}:{slot.id}:{product.id}"
                render_job = find_duplicate_active_render_job(
                    workspace, AutomationJob.JobType.RENDER_IMAGE, dedupe_key
                )
                if not render_job:
                    render_job, _ = enqueue_job(
                        workspace,
                        AutomationJob.JobType.RENDER_IMAGE,
                        idempotency_key=dedupe_key,
                        scheduled_for=now_utc,
                        payload={
                            "dedupe_key": dedupe_key,
                            "daily_campaign": True,
                            "campaign_date_ist": date_str,
                            "scheduled_post_id": str(post.id),
                            "product_id": str(product.id),
                            "product_title": product.title[:120],
                            "draft_id": str(draft.id),
                            "format_type": "1080x1080",
                            "preset_key": preset_key,
                            "language": lang,
                            "stage": "queued",
                            "progress_pct": 0,
                            "has_authorized_media": has_rights,
                        },
                    )
            elif reusable_asset is None:
                dedupe_key = f"campaign_render_video:{workspace.id}:{date_str}:{slot.id}:{product.id}"
                render_job = find_duplicate_active_render_job(
                    workspace, AutomationJob.JobType.RENDER_VIDEO, dedupe_key
                )
                if not render_job:
                    with transaction.atomic():
                        video_project = VideoProject.objects.create(
                            workspace=workspace,
                            product=product,
                            draft=draft,
                            language=lang,
                            voice_name=(
                                VideoProject.Voice.TA_VALLUVAR if lang == "ta" else VideoProject.Voice.EN_NEERJA
                            ),
                            narration_script="",
                            normalized_script="",
                            duration_target_seconds=20,
                            render_status=VideoProject.RenderStatus.PENDING,
                        )
                        render_job, _ = enqueue_job(
                            workspace,
                            AutomationJob.JobType.RENDER_VIDEO,
                            idempotency_key=build_bounded_idempotency_key("campaign_render_video", dedupe_key),
                            scheduled_for=now_utc,
                            payload={
                                "dedupe_key": dedupe_key,
                                "daily_campaign": True,
                                "campaign_date_ist": date_str,
                                "scheduled_post_id": str(post.id),
                                "product_id": str(product.id),
                                "product_title": product.title[:120],
                                "project_id": str(video_project.id),
                                "draft_id": str(draft.id),
                                "language": lang,
                                "music_only": True,
                                "tts_skipped": True,
                                "music_style": reel_meta["music_style"],
                                "music_track_id": reel_meta["music_track_id"],
                                "music_track_title": reel_meta["music_track_title"],
                                "animation_style": reel_meta["animation_style"],
                                "music_volume": 0.75,
                                "duration_target_seconds": 20,
                                "preset_key": reel_meta.get("preset_key") or preset_key,
                                "graphic_template_id": reel_meta.get("graphic_template_id") or reel_meta.get("preset_key") or preset_key,
                                "template_id": reel_meta["template_id"],
                                "background_config": reel_meta["background_config"],
                                "motion_config": reel_meta.get("motion_config"),
                                "layered_composition": True,
                                "renderer_version": reel_meta["renderer_version"],
                                "stage": "queued",
                                "progress_pct": 0,
                                "has_authorized_media": has_rights,
                            },
                        )

            # Enqueue preparation gate check ahead of slot time
            enqueue_job(
                workspace,
                AutomationJob.JobType.PREPARE_PUBLISHING,
                idempotency_key=f"prepare_publishing:{post.id}",
                scheduled_for=prepare_after,
                payload={
                    "daily_campaign": True,
                    "autopilot_v6": bool(is_autopilot_v6_enabled(workspace)),
                    "campaign_date_ist": date_str,
                    "scheduled_post_id": str(post.id),
                    "product_id": str(product.id),
                    "product_title": product.title[:120],
                    "draft_id": str(draft.id),
                    "media_asset_id": str(reusable_asset.id) if reusable_asset else None,
                    "channel": "instagram",
                    "content_kind": kind,
                    "is_dry_run": post.is_dry_run,
                    "scheduled_for_ist": slot_dt_ist.isoformat(),
                    "stage": "queued",
                    "progress_pct": 0,
                },
            )

            created_posts.append(
                {
                    "scheduled_post_id": str(post.id),
                    "draft_id": str(draft.id),
                    "render_job_id": str(render_job.id) if render_job else None,
                    "media_asset_id": str(reusable_asset.id) if reusable_asset else None,
                    "reused_media": bool(reusable_asset),
                    "product_id": str(product.id),
                    "product_title": product.title,
                    "content_kind": kind,
                    "language": lang,
                    "time_ist": slot.time_ist.strftime("%H:%M"),
                    "template_preset": preset_key,
                    "music_only": kind == "reel",
                    "animation_style": reel_meta["animation_style"] if reel_meta else None,
                    "music_track_title": reel_meta["music_track_title"] if reel_meta else None,
                    "approval_status": draft.approval_status,
                    "is_dry_run": post.is_dry_run,
                }
            )

    if created_posts:
        img_count = sum(1 for p in created_posts if p["content_kind"] == "image")
        reel_count = sum(1 for p in created_posts if p["content_kind"] == "reel")
        lines = [
            f"Daily Campaign Prepared for {date_str} (IST)",
            f"Posts ready for Content Review: {img_count} image(s), {reel_count} music-only Reel(s).",
            "Status: Awaiting human approval (nothing publishes unapproved).",
        ]
        for item in created_posts:
            extra = (
                f"{item['template_preset']}"
                if item["content_kind"] == "image"
                else f"music-only/{item['animation_style']}/{item['music_track_title']}"
            )
            lines.append(
                f"• {item['time_ist']} IST [{item['content_kind'].upper()}/{item['language'].upper()}] "
                f"{item['product_title'][:48]} ({extra})"
            )
        summary_msg = "\n".join(lines)
        delivered = False
        try:
            delivered = bool(send_workspace_telegram_message(workspace, summary_msg))
        except Exception:
            delivered = False

        Notification.objects.create(
            workspace=workspace,
            event_type="campaign.prepared",
            severity=Notification.Severity.INFO,
            title=f"Daily campaign prepared ({date_str} IST · {len(created_posts)} post(s))",
            message=summary_msg,
            delivered_telegram=delivered,
        )
        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action="automation.campaign.prepared",
            resource_type="Workspace",
            resource_id=str(workspace.id),
            summary=(
                f"Prepared {img_count} image + {reel_count} music-only Reel campaign posts "
                f"for {date_str} IST via {source}."
            ),
            metadata={
                "target_date_ist": date_str,
                "source": source,
                "planned_count": len(created_posts),
                "errors_count": len(errors),
                "eligible_pool_size": selection["eligible_pool_size"],
            },
        )

    return {
        "workspace_id": str(workspace.id),
        "target_date_ist": date_str,
        "skipped": False,
        "planned_count": len(created_posts),
        "posts": created_posts,
        "errors": errors,
        "exclusions": selection["exclusions"],
        "eligible_pool_size": selection["eligible_pool_size"],
        "skipped_products": selection["skipped_products"][:20],
    }


def send_campaign_approval_reminders(
    workspace: Workspace,
    *,
    now_ist: datetime | None = None,
) -> dict[str, Any]:
    """Send idempotent Telegram reminders for upcoming unapproved campaign posts."""
    ref_ist = now_ist or get_ist_now()
    window_start = ref_ist + timedelta(minutes=5)
    window_end = ref_ist + timedelta(minutes=90)

    upcoming = list(
        ScheduledPost.objects.filter(
            workspace=workspace,
            idempotency_key__startswith="campaign:",
            status__in=[ScheduledPost.Status.PLANNED, ScheduledPost.Status.PREPARING, ScheduledPost.Status.READY],
            scheduled_for__gte=window_start,
            scheduled_for__lte=window_end,
        )
        .select_related("product", "draft")
        .order_by("scheduled_for")
    )
    unapproved = [
        p
        for p in upcoming
        if p.draft and p.draft.approval_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW
    ]
    if not unapproved:
        return {"sent": False, "reminded_count": 0}

    today_ist = ref_ist.date()
    run, _ = ReportRun.objects.get_or_create(
        workspace=workspace,
        report_type="approval_reminder",
        period_start=today_ist,
        period_end=today_ist,
        defaults={"status": "active", "summary_payload": {"notified_post_ids": []}},
    )
    payload = dict(run.summary_payload or {})
    already = set(str(x) for x in payload.get("notified_post_ids", []))
    fresh = [p for p in unapproved if str(p.id) not in already]
    if not fresh:
        return {"sent": False, "reminded_count": 0}

    lines = [
        "Approval Reminder — Upcoming Campaign Posts",
        "Review and approve in Content Review before their IST slot, otherwise unapproved posts are skipped automatically:",
    ]
    for p in fresh:
        t_label = p.scheduled_for.astimezone(IST).strftime("%H:%M IST")
        lines.append(f"• {t_label} [{p.content_kind.upper()}] {p.product.title[:50]}")

    msg = "\n".join(lines)
    delivered = False
    try:
        delivered = bool(send_workspace_telegram_message(workspace, msg))
    except Exception:
        delivered = False

    if delivered:
        Notification.objects.create(
            workspace=workspace,
            event_type="campaign.approval_reminder",
            severity=Notification.Severity.WARNING,
            title=f"Approval needed for {len(fresh)} upcoming campaign post(s)",
            message=msg,
            delivered_telegram=True,
        )
        payload["notified_post_ids"] = sorted(already | {str(p.id) for p in fresh})
        run.summary_payload = payload
        run.sent_at = timezone.now()
        run.save(update_fields=["summary_payload", "sent_at", "updated_at"])

    return {"sent": delivered, "reminded_count": len(fresh) if delivered else 0}


def build_daily_report_payload(workspace: Workspace, report_date_ist: date) -> dict[str, Any]:
    """Compile verified daily IST metrics without fabricating clicks or commissions."""
    day_start = datetime.combine(report_date_ist, time(0, 0), tzinfo=IST)
    day_end = day_start + timedelta(days=1)

    live_posts = list(
        PublishedPost.objects.filter(
            workspace=workspace,
            is_dry_run=False,
            published_at__gte=day_start,
            published_at__lt=day_end,
        )
        .select_related("product")
        .order_by("published_at")
    )
    dry_run_jobs = AutomationJob.objects.filter(
        workspace=workspace,
        job_type=AutomationJob.JobType.PUBLISH_POST,
        status=AutomationJob.Status.COMPLETED,
        payload__simulated=True,
        updated_at__gte=day_start,
        updated_at__lt=day_end,
    ).count()

    day_scheduled = list(
        ScheduledPost.objects.filter(
            workspace=workspace,
            scheduled_for__gte=day_start,
            scheduled_for__lt=day_end,
        )
    )
    skipped_unapproved = sum(
        1
        for p in day_scheduled
        if p.status == ScheduledPost.Status.SKIPPED and "approv" in (p.skip_reason or "").lower()
    )
    failed_posts = sum(1 for p in day_scheduled if p.status == ScheduledPost.Status.FAILED)

    rendered_image_assets = MediaAsset.objects.filter(
        workspace=workspace,
        asset_type=MediaAsset.AssetType.IMAGE,
        created_at__gte=day_start,
        created_at__lt=day_end,
    ).only("id", "codec_info")
    rendered_images = sum(
        1 for asset in rendered_image_assets if (asset.codec_info or {}).get("kind") != "product_media"
    )
    rendered_reels = MediaAsset.objects.filter(
        workspace=workspace,
        asset_type=MediaAsset.AssetType.VIDEO,
        created_at__gte=day_start,
        created_at__lt=day_end,
    ).count()

    outbound_clicks = ClickEvent.objects.filter(
        workspace=workspace,
        clicked_at__gte=day_start,
        clicked_at__lt=day_end,
    ).count()

    comm_day = CommissionRecord.objects.filter(
        workspace=workspace,
        transaction_date__gte=day_start,
        transaction_date__lt=day_end,
    )
    pending_inr = comm_day.filter(status=CommissionRecord.Status.PENDING).aggregate(
        t=Sum("commission_amount")
    )["t"] or Decimal("0.00")
    confirmed_inr = comm_day.filter(status=CommissionRecord.Status.APPROVED).aggregate(
        t=Sum("commission_amount")
    )["t"] or Decimal("0.00")
    conversions_count = comm_day.count()
    has_merchant_clicks = comm_day.filter(reported_clicks__isnull=False).exists()
    merchant_clicks = (
        comm_day.aggregate(t=Sum("reported_clicks"))["t"] if has_merchant_clicks else "Unavailable"
    )

    permalinks = [
        {
            "product_title": pub.product.title,
            "channel": pub.channel,
            "published_url": pub.published_url or None,
            "platform_post_id": pub.platform_post_id,
        }
        for pub in live_posts
    ]

    from .autopilot_v6 import get_autopilot_v6_daily_report_metrics

    v6_metrics = get_autopilot_v6_daily_report_metrics(workspace, report_date_ist)

    return {
        "date_ist": report_date_ist.isoformat(),
        "live_published_count": len(live_posts),
        "dry_run_simulated_count": dry_run_jobs,
        "skipped_unapproved_count": skipped_unapproved,
        "failed_posts_count": failed_posts,
        "rendered_images_count": rendered_images,
        "rendered_reels_count": rendered_reels,
        "outbound_clicks_local": outbound_clicks,
        "reported_clicks_merchant": merchant_clicks,
        "reported_conversions": conversions_count,
        "pending_commissions_inr": f"{pending_inr:.2f}",
        "confirmed_commissions_inr": f"{confirmed_inr:.2f}",
        "live_permalinks": permalinks,
        "autopilot_v6": v6_metrics,
    }


def send_daily_campaign_report(
    workspace: Workspace,
    *,
    report_date_ist: date | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Send idempotent 22:00 IST daily Telegram analytics report backed by real DB queries."""
    target_date = report_date_ist or get_ist_now().date()
    with transaction.atomic():
        Workspace.objects.select_for_update().get(id=workspace.id)
        existing = ReportRun.objects.filter(
            workspace=workspace,
            report_type="daily_summary",
            period_start=target_date,
            period_end=target_date,
            status="completed",
        ).first()
        if existing and not force:
            return {
                "already_sent": True,
                "report_run_id": str(existing.id),
                "summary": existing.summary_payload,
            }

    summary = build_daily_report_payload(workspace, target_date)
    lines = [
        f"Daily Performance Report — {summary['date_ist']} (22:00 IST)",
        f"• Live published posts: {summary['live_published_count']}",
        f"• DRY_RUN simulations: {summary['dry_run_simulated_count']}",
        f"• Skipped (unapproved): {summary['skipped_unapproved_count']} · Failed: {summary['failed_posts_count']}",
        f"• Rendered media: {summary['rendered_images_count']} image(s), {summary['rendered_reels_count']} Reel(s)",
        f"• Outbound storefront clicks (local): {summary['outbound_clicks_local']}",
        f"• Merchant clicks: {summary['reported_clicks_merchant']} · Conversions: {summary['reported_conversions']}",
        f"• Commissions (INR): ₹{summary['confirmed_commissions_inr']} confirmed · ₹{summary['pending_commissions_inr']} pending",
    ]
    v6 = summary.get("autopilot_v6") or {}
    if v6:
        ft = v6.get("free_tier_usage") or {}
        lines.append(
            f"• Research recs sent: {v6.get('research_recommendations_batches_today', 0)} · "
            f"Affiliate links received: {v6.get('affiliate_links_received_today', 0)}"
        )
        lines.append(
            f"• Free-tier quota usage: GH Actions {ft.get('github_actions_pct', 0)}% · "
            f"Cloudinary {ft.get('cloudinary_pct', 0)}% · Gemini {ft.get('gemini_pct', 0)}%"
        )
        skipped_v6 = v6.get("auto_skipped_products_today") or []
        if skipped_v6:
            lines.append(f"• Auto-skipped products ({len(skipped_v6)}):")
            for item in skipped_v6[:5]:
                lines.append(f"  - {str(item.get('title') or '')[:42]}: {str(item.get('reason') or '')[:80]}")
    if summary["live_permalinks"]:
        lines.append("Instagram Live Permalinks:")
        for item in summary["live_permalinks"][:10]:
            url_part = item["published_url"] or f"ID {item['platform_post_id']}"
            lines.append(f"  - {item['product_title'][:42]}: {url_part}")

    text = "\n".join(lines)
    delivered = False
    try:
        delivered = bool(send_workspace_telegram_message(workspace, text))
    except Exception:
        delivered = False

    now = timezone.now()
    run, _ = ReportRun.objects.update_or_create(
        workspace=workspace,
        report_type="daily_summary",
        period_start=target_date,
        period_end=target_date,
        defaults={
            "status": "completed",
            "summary_payload": summary,
            "sent_at": now if delivered else None,
        },
    )
    AnalyticsSnapshot.objects.update_or_create(
        workspace=workspace,
        snapshot_date=target_date,
        defaults={
            "active_products": Product.objects.filter(
                workspace=workspace, status=Product.Status.APPROVED
            ).count(),
            "posts_published": summary["live_published_count"],
            "reels_rendered": summary["rendered_reels_count"],
            "failed_jobs": summary["failed_posts_count"],
            "outbound_clicks_local": summary["outbound_clicks_local"],
            "reported_conversions": summary["reported_conversions"],
            "pending_commissions": Decimal(summary["pending_commissions_inr"]),
            "confirmed_commissions": Decimal(summary["confirmed_commissions_inr"]),
        },
    )
    Notification.objects.create(
        workspace=workspace,
        event_type="analytics.daily_report",
        severity=Notification.Severity.INFO,
        title=f"Daily report for {summary['date_ist']} (IST)",
        message=text,
        delivered_telegram=delivered,
    )
    return {
        "already_sent": False,
        "delivered_telegram": delivered,
        "report_run_id": str(run.id),
        "summary": summary,
    }


def _parse_hhmm(raw: str | None) -> tuple[int, int]:
    cleaned = (raw or "22:00").strip()
    try:
        hh_s, mm_s = cleaned.split(":", 1)
        return max(0, min(23, int(hh_s))), max(0, min(59, int(mm_s)))
    except Exception:
        return 22, 0


def run_due_daily_automation_ticks(*, worker_id: str = "scheduler") -> dict[str, Any]:
    """Executed from Cloudflare Worker tick: advance tomorrow prep, approval reminders, and 22:00 IST reports."""
    now_ist = get_ist_now()
    today_date = now_ist.date()
    tomorrow_date = today_date + timedelta(days=1)

    active_workspaces = list(
        Workspace.objects.filter(automation_enabled=True, global_pause=False).order_by("created_at")
    )

    prep_results: list[dict[str, Any]] = []
    recovery_results: list[dict[str, Any]] = []
    reminder_results: list[dict[str, Any]] = []
    report_results: list[dict[str, Any]] = []
    research_results: list[dict[str, Any]] = []

    from apps.commerce.discovery_v2 import (
        get_due_research_slot_ist,
        get_workspace_discovery_v2_config,
        run_product_research_v2,
    )

    for ws in active_workspaces:
        # 0. Idempotent Discovery V2 research slots (06:00, 12:00, 18:00 IST configurable per workspace)
        try:
            v2_cfg = get_workspace_discovery_v2_config(ws)
            due_slot = get_due_research_slot_ist(v2_cfg.get("research_slots_ist"), now=now_ist)
            if due_slot:
                res_v2 = run_product_research_v2(
                    ws,
                    slot_label=due_slot,
                    source=worker_id,
                    force=False,
                    respect_pause=True,
                )
                if not res_v2.get("skipped"):
                    research_results.append({"workspace_id": str(ws.id), **res_v2})
        except Exception as exc:
            research_results.append({"workspace_id": str(ws.id), "error": str(exc)[:240]})

        # 0b. Reevaluate unscheduled, completed Autopilot V6 creatives & recover orphans
        try:
            from .autopilot_v6 import (
                is_autopilot_v6_enabled,
                recover_and_schedule_autopilot_v6_creatives,
            )

            if is_autopilot_v6_enabled(ws):
                rec_res = recover_and_schedule_autopilot_v6_creatives(ws, worker_id=worker_id)
                if (
                    rec_res.get("attached_posts")
                    or rec_res.get("validated_count")
                    or rec_res.get("scheduled_count")
                    or rec_res.get("deferred_count")
                    or rec_res.get("blocked_count")
                    or rec_res.get("failed_count")
                    or rec_res.get("evaluated_count")
                ):
                    recovery_results.append(rec_res)
        except Exception as exc:
            recovery_results.append({"workspace_id": str(ws.id), "error": str(exc)[:240]})

        # 1. Advance & incremental preparation:
        #    When Autopilot V6 is enabled, also incrementally schedule remaining open future Today IST slots;
        #    always prepare Tomorrow IST once it reaches 18:00 IST.
        try:
            from .autopilot_v6 import is_autopilot_v6_enabled

            if is_autopilot_v6_enabled(ws):
                res_today = prepare_daily_campaign(
                    ws, target_date_ist=today_date, source=worker_id
                )
                if res_today.get("planned_count") or res_today.get("errors"):
                    prep_results.append(res_today)
            if now_ist.hour >= 18:
                res_tomorrow = prepare_daily_campaign(
                    ws, target_date_ist=tomorrow_date, source=worker_id
                )
                if res_tomorrow.get("planned_count") or res_tomorrow.get("errors"):
                    prep_results.append(res_tomorrow)
        except Exception as exc:
            prep_results.append({"workspace_id": str(ws.id), "error": str(exc)[:240]})

        # 2. Approval reminders for upcoming campaign slots
        try:
            rem = send_campaign_approval_reminders(ws, now_ist=now_ist)
            if rem.get("sent"):
                reminder_results.append({"workspace_id": str(ws.id), **rem})
        except Exception:
            pass

        # 3. Daily 22:00 IST report (respects workspace Telegram channel configured time)
        try:
            channel = (
                NotificationChannel.objects.filter(
                    workspace=ws,
                    channel_type=NotificationChannel.ChannelType.TELEGRAM,
                    is_enabled=True,
                )
                .order_by("-updated_at")
                .first()
            )
            rep_hour, rep_min = _parse_hhmm(channel.daily_report_time_ist if channel else "22:00")
            due_dt = datetime.combine(today_date, time(rep_hour, rep_min), tzinfo=IST)
            if now_ist >= due_dt:
                rep_res = send_daily_campaign_report(ws, report_date_ist=today_date, force=False)
                if not rep_res.get("already_sent"):
                    report_results.append({"workspace_id": str(ws.id), **rep_res})
        except Exception:
            pass

    # Independent Organic Content Mode runs even without affiliate products/approvals
    organic_results: dict[str, Any] = {}
    try:
        from .organic_service import run_organic_autopilot_tick

        organic_results = run_organic_autopilot_tick(worker_id=worker_id)
    except Exception as exc:
        import logging
        from apps.core.security import sanitize_error_message

        logging.getLogger(__name__).exception(
            "daily_automation.organic_tick_failed worker_id=%s error_class=%s",
            worker_id,
            type(exc).__name__,
        )
        organic_results = {
            "ok": False,
            "error_class": type(exc).__name__,
            "error": sanitize_error_message(str(exc), max_length=240),
        }

    return {
        "discovery_v2_research": research_results,
        "autopilot_v6_recovery": recovery_results,
        "prepared_campaigns": prep_results,
        "approval_reminders": reminder_results,
        "daily_reports": report_results,
        "organic_content": organic_results,
    }


def _serialize_day_plan(workspace: Workspace, target_date_ist: date) -> dict[str, Any]:
    day_start = datetime.combine(target_date_ist, time(0, 0), tzinfo=IST)
    day_end = day_start + timedelta(days=1)

    posts = list(
        ScheduledPost.objects.filter(
            workspace=workspace,
            scheduled_for__gte=day_start,
            scheduled_for__lt=day_end,
        )
        .select_related("product", "draft", "media_asset", "slot")
        .order_by("scheduled_for")
    )
    cancelled_ids = get_cancelled_post_ids_for_workspace(workspace, [str(p.id) for p in posts])

    # Load render jobs matching drafts/posts for status telemetry
    render_jobs = list(
        AutomationJob.objects.filter(
            workspace=workspace,
            job_type__in=[AutomationJob.JobType.RENDER_IMAGE, AutomationJob.JobType.RENDER_VIDEO],
            created_at__gte=timezone.now() - timedelta(days=3),
        ).order_by("-updated_at")
    )
    render_by_post: dict[str, AutomationJob] = {}
    render_by_draft: dict[str, AutomationJob] = {}
    for rj in render_jobs:
        pl = rj.payload if isinstance(rj.payload, dict) else {}
        if pl.get("scheduled_post_id") and str(pl["scheduled_post_id"]) not in render_by_post:
            render_by_post[str(pl["scheduled_post_id"])] = rj
        if pl.get("draft_id") and str(pl["draft_id"]) not in render_by_draft:
            render_by_draft[str(pl["draft_id"])] = rj

    pub_map = {
        str(pub.scheduled_post_id): pub
        for pub in PublishedPost.objects.filter(scheduled_post__in=posts, is_dry_run=False)
    }

    items: list[dict[str, Any]] = []
    for p in posts:
        pid = str(p.id)
        draft = p.draft
        draft_meta = (draft.advantages_limitations or {}) if draft and isinstance(draft.advantages_limitations, dict) else {}
        render_job = render_by_post.get(pid) or (render_by_draft.get(str(p.draft_id)) if p.draft_id else None)
        pub = pub_map.get(pid)
        is_cancelled = pid in cancelled_ids or (
            p.status == ScheduledPost.Status.SKIPPED and "cancel" in (p.skip_reason or "").lower()
        )
        is_auto_validated = bool(
            draft
            and draft.approval_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW
            and draft_meta.get("automated_quality_gate_passed") is True
            and draft_meta.get("approval_basis") == "autopilot_v6_policy"
        )
        items.append(
            {
                "id": pid,
                "product_id": str(p.product_id),
                "product_title": p.product.title,
                "merchant": p.product.merchant,
                "public_price_display": p.product.public_price_display,
                "content_kind": p.content_kind,
                "channel": p.channel,
                "scheduled_for": p.scheduled_for.astimezone(IST).isoformat(),
                "time_ist": p.scheduled_for.astimezone(IST).strftime("%H:%M"),
                "slot_id": str(p.slot_id) if p.slot_id else None,
                "slot_label": p.slot.label if p.slot else "",
                "status": "cancelled" if is_cancelled else p.status,
                "skip_reason": p.skip_reason,
                "is_dry_run": p.is_dry_run,
                "is_campaign": str(p.idempotency_key or "").startswith("campaign:"),
                "draft_id": str(draft.id) if draft else None,
                "draft_language": draft.language if draft else (p.slot.language if p.slot else "en"),
                "draft_status": draft.approval_status if draft else "missing",
                "auto_validated": is_auto_validated,
                "draft_caption": draft.short_caption if draft else "",
                "tracked_storefront_url": draft_meta.get("tracked_storefront_url") or "",
                "template_preset": draft_meta.get("template_preset") or "",
                "music_only": bool(draft_meta.get("music_only", p.content_kind == "reel")),
                "animation_style": draft_meta.get("animation_style") or "",
                "music_track_title": draft_meta.get("music_track_title") or "",
                "live_publish_confirmed": bool(draft_meta.get("live_publish_confirmed", False)),
                "render_status": (
                    "completed"
                    if p.media_asset_id
                    else (render_job.status if render_job else "pending")
                ),
                "render_progress_pct": (
                    100
                    if p.media_asset_id
                    else int(((render_job.payload or {}).get("progress_pct") or 0) if render_job else 0)
                ),
                "media_asset": (
                    {
                        "id": str(p.media_asset.id),
                        "asset_type": p.media_asset.asset_type,
                        "storage_url": p.media_asset.storage_url,
                        "width": p.media_asset.width,
                        "height": p.media_asset.height,
                    }
                    if p.media_asset
                    else None
                ),
                "published_url": pub.published_url if pub else None,
                "platform_post_id": pub.platform_post_id if pub else None,
                "published_at": pub.published_at.astimezone(IST).isoformat() if pub else None,
            }
        )

    active_items = [i for i in items if i["status"] not in ("cancelled", "skipped")]
    counts = {
        "total": len(items),
        "images": sum(1 for i in active_items if i["content_kind"] == "image"),
        "reels": sum(1 for i in active_items if i["content_kind"] == "reel"),
        "rendered": sum(1 for i in active_items if i["render_status"] == "completed"),
        "awaiting_review": sum(1 for i in active_items if i["draft_status"] == "awaiting_review" and not i["auto_validated"]),
        "auto_validated": sum(1 for i in active_items if i["auto_validated"]),
        "approved": sum(1 for i in active_items if i["draft_status"] == "approved"),
        "published_live": sum(1 for i in items if i["status"] == "published" and not i["is_dry_run"]),
        "skipped": sum(1 for i in items if i["status"] == "skipped"),
    }

    return {
        "date_ist": target_date_ist.isoformat(),
        "counts": counts,
        "posts": items,
    }


def get_daily_campaign_status(workspace: Workspace) -> dict[str, Any]:
    """Return complete Today & Tomorrow IST campaign plans, slots, safeguards, and publishing history."""
    if not PublishingSlot.objects.filter(workspace=workspace).exists():
        seed_default_schedule(workspace)

    now_ist = get_ist_now()
    today_date = now_ist.date()
    tomorrow_date = today_date + timedelta(days=1)

    slots = list(PublishingSlot.objects.filter(workspace=workspace).order_by("time_ist"))
    recent_published = list(
        PublishedPost.objects.filter(workspace=workspace)
        .select_related("product", "scheduled_post")
        .order_by("-published_at")[:20]
    )
    last_report = (
        ReportRun.objects.filter(workspace=workspace, report_type="daily_summary")
        .order_by("-period_end", "-created_at")
        .first()
    )

    return {
        "workspace_id": str(workspace.id),
        "now_ist": now_ist.isoformat(),
        "safeguards": get_workspace_publishing_safeguards(workspace),
        "free_tier": get_free_tier_usage_summary(workspace),
        "telegram": get_telegram_workspace_status(workspace),
        "quotas": {
            "max_images_per_day": workspace.max_images_per_day,
            "max_reels_per_day": workspace.max_reels_per_day,
            "prep_lead_minutes": workspace.prep_lead_minutes,
        },
        "slots": [
            {
                "id": str(s.id),
                "time_ist": s.time_ist.strftime("%H:%M"),
                "label": s.label,
                "content_kind": s.content_kind,
                "language": s.language,
                "is_active": s.is_active,
                "prep_lead_minutes": s.prep_lead_minutes,
            }
            for s in slots
        ],
        "today": _serialize_day_plan(workspace, today_date),
        "tomorrow": _serialize_day_plan(workspace, tomorrow_date),
        "publishing_history": [
            {
                "id": str(pub.id),
                "product_id": str(pub.product_id),
                "product_title": pub.product.title,
                "channel": pub.channel,
                "content_kind": pub.scheduled_post.content_kind if pub.scheduled_post_id else "image",
                "platform_post_id": pub.platform_post_id,
                "published_url": pub.published_url or None,
                "published_at": pub.published_at.astimezone(IST).isoformat(),
                "is_dry_run": pub.is_dry_run,
            }
            for pub in recent_published
        ],
        "last_daily_report": (
            {
                "id": str(last_report.id),
                "period_end": last_report.period_end.isoformat(),
                "sent_at": last_report.sent_at.astimezone(IST).isoformat() if last_report.sent_at else None,
                "summary": last_report.summary_payload,
            }
            if last_report
            else None
        ),
    }
