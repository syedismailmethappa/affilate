"""Safe product discovery, duplicate detection, configurable scoring, affiliate link tracking,
and automatic daily selection for 6 image posts + 2 music-only Reels.

Safeguards:
- ZERO unauthorized Amazon scraping or third-party HTML fetching.
- ZERO fabricated prices, discounts, reviews, or unauthorized product images.
- Preserves existing DRY_RUN, ALLOW_LIVE_PUBLISHING, and workspace isolation rules.
- Reuses existing Django models (zero new models or migrations required).
"""
from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import datetime, time, timedelta
from difflib import SequenceMatcher
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from apps.accounts.models import AuditLog, BrandKit
from apps.analytics.models import ClickEvent
from apps.content.models import ContentDraft, VideoProject
from apps.core.security import validate_safe_external_url
from .models import AffiliateAccount, AffiliateLink, AffiliateNetwork, Product, ProductMedia

IST = ZoneInfo("Asia/Kolkata")

TRACKING_QUERY_STRIP = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "igshid",
        "ref",
        "ref_",
        "tag",
        "linkcode",
        "linkid",
        "camp",
        "creative",
        "creativeasin",
        "affid",
        "affextparam1",
        "affextparam2",
        "subid",
        "ascsubtag",
    }
)

DEFAULT_SCORING_CONFIG: dict[str, Any] = {
    "weights": {
        "verified_status": 25,
        "specs_completeness": 20,
        "authorized_media": 20,
        "valid_affiliate_url": 15,
        "offer_freshness": 10,
        "rotation_priority": 10,
    },
    "min_eligibility_score": 60,
    "min_description_length": 20,
    "max_verification_age_hours": 48,
    "dedup_content_window_days": 7,
    "require_authorized_media": False,
    "exclude_amazon_without_api": False,
}

NEXT_DISCOVERY_HOURS_IST = (8, 20)  # 08:00 IST and 20:00 IST windows


def _norm_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", (value or "").lower())).strip()


def normalize_url_for_dedup(raw_url: str | None) -> str:
    """Canonicalize a product URL by removing tracking params, fragments, and trailing slashes."""
    if not raw_url:
        return ""
    try:
        parsed = urlparse(raw_url.strip())
    except ValueError:
        return (raw_url or "").strip().lower()
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.rstrip("/") or "/"
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_STRIP
    ]
    kept_params.sort()
    return urlunparse((parsed.scheme.lower() or "https", host, path, "", urlencode(kept_params), ""))


def _detect_tracking_param_name(url: str, network_slug: str = "") -> str:
    host = (urlparse(url).hostname or "").lower()
    slug = (network_slug or "").lower()
    if "amazon." in host or host == "link.amazon" or host.endswith(".link.amazon") or "amzn." in host or "amazon" in slug:
        return "tag"
    if "flipkart." in host or "flipkart" in slug:
        return "affid"
    if "cuelinks" in slug:
        return "subid"
    if "earnkaro" in slug:
        return "subid"
    return "aff_tag"


def validate_and_apply_tracking(
    url: str,
    partner_tag: str | None = None,
    network_slug: str = "",
) -> dict[str, Any]:
    """Validate an affiliate URL and apply workspace tracking tag while preserving existing params."""
    safe_url = validate_safe_external_url(url, resolve_dns=False)
    parsed = urlparse(safe_url)
    query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
    existing_keys = {k.lower(): v for k, v in query_pairs}

    cleaned_tag = (partner_tag or "").strip()
    tracking_param = _detect_tracking_param_name(safe_url, network_slug)
    applied_tag = False
    preserved_params = list(existing_keys.keys())

    # Never overwrite an existing tracking tag or shorten-link redirect URL (e.g. amzn.to, link.amazon)
    host_norm = (parsed.hostname or "").lower().strip(".").removeprefix("www.")
    is_short_redirector = host_norm in {
        "amzn.to",
        "amzn.in",
        "amzn.asia",
        "link.amazon",
        "link.amazon.in",
        "link.amazon.com",
        "fkrt.it",
        "fkrt.co",
        "bit.ly",
        "tinyurl.com",
    } or host_norm.endswith(".link.amazon")
    if cleaned_tag and not is_short_redirector and tracking_param.lower() not in existing_keys:
        query_pairs.append((tracking_param, cleaned_tag))
        applied_tag = True

    final_url = urlunparse(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            urlencode(query_pairs, doseq=True),
            parsed.fragment,
        )
    )
    return {
        "valid": True,
        "url": final_url,
        "original_url": safe_url,
        "hostname": (parsed.hostname or "").lower(),
        "tracking_param": tracking_param,
        "applied_tag": applied_tag,
        "preserved_params": preserved_params,
        "is_short_redirector": is_short_redirector,
    }


def resolve_workspace_partner_tag(workspace, network: AffiliateNetwork | None = None) -> str:
    """Lookup workspace-specific partner tracking ID from AffiliateAccount (never leaks across networks)."""
    if not workspace:
        return ""
    qs = AffiliateAccount.objects.filter(workspace=workspace).exclude(partner_tag="")
    if network is not None:
        matched = qs.filter(network=network).order_by("-last_verified_at", "-created_at").first()
        return matched.partner_tag.strip() if matched else ""
    fallback = qs.order_by("-last_verified_at", "-created_at").first()
    return fallback.partner_tag.strip() if fallback else ""


def ensure_trackable_affiliate_link(
    workspace,
    product: Product,
    *,
    source_url_override: str | None = None,
    partner_tag_override: str | None = None,
) -> tuple[AffiliateLink, dict[str, Any]]:
    """Create or refresh a validated AffiliateLink preserving existing tracking params."""
    raw_url = (source_url_override or product.affiliate_url or "").strip()
    partner_tag = (
        partner_tag_override.strip()
        if isinstance(partner_tag_override, str) and partner_tag_override.strip()
        else resolve_workspace_partner_tag(workspace, product.network)
    )
    net_slug = product.network.slug if product.network_id else ""
    validation = validate_and_apply_tracking(raw_url, partner_tag=partner_tag, network_slug=net_slug)

    link = (
        AffiliateLink.objects.filter(workspace=workspace, product=product)
        .order_by("-created_at")
        .first()
    )
    if link is None:
        short_code = f"ap-{uuid.uuid4().hex[:10]}"
        link = AffiliateLink.objects.create(
            workspace=workspace,
            product=product,
            network=product.network,
            short_code=short_code,
            destination_url=validation["url"],
            preserves_tracking_params=True,
            is_active=True,
            last_checked_at=timezone.now(),
        )
    else:
        link.destination_url = validation["url"]
        link.preserves_tracking_params = True
        link.is_active = True
        link.last_checked_at = timezone.now()
        link.save(update_fields=["destination_url", "preserves_tracking_params", "is_active", "last_checked_at", "updated_at"])

    return link, validation


def find_duplicate_match(
    workspace,
    *,
    title: str,
    merchant: str,
    source_url: str,
    external_sku: str = "",
    exclude_product_id: str | None = None,
) -> dict[str, Any] | None:
    """Detect whether a candidate product duplicates an existing record in the same workspace."""
    norm_sku = (external_sku or "").strip().lower()
    norm_merchant = _norm_text(merchant)
    canon_url = normalize_url_for_dedup(source_url)
    norm_title = _norm_text(title)

    qs = Product.objects.filter(workspace=workspace)
    if exclude_product_id:
        qs = qs.exclude(id=exclude_product_id)

    for existing in qs.only("id", "title", "merchant", "external_sku", "source_url"):
        if norm_sku and existing.external_sku and existing.external_sku.strip().lower() == norm_sku:
            if not norm_merchant or _norm_text(existing.merchant) == norm_merchant:
                return {
                    "product_id": str(existing.id),
                    "title": existing.title,
                    "reason": "matching_sku",
                    "confidence": 1.0,
                }
        if canon_url and normalize_url_for_dedup(existing.source_url) == canon_url:
            return {
                "product_id": str(existing.id),
                "title": existing.title,
                "reason": "matching_url",
                "confidence": 0.98,
            }
        existing_title = _norm_text(existing.title)
        if norm_title and existing_title:
            if norm_title == existing_title:
                return {
                    "product_id": str(existing.id),
                    "title": existing.title,
                    "reason": "exact_title",
                    "confidence": 0.95,
                }
            if norm_merchant and _norm_text(existing.merchant) == norm_merchant:
                ratio = SequenceMatcher(None, norm_title, existing_title).ratio()
                if ratio >= 0.86:
                    return {
                        "product_id": str(existing.id),
                        "title": existing.title,
                        "reason": "similar_title",
                        "confidence": round(ratio, 2),
                    }
    return None


def find_workspace_duplicate_groups(products: list[Product]) -> list[dict[str, Any]]:
    """Group potential duplicate products within a workspace catalog."""
    groups: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    by_sku: dict[tuple[str, str], list[Product]] = defaultdict(list)
    by_url: dict[str, list[Product]] = defaultdict(list)
    by_title: dict[str, list[Product]] = defaultdict(list)

    for p in products:
        if p.external_sku:
            by_sku[(_norm_text(p.merchant), p.external_sku.strip().lower())].append(p)
        canon = normalize_url_for_dedup(p.source_url)
        if canon:
            by_url[canon].append(p)
        nt = _norm_text(p.title)
        if nt:
            by_title[nt].append(p)

    def _add_group(reason: str, items: list[Product]) -> None:
        if len(items) < 2:
            return
        ids = tuple(sorted(str(x.id) for x in items))
        key = (reason, "|".join(ids))
        if key in seen_pairs:
            return
        seen_pairs.add(key)
        groups.append(
            {
                "reason": reason,
                "count": len(items),
                "products": [
                    {
                        "id": str(x.id),
                        "title": x.title,
                        "merchant": x.merchant,
                        "status": x.status,
                        "source_url": x.source_url,
                    }
                    for x in items
                ],
            }
        )

    for items in by_sku.values():
        _add_group("matching_sku", items)
    for items in by_url.values():
        _add_group("matching_url", items)
    for items in by_title.values():
        _add_group("exact_title", items)

    return groups


def get_workspace_scoring_config(workspace) -> dict[str, Any]:
    """Load configurable product discovery scoring weights from BrandKit.social_links."""
    merged = {
        "weights": dict(DEFAULT_SCORING_CONFIG["weights"]),
        "min_eligibility_score": DEFAULT_SCORING_CONFIG["min_eligibility_score"],
        "min_description_length": DEFAULT_SCORING_CONFIG["min_description_length"],
        "max_verification_age_hours": DEFAULT_SCORING_CONFIG["max_verification_age_hours"],
        "dedup_content_window_days": DEFAULT_SCORING_CONFIG["dedup_content_window_days"],
        "require_authorized_media": DEFAULT_SCORING_CONFIG["require_authorized_media"],
        "exclude_amazon_without_api": DEFAULT_SCORING_CONFIG["exclude_amazon_without_api"],
    }
    brand = BrandKit.objects.filter(workspace=workspace).first()
    if brand and isinstance(brand.social_links, dict):
        saved = brand.social_links.get("discovery_scoring")
        if isinstance(saved, dict):
            if isinstance(saved.get("weights"), dict):
                for key in merged["weights"]:
                    val = saved["weights"].get(key)
                    if isinstance(val, (int, float)) and 0 <= val <= 100:
                        merged["weights"][key] = int(val)
            for num_key, lo, hi in (
                ("min_eligibility_score", 0, 100),
                ("min_description_length", 0, 500),
                ("max_verification_age_hours", 1, 720),
                ("dedup_content_window_days", 0, 90),
            ):
                val = saved.get(num_key)
                if isinstance(val, (int, float)) and lo <= val <= hi:
                    merged[num_key] = int(val)
            for bool_key in ("require_authorized_media", "exclude_amazon_without_api"):
                if isinstance(saved.get(bool_key), bool):
                    merged[bool_key] = saved[bool_key]
    return merged


def save_workspace_scoring_config(workspace, incoming: dict[str, Any]) -> dict[str, Any]:
    """Persist scoring configuration in existing BrandKit JSONField (zero migrations)."""
    current = get_workspace_scoring_config(workspace)
    if isinstance(incoming.get("weights"), dict):
        for key in current["weights"]:
            if key in incoming["weights"]:
                try:
                    val = int(incoming["weights"][key])
                except (TypeError, ValueError):
                    continue
                current["weights"][key] = max(0, min(100, val))

    for num_key, lo, hi in (
        ("min_eligibility_score", 0, 100),
        ("min_description_length", 0, 500),
        ("max_verification_age_hours", 1, 720),
        ("dedup_content_window_days", 0, 90),
    ):
        if num_key in incoming:
            try:
                val = int(incoming[num_key])
            except (TypeError, ValueError):
                continue
            current[num_key] = max(lo, min(hi, val))

    for bool_key in ("require_authorized_media", "exclude_amazon_without_api"):
        if isinstance(incoming.get(bool_key), bool):
            current[bool_key] = incoming[bool_key]

    brand, _ = BrandKit.objects.get_or_create(
        workspace=workspace,
        defaults={"store_name": workspace.name},
    )
    social = dict(brand.social_links) if isinstance(brand.social_links, dict) else {}
    social["discovery_scoring"] = current
    brand.social_links = social
    brand.save(update_fields=["social_links", "updated_at"])
    return current


def score_product_eligibility(
    product: Product,
    config: dict[str, Any] | None = None,
    *,
    has_recent_content: bool = False,
    has_active_link: bool = False,
) -> dict[str, Any]:
    """Compute a transparent 0-100 eligibility score and missing-information checklist."""
    cfg = config or DEFAULT_SCORING_CONFIG
    weights = cfg["weights"]
    total_weight = sum(weights.values()) or 100

    media_items = list(product.media_items.all())
    authorized_media = [m for m in media_items if m.can_use_in_render]
    has_restricted_only = bool(media_items) and not authorized_media and any(
        m.rights_status == ProductMedia.RightsStatus.RESTRICTED for m in media_items
    )

    desc_ok = len((product.description or "").strip()) >= int(cfg["min_description_length"])
    url_valid = False
    try:
        validate_safe_external_url(product.affiliate_url, resolve_dns=False)
        url_valid = True
    except ValueError:
        url_valid = False

    now = timezone.now()
    is_expired = bool(product.offer_expires_at and product.offer_expires_at <= now)
    is_available = product.availability in (
        Product.Availability.IN_STOCK,
        Product.Availability.LOW_STOCK,
    )
    is_approved = product.status == Product.Status.APPROVED
    max_age_h = int(cfg["max_verification_age_hours"])
    verified_fresh = bool(
        product.verified_at and ((now - product.verified_at).total_seconds() / 3600) <= max_age_h
    )
    never_or_old_promoted = not product.last_promoted_at or (
        (now - product.last_promoted_at).total_seconds() >= 86400 * 3
    )

    breakdown: dict[str, int] = {
        "verified_status": weights["verified_status"] if (is_approved and verified_fresh) else (
            int(weights["verified_status"] * 0.5) if is_approved or verified_fresh else 0
        ),
        "specs_completeness": weights["specs_completeness"] if desc_ok else (
            int(weights["specs_completeness"] * 0.35) if (product.description or "").strip() else 0
        ),
        "authorized_media": weights["authorized_media"] if authorized_media else (
            0 if has_restricted_only else int(weights["authorized_media"] * 0.25)
        ),
        "valid_affiliate_url": weights["valid_affiliate_url"] if (url_valid and has_active_link) else (
            int(weights["valid_affiliate_url"] * 0.75) if url_valid else 0
        ),
        "offer_freshness": weights["offer_freshness"] if (not is_expired and is_available) else 0,
        "rotation_priority": weights["rotation_priority"] if never_or_old_promoted else 0,
    }
    raw_score = sum(breakdown.values())
    score = int(round(max(0, min(100, (raw_score / total_weight) * 100))))

    missing_checklist: list[str] = []
    blockers: list[str] = []

    if not is_approved:
        blockers.append(f"Status is '{product.status}' (approval required).")
        missing_checklist.append("Approve product for promotion")
    if product.merchant_restricted:
        blockers.append("Merchant restriction blocks automated promotion.")
        missing_checklist.append("Resolve merchant restriction")
    if is_expired:
        blockers.append("Offer has expired.")
        missing_checklist.append("Update or remove expired offer")
    if not is_available:
        blockers.append(f"Availability is '{product.availability}'.")
        missing_checklist.append("Confirm product is in stock")
    if not url_valid:
        blockers.append("Affiliate URL is missing or invalid.")
        missing_checklist.append("Add valid public HTTPS affiliate URL")
    if product.current_price <= 0:
        blockers.append("Current price must be greater than zero.")
        missing_checklist.append("Add verified product price")
    if not verified_fresh:
        blockers.append("Product verification is missing or stale.")
        missing_checklist.append("Re-verify price and availability")
    if not desc_ok:
        blockers.append("Insufficient verified specifications.")
        missing_checklist.append(f"Add at least {cfg['min_description_length']} characters of specs")
    if has_restricted_only:
        blockers.append("Only restricted media attached.")
        missing_checklist.append("Replace restricted image with authorized media")
    elif not authorized_media:
        missing_checklist.append("Upload authorized product image (or use text-only template)")
        if cfg.get("require_authorized_media"):
            blockers.append("Authorized product media is required by workspace policy.")
    if cfg.get("exclude_amazon_without_api") and product.is_amazon_product and not product.is_price_authorized:
        blockers.append("Amazon listing awaits authorized PA-API pricing.")
        missing_checklist.append("Connect Amazon PA-API or disable price restriction gate")
    if not has_active_link and url_valid:
        missing_checklist.append("Generate trackable storefront affiliate link")
    if has_recent_content:
        blockers.append("Duplicate content generated recently within deduplication window.")
        missing_checklist.append("Wait for rotation window to prevent duplicate posts")

    eligible = len(blockers) == 0 and score >= int(cfg["min_eligibility_score"])
    tier = "recommended" if eligible and score >= 80 else ("eligible" if eligible else "blocked")

    return {
        "score": score,
        "tier": tier,
        "eligible": eligible,
        "has_authorized_media": bool(authorized_media),
        "has_restricted_media_only": has_restricted_only,
        "url_valid": url_valid,
        "is_expired": is_expired,
        "is_available": is_available,
        "verified_fresh": verified_fresh,
        "specs_complete": desc_ok,
        "blockers": blockers,
        "missing_checklist": missing_checklist,
        "breakdown": breakdown,
    }


def exclude_expired_and_unavailable(workspace, *, dry_run: bool = False) -> dict[str, int]:
    """Automatically transition expired or out-of-stock offers out of active approval."""
    now = timezone.now()
    expired_qs = Product.objects.filter(
        workspace=workspace,
        status__in=[Product.Status.DRAFT, Product.Status.APPROVED],
        offer_expires_at__isnull=False,
        offer_expires_at__lte=now,
    )
    unavail_qs = Product.objects.filter(
        workspace=workspace,
        status=Product.Status.APPROVED,
        availability=Product.Availability.OUT_OF_STOCK,
    )
    expired_count = expired_qs.count()
    unavail_count = unavail_qs.count()
    if not dry_run:
        if expired_count:
            expired_qs.update(status=Product.Status.EXPIRED, updated_at=now)
        if unavail_count:
            unavail_qs.update(status=Product.Status.UNAVAILABLE, updated_at=now)
    return {"expired_excluded": expired_count, "unavailable_excluded": unavail_count}


def _rotate_by_category(scored_rows: list[dict[str, Any]], limit: int, used_ids: set[str]) -> list[dict[str, Any]]:
    """Pick up to `limit` items rotating categories and avoiding repeated products."""
    pool = [r for r in scored_rows if r["id"] not in used_ids]
    # Group by category preserving descending score order inside each bucket
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in pool:
        buckets[row["category"]].append(row)

    selected: list[dict[str, Any]] = []
    categories = sorted(buckets.keys(), key=lambda c: buckets[c][0]["eligibility"]["score"], reverse=True)
    last_cat: str | None = None

    while len(selected) < limit and any(buckets.values()):
        picked_this_round = False
        for cat in categories:
            if len(selected) >= limit:
                break
            if not buckets[cat]:
                continue
            if last_cat == cat and sum(1 for c in categories if buckets[c]) > 1:
                continue
            item = buckets[cat].pop(0)
            selected.append(item)
            used_ids.add(item["id"])
            last_cat = cat
            picked_this_round = True
        if not picked_this_round:
            break
    return selected


def compute_next_discovery_ist(now_utc: datetime | None = None) -> str:
    """Return ISO timestamp for the next scheduled discovery window in Asia/Kolkata."""
    ref = (now_utc or timezone.now()).astimezone(IST)
    for hour in NEXT_DISCOVERY_HOURS_IST:
        candidate = datetime.combine(ref.date(), time(hour=hour, minute=0), tzinfo=IST)
        if candidate > ref:
            return candidate.isoformat()
    tomorrow = ref.date() + timedelta(days=1)
    return datetime.combine(tomorrow, time(hour=NEXT_DISCOVERY_HOURS_IST[0], minute=0), tzinfo=IST).isoformat()


def select_daily_content_plan(
    workspace,
    *,
    image_quota: int | None = None,
    reel_quota: int | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Select eligible products for 6 image posts and 2 music-only Reels daily."""
    cfg = config or get_workspace_scoring_config(workspace)
    max_images = int(image_quota if image_quota is not None else min(workspace.max_images_per_day or 6, 6))
    max_reels = int(reel_quota if reel_quota is not None else min(workspace.max_reels_per_day or 2, 2))
    window_days = int(cfg["dedup_content_window_days"])
    cutoff = timezone.now() - timedelta(days=window_days)

    recent_draft_product_ids = set(
        str(pid)
        for pid in ContentDraft.objects.filter(
            workspace=workspace,
            created_at__gte=cutoff,
        )
        .exclude(approval_status=ContentDraft.ApprovalStatus.REJECTED)
        .values_list("product_id", flat=True)
    )
    recent_reel_product_ids = set(
        str(pid)
        for pid in VideoProject.objects.filter(
            workspace=workspace,
            created_at__gte=cutoff,
        )
        .exclude(render_status=VideoProject.RenderStatus.FAILED)
        .values_list("product_id", flat=True)
    )
    active_link_product_ids = set(
        str(pid)
        for pid in AffiliateLink.objects.filter(workspace=workspace, is_active=True).values_list(
            "product_id", flat=True
        )
    )

    products = list(
        Product.objects.filter(workspace=workspace)
        .select_related("network", "account")
        .prefetch_related("media_items", "price_history")
        .order_by("last_promoted_at", "-verified_at", "-created_at")
    )

    eligible_rows: list[dict[str, Any]] = []
    skipped_rows: list[dict[str, Any]] = []
    preferred_cats = set(workspace.preferred_categories or [])

    for product in products:
        pid = str(product.id)
        has_recent_any = pid in recent_draft_product_ids or pid in recent_reel_product_ids
        eval_res = score_product_eligibility(
            product,
            cfg,
            has_recent_content=has_recent_any,
            has_active_link=pid in active_link_product_ids,
        )
        row = {
            "id": pid,
            "title": product.title,
            "merchant": product.merchant,
            "category": product.category,
            "status": product.status,
            "network_name": product.network.name if product.network_id else "Manual Entry",
            "public_price_display": product.public_price_display,
            "has_authorized_media": eval_res["has_authorized_media"],
            "preferred_category": product.category in preferred_cats,
            "eligibility": eval_res,
        }
        if eval_res["eligible"]:
            eligible_rows.append(row)
        else:
            skipped_rows.append(
                {
                    "product_id": pid,
                    "title": product.title,
                    "reason": eval_res["blockers"][0] if eval_res["blockers"] else "Below minimum eligibility score.",
                    "score": eval_res["score"],
                }
            )

    eligible_rows.sort(
        key=lambda r: (
            1 if r["preferred_category"] else 0,
            1 if r["has_authorized_media"] else 0,
            r["eligibility"]["score"],
        ),
        reverse=True,
    )

    used_ids: set[str] = set()
    # Select music-only Reels first prioritizing products with rich specs & authorized media
    selected_reels = _rotate_by_category(eligible_rows, max_reels, used_ids)
    selected_images = _rotate_by_category(eligible_rows, max_images, used_ids)

    return {
        "image_quota": max_images,
        "reel_quota": max_reels,
        "selected_images": [
            {
                **r,
                "slot_type": "image",
                "format": "1080x1080",
                "requires_human_approval": True,
                "auto_publish": False,
            }
            for r in selected_images
        ],
        "selected_reels": [
            {
                **r,
                "slot_type": "reel",
                "format": "1080x1920",
                "music_only": True,
                "narration_enabled": False,
                "tts_called": False,
                "requires_human_approval": True,
                "auto_publish": False,
            }
            for r in selected_reels
        ],
        "skipped": skipped_rows[:40],
        "eligible_count": len(eligible_rows),
        "total_catalog_count": len(products),
        "categories_covered": sorted({r["category"] for r in (selected_images + selected_reels)}),
        "safeguards": {
            "dry_run": bool(getattr(settings, "DRY_RUN", True)),
            "allow_live_publishing": bool(getattr(settings, "ALLOW_LIVE_PUBLISHING", False)),
            "amazon_scraping_blocked": True,
            "music_only_default": True,
        },
        "next_discovery_at_ist": compute_next_discovery_ist(),
    }


def get_discovery_sources_status(workspace) -> list[dict[str, Any]]:
    """Report honest readiness for all supported product discovery sources in Strict Free Mode."""
    from apps.automation.free_tier import get_workspace_free_mode_config

    free_cfg = get_workspace_free_mode_config(workspace)
    accounts = list(
        AffiliateAccount.objects.filter(workspace=workspace).select_related("network")
    )
    connected_api_count = sum(1 for a in accounts if a.status == AffiliateAccount.Status.CONNECTED)
    cuelinks_account = next((a for a in accounts if getattr(a.network, "slug", "") == "cuelinks"), None)
    products_qs = Product.objects.filter(workspace=workspace)
    approved_count = products_qs.filter(status=Product.Status.APPROVED).count()
    csv_runs = AuditLog.objects.filter(workspace=workspace, action="product.csv_imported").count()
    paid_disabled = bool(free_cfg.get("strict_free_mode", True) or not free_cfg.get("allow_paid_integrations"))
    cuelinks_connected = bool(cuelinks_account and cuelinks_account.status == AffiliateAccount.Status.CONNECTED)

    return [
        {
            "id": "cuelinks_api",
            "name": "Cuelinks Publisher API v3 (Free)",
            "status": (
                "connected"
                if cuelinks_connected
                else (cuelinks_account.status if cuelinks_account else "pending_setup")
            ),
            "detail": (
                "Connected on free publisher tier (campaigns, link conversion, offers, channels, transactions). Product feeds & individual product images are unavailable via Cuelinks API."
                if cuelinks_connected
                else "Free documented publisher API permitted in Strict Free Mode (₹0 budget). Verify CUELINKS_API_KEY via Test Health. Product feeds & individual product images are unavailable via Cuelinks API."
            ),
            "item_count": 1 if cuelinks_connected else 0,
            "supports_auto_sync": False,
            "optional_paid": False,
            "pricing_tier": "free_documented",
            "product_feed_available": False,
            "product_images_available": False,
        },
        {
            "id": "official_api",
            "name": "Optional Affiliate APIs",
            "status": "disabled_by_default" if paid_disabled and connected_api_count == 0 else ("connected" if connected_api_count > 0 else "pending_setup"),
            "detail": (
                "Optional and disabled by default in Strict Free Mode (₹0 budget). Manual Amazon & merchant affiliate links work without API keys."
                if paid_disabled and connected_api_count == 0
                else f"{connected_api_count} authorized account(s) connected."
                if connected_api_count > 0
                else "No live API credentials verified yet. Unauthorized Amazon scraping is disabled."
            ),
            "item_count": connected_api_count,
            "supports_auto_sync": connected_api_count > 0 and not paid_disabled,
            "optional_paid": True,
        },
        *(
            [
                {
                    "id": "amazon_creators_api",
                    "name": "Amazon Creators API",
                    "status": "disabled_by_default" if paid_disabled else "pending_setup",
                    "detail": "Optional paid/unverified integration disabled by default in Strict Free Mode.",
                    "item_count": 0,
                    "supports_auto_sync": False,
                    "optional_paid": True,
                }
            ]
            if any(getattr(a.network, "slug", "") == "amazon-creators-india" for a in accounts)
            else []
        ),
        {
            "id": "external_trending",
            "name": "External Trending Research",
            "status": "unavailable",
            "detail": (
                "Unavailable in Strict Free Mode without authorized free feeds — AffiliatePilot AI reports this limitation instead of fabricating trending products."
            ),
            "item_count": 0,
            "supports_auto_sync": False,
            "optional_paid": True,
        },
        {
            "id": "csv_import",
            "name": "CSV Product Imports",
            "status": "ready",
            "detail": "Free UTF-8 CSV importer with SSRF URL checks, tracking-param preservation, and duplicate skipping.",
            "item_count": csv_runs,
            "supports_auto_sync": False,
            "optional_paid": False,
        },
        {
            "id": "manual_entry",
            "name": "Manual Product & Link Entry",
            "status": "ready",
            "detail": "Add verified products and manual Amazon affiliate links directly as drafts with Cloudinary media.",
            "item_count": products_qs.count(),
            "supports_auto_sync": False,
            "optional_paid": False,
        },
        {
            "id": "authorized_catalog",
            "name": "Authorized Product Catalog",
            "status": "ready" if approved_count > 0 else "empty",
            "detail": f"{approved_count} approved product(s) eligible for scoring and daily content selection.",
            "item_count": approved_count,
            "supports_auto_sync": False,
            "optional_paid": False,
        },
    ]


def get_import_history(workspace, limit: int = 15) -> list[dict[str, Any]]:
    """Return persisted import & discovery runs recorded in AuditLog."""
    logs = AuditLog.objects.filter(
        workspace=workspace,
        action__in=[
            "product.csv_imported",
            "product.discovery.run",
            "product.scoring.updated",
            "affiliate_link.generated",
        ],
    ).order_by("-created_at")[:limit]
    return [
        {
            "id": str(log.id),
            "action": log.action,
            "summary": log.summary,
            "metadata": log.metadata if isinstance(log.metadata, dict) else {},
            "created_at": log.created_at.isoformat(),
        }
        for log in logs
    ]


def record_outbound_click(
    short_code: str,
    *,
    source_channel: str = "storefront",
    referrer: str = "",
) -> dict[str, Any] | None:
    """Atomically increment AffiliateLink click count and record a ClickEvent."""
    link = (
        AffiliateLink.objects.select_related("workspace", "product")
        .filter(short_code=short_code, is_active=True)
        .first()
    )
    if not link:
        return None

    AffiliateLink.objects.filter(id=link.id).update(
        click_count_local=F("click_count_local") + 1,
        last_checked_at=timezone.now(),
    )
    link.refresh_from_db(fields=["click_count_local"])

    ClickEvent.objects.create(
        workspace=link.workspace,
        product=link.product,
        affiliate_link=link,
        source_channel=(source_channel or "storefront")[:32],
        referrer=(referrer or "")[:240],
        is_outbound_interaction=True,
    )
    return {
        "short_code": link.short_code,
        "product_id": str(link.product_id),
        "destination_url": link.destination_url,
        "click_count_local": link.click_count_local,
    }
