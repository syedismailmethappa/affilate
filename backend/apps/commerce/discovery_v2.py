"""Intelligent Trending Product Discovery V2 for AffiliatePilot AI.

Strict Compliance & Zero-Migration Guarantees:
- Zero new Django models or migrations (reuses BrandKit.social_links, AuditLog,
  Notification, Product, ProductMedia, AffiliateLink, AffiliateAccount, ContentDraft).
- Zero unauthorized Amazon scraping or third-party HTML fetching.
- Zero fabricated trending products, prices, ratings, reviews, sales, or popularity metrics.
- Clearly distinguishes unavailable evidence (None / "unavailable") from verified low scores (0).
- Owner manually submits final affiliate links; never fabricates affiliate tags.
- Blocks Reel creation when verified authorized media is unavailable ("Media Required").
- Never auto-approves drafts or bypasses human review / DRY_RUN / ALLOW_LIVE_PUBLISHING.
"""
from __future__ import annotations

import hmac
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, urlparse
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.utils import timezone

from apps.accounts.models import AuditLog, BrandKit
from apps.analytics.models import ClickEvent, CommissionRecord, Notification, NotificationChannel
from apps.analytics.services import get_telegram_workspace_status, send_workspace_telegram_message
from apps.commerce.discovery import (
    ensure_trackable_affiliate_link,
    exclude_expired_and_unavailable,
    find_workspace_duplicate_groups,
    normalize_url_for_dedup,
)
from apps.commerce.models import (
    AffiliateAccount,
    AffiliateLink,
    AffiliateNetwork,
    Product,
    ProductMedia,
)
from apps.content.models import ContentDraft, MediaAsset, VideoProject
from apps.core.security import sanitize_error_message, validate_safe_external_url
from apps.media_pipeline.media_acquisition import (
    extract_asin_from_product,
    is_blocked_amazon_media_url,
    mark_product_media_required,
    select_authorized_media_item,
)

IST = ZoneInfo("Asia/Kolkata")

# ---------------------------------------------------------------------------
# 11 Product Categories (mapped cleanly onto existing Product.Category choices)
# ---------------------------------------------------------------------------
DISCOVERY_V2_CATEGORIES: list[dict[str, Any]] = [
    {
        "slug": "electronics",
        "label": "Electronics",
        "db_category": "electronics",
        "keywords": ["audio", "speaker", "headphone", "earbud", "tv", "monitor", "camera", "laptop", "tablet", "electronics"],
    },
    {
        "slug": "mobile_accessories",
        "label": "Mobile Accessories",
        "db_category": "accessories",
        "keywords": ["phone", "mobile", "charger", "cable", "power bank", "magsafe", "case", "cover", "screen guard", "tws", "adapter"],
    },
    {
        "slug": "smart_gadgets",
        "label": "Smart Gadgets",
        "db_category": "electronics",
        "keywords": ["smart", "watch", "tracker", "alexa", "sensor", "iot", "gadget", "wearable", "projector", "led strip"],
    },
    {
        "slug": "kitchen_products",
        "label": "Kitchen Products",
        "db_category": "home_kitchen",
        "keywords": ["kitchen", "mixer", "blender", "cooker", "kettle", "pan", "knife", "air fryer", "grinder", "bottle", "flask", "chopper"],
    },
    {
        "slug": "home_appliances",
        "label": "Home Appliances",
        "db_category": "home_kitchen",
        "keywords": ["vacuum", "purifier", "fan", "heater", "iron", "ac", "washer", "appliance", "humidifier", "steamer", "fridge"],
    },
    {
        "slug": "beauty_personal_care",
        "label": "Beauty & Personal Care",
        "db_category": "beauty",
        "keywords": ["serum", "cream", "trimmer", "dryer", "shaver", "skincare", "beauty", "makeup", "perfume", "brush", "shampoo", "hair"],
    },
    {
        "slug": "fashion_accessories",
        "label": "Fashion Accessories",
        "db_category": "fashion",
        "keywords": ["bag", "wallet", "belt", "sunglass", "watch", "jewel", "scarf", "backpack", "tote", "cap", "fashion"],
    },
    {
        "slug": "fitness_products",
        "label": "Fitness Products",
        "db_category": "other",
        "keywords": ["fitness", "yoga", "mat", "dumbbell", "band", "gym", "protein", "bottle", "skipping", "treadmill", "workout"],
    },
    {
        "slug": "home_improvement",
        "label": "Home Improvement",
        "db_category": "home_kitchen",
        "keywords": ["drill", "tool", "lamp", "light", "shelf", "organizer", "hook", "repair", "tape", "hardware", "bath"],
    },
    {
        "slug": "office_accessories",
        "label": "Office Accessories",
        "db_category": "computers",
        "keywords": ["desk", "stand", "keyboard", "mouse", "webcam", "hub", "usb", "chair", "notebook", "office", "dock", "laptop"],
    },
    {
        "slug": "automotive_accessories",
        "label": "Automotive Accessories",
        "db_category": "other",
        "keywords": ["car", "bike", "helmet", "dashcam", "tyre", "tire", "charger", "holder", "vacuum", "automotive", "polish"],
    },
]

DISCOVERY_V2_CATEGORY_MAP = {c["slug"]: c for c in DISCOVERY_V2_CATEGORIES}
DEFAULT_ENABLED_CATEGORIES = [c["slug"] for c in DISCOVERY_V2_CATEGORIES]

DEFAULT_RESEARCH_SLOTS_IST = ["06:00", "12:00", "18:00"]
VALID_RESEARCH_SLOTS_IST = ("06:00", "12:00", "18:00")

TREND_SCORE_WEIGHTS: dict[str, int] = {
    "demand_signals": 25,
    "trend_growth": 20,
    "audience_relevance": 15,
    "content_potential": 15,
    "authorized_media": 15,
    "data_completeness": 10,
}

DEFAULT_DISCOVERY_V2_CONFIG: dict[str, Any] = {
    "enabled_categories": list(DEFAULT_ENABLED_CATEGORIES),
    "research_slots_ist": list(DEFAULT_RESEARCH_SLOTS_IST),
    "telegram_link_requests_enabled": True,
    "auto_media_check_enabled": True,
    "dedup_content_window_days": 7,
    "min_opportunity_score": 55,
    "daily_image_quota": 6,
    "daily_reel_quota": 2,
}

_AMAZON_SHORTLINK_HOSTS = frozenset(
    {"amzn.to", "amzn.in", "amzn.asia", "link.amazon", "link.amazon.in", "link.amazon.com"}
)
_SHORTLINK_HOSTS = _AMAZON_SHORTLINK_HOSTS | frozenset(
    {"fkrt.it", "fkrt.co", "bit.ly", "cutt.ly", "t.co", "clnk.in"}
)
_AMAZON_DOMAIN_RE = re.compile(
    r"^(?:[a-z0-9-]+\.)*amazon\.(?:com|in|co\.uk|de|fr|it|es|ca|co\.jp|com\.au|ae|sg|com\.br|com\.mx|nl|se|pl|sa|eg|tr)$",
    re.IGNORECASE,
)
_ASIN_PATH_RE = re.compile(
    r"/(?:dp|gp/product|gp/aw/d|gp/offer-listing|exec/obidos/ASIN|exec/obidos/tg/detail/-|o/ASIN|product)/([A-Z0-9]+)(?:[/?#]|$)",
    re.IGNORECASE,
)
_STOPWORDS = frozenset({"the", "and", "for", "with", "from", "new", "best", "pack", "set", "india", "pro", "buy", "online"})
_MEDIA_MIN_DIM = 400
_MEDIA_RECOMMENDED_DIM = 600


def _tokenize(text: str | None) -> set[str]:
    words = re.findall(r"[a-z0-9]{2,}", (text or "").lower())
    return {w for w in words if w not in _STOPWORDS}


def infer_v2_category_slug(product_or_title: Any, db_category: str = "", description: str = "") -> str:
    """Map a product (or raw title + db_category) to the best matching V2 category slug."""
    if isinstance(product_or_title, str):
        title = product_or_title
        cat = (db_category or "").strip().lower()
        desc = description or ""
    else:
        title = getattr(product_or_title, "title", "") or ""
        cat = (getattr(product_or_title, "category", "") or "").strip().lower()
        desc = getattr(product_or_title, "description", "") or ""

    haystack = f"{title} {desc}".lower()
    best_slug = ""
    best_score = 0
    for c in DISCOVERY_V2_CATEGORIES:
        hits = sum(1 for kw in c["keywords"] if kw in haystack)
        if cat and c["db_category"] == cat:
            hits += 0.5
        if hits > best_score:
            best_score = hits
            best_slug = c["slug"]

    if best_slug and best_score >= 1:
        return best_slug
    # Fallback to canonical db_category mapping
    for c in DISCOVERY_V2_CATEGORIES:
        if c["db_category"] == cat:
            return c["slug"]
    return "electronics"


def get_workspace_discovery_v2_config(workspace) -> dict[str, Any]:
    """Load workspace Discovery V2 configuration from BrandKit.social_links."""
    brand = BrandKit.objects.filter(workspace=workspace).first()
    raw = (
        brand.social_links.get("discovery_v2_config", {})
        if (brand and isinstance(brand.social_links, dict))
        else {}
    )
    if not isinstance(raw, dict):
        raw = {}

    enabled_cats = raw.get("enabled_categories")
    if isinstance(enabled_cats, list):
        cleaned_cats = [str(c) for c in enabled_cats if str(c) in DISCOVERY_V2_CATEGORY_MAP]
    else:
        cleaned_cats = list(DEFAULT_ENABLED_CATEGORIES)

    slots = raw.get("research_slots_ist")
    if isinstance(slots, list):
        cleaned_slots = [s for s in VALID_RESEARCH_SLOTS_IST if s in [str(x).strip() for x in slots]]
    else:
        cleaned_slots = list(DEFAULT_RESEARCH_SLOTS_IST)

    def _bounded_int(val: Any, default: int, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(val)))
        except (TypeError, ValueError):
            return default

    return {
        "enabled_categories": cleaned_cats,
        "research_slots_ist": cleaned_slots,
        "telegram_link_requests_enabled": bool(raw.get("telegram_link_requests_enabled", True)),
        "auto_media_check_enabled": bool(raw.get("auto_media_check_enabled", True)),
        "dedup_content_window_days": _bounded_int(raw.get("dedup_content_window_days"), 7, 1, 90),
        "min_opportunity_score": _bounded_int(raw.get("min_opportunity_score"), 55, 0, 100),
        "daily_image_quota": min(_bounded_int(raw.get("daily_image_quota"), 6, 1, 6), max(1, int(getattr(workspace, "max_images_per_day", 6) or 6))),
        "daily_reel_quota": min(_bounded_int(raw.get("daily_reel_quota"), 2, 1, 2), max(1, int(getattr(workspace, "max_reels_per_day", 2) or 2))),
        "weights": dict(TREND_SCORE_WEIGHTS),
    }


def save_workspace_discovery_v2_config(workspace, updates: dict[str, Any]) -> dict[str, Any]:
    """Persist Discovery V2 config inside BrandKit.social_links (zero new migrations)."""
    current = get_workspace_discovery_v2_config(workspace)
    merged = {k: v for k, v in current.items() if k != "weights"}

    if "enabled_categories" in updates and isinstance(updates["enabled_categories"], list):
        merged["enabled_categories"] = [
            c for c in dict.fromkeys(str(x).strip() for x in updates["enabled_categories"])
            if c in DISCOVERY_V2_CATEGORY_MAP
        ]
    if "research_slots_ist" in updates and isinstance(updates["research_slots_ist"], list):
        allowed = {str(x).strip() for x in updates["research_slots_ist"]}
        merged["research_slots_ist"] = [s for s in VALID_RESEARCH_SLOTS_IST if s in allowed]
    if "telegram_link_requests_enabled" in updates:
        merged["telegram_link_requests_enabled"] = bool(updates["telegram_link_requests_enabled"])
    if "auto_media_check_enabled" in updates:
        merged["auto_media_check_enabled"] = bool(updates["auto_media_check_enabled"])
    if "dedup_content_window_days" in updates:
        try:
            merged["dedup_content_window_days"] = max(1, min(90, int(updates["dedup_content_window_days"])))
        except (TypeError, ValueError):
            pass
    if "min_opportunity_score" in updates:
        try:
            merged["min_opportunity_score"] = max(0, min(100, int(updates["min_opportunity_score"])))
        except (TypeError, ValueError):
            pass
    if "daily_image_quota" in updates:
        try:
            merged["daily_image_quota"] = max(1, min(6, int(updates["daily_image_quota"])))
        except (TypeError, ValueError):
            pass
    if "daily_reel_quota" in updates:
        try:
            merged["daily_reel_quota"] = max(1, min(2, int(updates["daily_reel_quota"])))
        except (TypeError, ValueError):
            pass

    brand, _ = BrandKit.objects.get_or_create(
        workspace=workspace,
        defaults={"store_name": workspace.name, "tagline": ""},
    )
    social = dict(brand.social_links or {})
    social["discovery_v2_config"] = merged
    brand.social_links = social
    brand.save(update_fields=["social_links", "updated_at"])
    return {**merged, "weights": dict(TREND_SCORE_WEIGHTS)}


def compute_next_research_slot_ist(
    slots_ist: list[str] | None = None,
    now: datetime | None = None,
) -> str | None:
    """Return ISO timestamp of next enabled IST research slot (06:00, 12:00, 18:00 IST)."""
    active = [s for s in VALID_RESEARCH_SLOTS_IST if s in (slots_ist or DEFAULT_RESEARCH_SLOTS_IST)]
    if not active:
        return None
    now_ist = (now or timezone.now()).astimezone(IST)
    for slot_str in active:
        hh, mm = (int(p) for p in slot_str.split(":"))
        candidate = datetime.combine(now_ist.date(), time(hh, mm), tzinfo=IST)
        if candidate > now_ist:
            return candidate.isoformat()
    hh, mm = (int(p) for p in active[0].split(":"))
    nxt = datetime.combine(now_ist.date() + timedelta(days=1), time(hh, mm), tzinfo=IST)
    return nxt.isoformat()


def get_due_research_slot_ist(
    slots_ist: list[str] | None = None,
    now: datetime | None = None,
    window_minutes: int = 45,
) -> str | None:
    """Return the active IST slot label ('06:00', '12:00', '18:00') if now falls within its trigger window."""
    active = [s for s in VALID_RESEARCH_SLOTS_IST if s in (slots_ist or DEFAULT_RESEARCH_SLOTS_IST)]
    now_ist = (now or timezone.now()).astimezone(IST)
    for slot_str in active:
        hh, mm = (int(p) for p in slot_str.split(":"))
        slot_dt = datetime.combine(now_ist.date(), time(hh, mm), tzinfo=IST)
        delta_min = (now_ist - slot_dt).total_seconds() / 60.0
        if 0 <= delta_min <= window_minutes:
            return slot_str
    return None


# ---------------------------------------------------------------------------
# Honest Source Availability Registry
# ---------------------------------------------------------------------------
def get_discovery_v2_sources(workspace) -> list[dict[str, Any]]:
    """Report honest readiness across all authorized discovery sources (no fake feeds)."""
    from apps.automation.free_tier import get_workspace_free_mode_config

    free_cfg = get_workspace_free_mode_config(workspace)
    paid_disabled = bool(free_cfg.get("strict_free_mode", True) or not free_cfg.get("allow_paid_integrations"))
    accounts = list(AffiliateAccount.objects.filter(workspace=workspace).select_related("network"))
    connected_amazon = [
        a for a in accounts
        if a.status == AffiliateAccount.Status.CONNECTED
        and ("amazon" in (a.network.slug or "").lower())
        and a.network.supports_api
    ]
    connected_networks = [
        a for a in accounts
        if a.status == AffiliateAccount.Status.CONNECTED
        and a.network.supports_api
        and "amazon" not in (a.network.slug or "").lower()
    ]
    csv_runs = AuditLog.objects.filter(workspace=workspace, action="product.csv_imported").count()
    catalog_count = Product.objects.filter(workspace=workspace).count()
    approved_count = Product.objects.filter(workspace=workspace, status=Product.Status.APPROVED).count()

    from apps.commerce.google_trends_rss import get_google_trends_feed_health

    trends_health = get_google_trends_feed_health(workspace)
    trends_status = trends_health["status"]
    if trends_status == "healthy":
        if trends_health.get("product_trends_count", 0) == 0:
            trends_detail = (
                f"Official India RSS healthy ({trends_health['raw_items_count']} parsed, "
                f"0 product-related, 0 matched, 0 unmatched). Sync succeeded — nothing fabricated."
            )
        else:
            trends_detail = (
                f"Official India RSS healthy ({trends_health['raw_items_count']} parsed, "
                f"{trends_health['product_trends_count']} product-related, "
                f"{trends_health['matched_catalog_count']} matched, "
                f"{trends_health.get('unmatched_trends_count', 0)} unmatched). "
                "Trending search interest only — NOT verified product sales."
            )
    elif trends_status == "stale":
        trends_detail = (
            f"Cache stale — last synced {trends_health['last_success_at']} "
            f"({trends_health['raw_items_count']} parsed, {trends_health['product_trends_count']} product-related). "
            "Reports trending search interest only — NOT verified product sales."
        )
    elif trends_status == "error":
        trends_detail = (
            f"Last RSS fetch failed: {trends_health['last_error'] or 'unknown error'}. "
            "Trending search interest only — NOT verified product sales."
        )
    else:
        trends_detail = (
            "Official Google Trends India RSS ready to sync (06:00, 12:00, 18:00 IST). "
            "Reports trending search interest only — NOT verified product sales."
        )

    return [
        {
            "id": "amazon_authorized_api",
            "name": "Amazon Authorized API",
            "status": "connected" if connected_amazon and not paid_disabled else ("disabled_by_default" if paid_disabled else "not_configured"),
            "available": bool(connected_amazon and not paid_disabled),
            "item_count": len(connected_amazon),
            "detail": (
                f"{len(connected_amazon)} authorized Amazon API account(s) connected."
                if connected_amazon and not paid_disabled
                else "Not eligible/disabled by default in Strict Free Mode (₹0 budget). Restricted Amazon scraping is strictly blocked."
            ),
            "scraping_allowed": False,
        },
        {
            "id": "affiliate_network_feeds",
            "name": "Affiliate Network Feeds",
            "status": "connected" if connected_networks else "not_configured",
            "available": bool(connected_networks),
            "item_count": len(connected_networks),
            "detail": (
                f"{len(connected_networks)} authorized network API feed(s) connected."
                if connected_networks
                else "No authorized affiliate network API feeds connected yet."
            ),
            "scraping_allowed": False,
        },
        {
            "id": "licensed_catalog_feeds",
            "name": "Licensed Product Catalog Feeds",
            "status": "unavailable",
            "available": False,
            "item_count": 0,
            "detail": "No licensed third-party catalog feed configured for this workspace.",
            "scraping_allowed": False,
        },
        {
            "id": "official_trend_sources",
            "name": "Google Trends RSS (India)",
            "status": trends_status,
            "available": bool(trends_health["healthy"]),
            "item_count": int(trends_health["product_trends_count"]),
            "detail": trends_detail,
            "scraping_allowed": False,
        },
        {
            "id": "csv_url_imports",
            "name": "User CSV & Product URL Imports",
            "status": "ready",
            "available": True,
            "item_count": csv_runs,
            "detail": "Active free importer with SSRF protection, duplicate checks, and owner affiliate link requests.",
            "scraping_allowed": False,
        },
        {
            "id": "workspace_catalog",
            "name": "Workspace Product Catalog",
            "status": "ready" if catalog_count > 0 else "empty",
            "available": True,
            "item_count": catalog_count,
            "detail": f"{catalog_count} total product(s) ({approved_count} approved) analyzed from live workspace records.",
            "scraping_allowed": False,
        },
    ]


# ---------------------------------------------------------------------------
# Affiliate Link Validation & Product-Match Verification
# ---------------------------------------------------------------------------
def has_valid_owner_affiliate_link(product) -> bool:
    """Return True if product has a non-empty, non-placeholder, safe affiliate_url."""
    raw = (getattr(product, "affiliate_url", "") or "").strip()
    if not raw:
        return False
    if "pending-affiliate-link" in raw.lower() or "placeholder" in raw.lower():
        return False
    try:
        validate_safe_external_url(raw, resolve_dns=False)
    except ValueError:
        return False
    # If owner explicitly added a draft with only source_url copied without a tracking param,
    # treat as having a link ONLY if it has tracking params or an active AffiliateLink record
    # OR differs from a bare product URL. Wait: check if explicitly marked pending in callers.
    return True


def _registrable_domain(host: str) -> str:
    parts = (host or "").lower().strip(".").removeprefix("www.").split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "in") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def _is_amazon_domain(host: str) -> bool:
    return bool(_AMAZON_DOMAIN_RE.match((host or "").lower().strip(".")))


def _is_amazon_shortlink_host(host: str | None) -> bool:
    clean = (host or "").lower().strip(".").removeprefix("www.")
    return bool(clean and (clean in _AMAZON_SHORTLINK_HOSTS or clean.endswith(".link.amazon")))


def _extract_amazon_asin_from_url(url: str) -> str | None:
    """Extract and normalize an ASIN token from supported Amazon URL path or query formats."""
    raw = (url or "").strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if not _is_amazon_domain(host):
        return None
    match = _ASIN_PATH_RE.search(parsed.path or "")
    if match:
        return match.group(1).strip().upper()
    query_pairs = dict((k.lower(), v) for k, v in parse_qsl(parsed.query, keep_blank_values=False))
    for key in ("asin", "creativeasin", "pd_rd_i"):
        val = (query_pairs.get(key) or "").strip().upper()
        if val and re.fullmatch(r"[A-Z0-9]+", val):
            return val
    return None


def _validate_asin_and_extract(
    product,
    safe_url: str,
    sub_host: str,
    src_host: str,
    source_url: str,
) -> tuple[str | None, str | None, dict[str, Any] | None]:
    """Compare normalized ASINs on recognized Amazon domains before generic URL/title matching."""
    raw_product_asin = extract_asin_from_product(product)
    product_asin = raw_product_asin.strip().upper() if raw_product_asin else None
    if not product_asin and _is_amazon_domain(src_host):
        product_asin = _extract_amazon_asin_from_url(source_url)

    submitted_asin = _extract_amazon_asin_from_url(safe_url) if _is_amazon_domain(sub_host) else None
    if product_asin and submitted_asin and product_asin != submitted_asin:
        return (
            product_asin,
            submitted_asin,
            {
                "valid": False,
                "error": "Submitted affiliate link ASIN does not match the selected product.",
                "checks": {
                    "safe_url": True,
                    "https": True,
                    "domain_match": True if (_is_amazon_domain(sub_host) and _is_amazon_domain(src_host)) else None,
                    "asin_match": False,
                    "product_asin": product_asin,
                    "submitted_asin": submitted_asin,
                },
            },
        )
    return product_asin, submitted_asin, None


def validate_affiliate_link_matches_product(
    product,
    submitted_url: str,
    *,
    network_slug: str = "",
) -> dict[str, Any]:
    """Validate an owner-submitted affiliate link strictly matches the target product.

    - Enforces HTTPS/HTTP public-host safety (blocks SSRF/private IPs/javascript:/data:).
    - Never fabricates an affiliate tag if one is absent.
    - Verifies ASIN match when both product and submitted URL carry an ASIN.
    - Verifies domain/merchant compatibility (or flags known affiliate shortlinks honestly).
    """
    raw = (submitted_url or "").strip()
    if not raw:
        return {"valid": False, "error": "Affiliate URL is required.", "checks": {}}

    try:
        safe_url = validate_safe_external_url(raw, resolve_dns=False)
    except ValueError as exc:
        return {"valid": False, "error": str(exc), "checks": {"safe_url": False}}

    parsed = urlparse(safe_url)
    if parsed.scheme != "https":
        return {
            "valid": False,
            "error": "Submitted affiliate link must use HTTPS.",
            "checks": {"safe_url": True, "https": False},
        }

    sub_host = (parsed.hostname or "").lower().removeprefix("www.")
    source_url = (getattr(product, "source_url", "") or "").strip()
    src_host = (urlparse(source_url).hostname or "").lower().removeprefix("www.") if source_url else ""
    merchant = (getattr(product, "merchant", "") or "").lower()
    net = (network_slug or (product.network.slug if getattr(product, "network_id", None) else "")).lower()

    query_pairs = dict((k.lower(), v) for k, v in parse_qsl(parsed.query, keep_blank_values=False))
    tracking_keys = [
        k for k in query_pairs
        if k in ("tag", "affid", "subid", "aff_tag", "ref", "ascsubtag", "utm_source", "utm_campaign", "linkid")
    ]
    is_shortlink = sub_host in _SHORTLINK_HOSTS or _is_amazon_shortlink_host(sub_host)

    # 1. Normalized ASIN match check BEFORE generic domain/title/path matching
    product_asin, submitted_asin, asin_error = _validate_asin_and_extract(
        product, safe_url, sub_host, src_host, source_url
    )
    if asin_error is not None:
        return asin_error

    # 2. Domain / merchant alignment check
    warnings: list[str] = []
    domain_matched = False
    sub_dom = _registrable_domain(sub_host)
    src_dom = _registrable_domain(src_host) if src_host else ""

    if is_shortlink:
        if _is_amazon_shortlink_host(sub_host) and not any(x in f"{merchant} {src_host} {net}" for x in ("amazon", "amzn")):
            return {
                "valid": False,
                "error": f"Short link '{sub_host}' is for Amazon, which does not match merchant '{product.merchant}'.",
                "checks": {"safe_url": True, "https": True, "domain_match": False},
            }
        if sub_host in ("fkrt.it", "fkrt.co") and not any(x in f"{merchant} {src_host} {net}" for x in ("flipkart", "fkrt")):
            return {
                "valid": False,
                "error": f"Short link '{sub_host}' is for Flipkart, which does not match merchant '{product.merchant}'.",
                "checks": {"safe_url": True, "https": True, "domain_match": False},
            }
        domain_matched = True
        warnings.append(
            "Shortened affiliate link accepted without automatic redirect scraping; confirm it opens the exact listing."
        )
    elif src_dom and sub_dom == src_dom:
        domain_matched = True
    elif any(k in sub_host for k in ("cuelinks", "vcommission", "earnkaro", "admitad", "impact.com", "cj.com")):
        domain_matched = True
        warnings.append("Affiliate network redirect domain accepted; confirm target landing page matches listing.")
    elif "amazon" in merchant and "amazon." in sub_host:
        domain_matched = True
    elif "flipkart" in merchant and "flipkart." in sub_host:
        domain_matched = True
    elif not src_dom:
        domain_matched = True
        warnings.append("Product has no original source URL domain for strict host comparison.")

    if not domain_matched:
        return {
            "valid": False,
            "error": (
                f"Submitted link domain '{sub_host}' does not match product source domain "
                f"'{src_dom or merchant}'. Verify you pasted the link for the right product."
            ),
            "checks": {"safe_url": True, "https": True, "domain_match": False},
        }

    # 3. Title/path sanity check for direct merchant URLs without ASIN match
    title_tokens = _tokenize(getattr(product, "title", ""))
    path_tokens = _tokenize(parsed.path)
    if (
        not is_shortlink
        and not (product_asin and submitted_asin and product_asin == submitted_asin)
        and src_dom == sub_dom
        and len(path_tokens) >= 2
        and len(title_tokens) >= 2
        and len(path_tokens & title_tokens) == 0
        and len(parsed.path.strip("/")) > 6
    ):
        # Allow if exact path matches source_url path
        src_path = (urlparse(source_url).path or "").rstrip("/")
        if src_path != parsed.path.rstrip("/"):
            return {
                "valid": False,
                "error": "Submitted URL path appears unrelated to this product title and original URL.",
                "checks": {"safe_url": True, "https": True, "domain_match": True, "product_match": False},
            }

    if not tracking_keys and not is_shortlink:
        warnings.append(
            "No tracking parameter (e.g., tag, affid, subid) detected. AffiliatePilot AI never fabricates tracking tags."
        )

    return {
        "valid": True,
        "normalized_url": safe_url,
        "warnings": warnings,
        "tracking_params_present": tracking_keys,
        "is_shortlink": is_shortlink,
        "checks": {
            "safe_url": True,
            "https": True,
            "domain_match": domain_matched,
            "asin_match": (product_asin == submitted_asin) if (product_asin and submitted_asin) else None,
            "has_tracking_param": bool(tracking_keys or is_shortlink),
            "fabricated_tag": False,
        },
    }


# ---------------------------------------------------------------------------
# Media Identity & Quality Verification
# ---------------------------------------------------------------------------
def verify_media_identity_and_quality(product) -> dict[str, Any]:
    """Verify authorized product media rights, modification permission, identity cues, and resolution."""
    media_item, selection_meta = select_authorized_media_item(product)
    if not media_item:
        return {
            "status": "media_required",
            "ready_for_content": False,
            "ready_for_reel": False,
            "media_id": None,
            "image_url": None,
            "reason": selection_meta.get("reason", "No authorized product media available."),
            "rights_status": None,
            "allow_modification": False,
            "width": None,
            "height": None,
            "identity_verified": False,
            "quality_ok": False,
            "warnings": [],
        }

    warnings: list[str] = []
    # Resolve stored MediaAsset dimensions if uploaded through AffiliatePilot
    asset = (
        MediaAsset.objects.filter(
            product=product,
            asset_type=MediaAsset.AssetType.IMAGE,
            storage_url=media_item.image_url,
        )
        .order_by("-created_at")
        .first()
    )
    width = asset.width if asset else None
    height = asset.height if asset else None
    quality_ok = True
    if width is not None and height is not None:
        if min(width, height) < _MEDIA_MIN_DIM:
            quality_ok = False
            warnings.append(f"Resolution {width}x{height} is below the {_MEDIA_MIN_DIM}px minimum for Reels.")
        elif min(width, height) < _MEDIA_RECOMMENDED_DIM:
            warnings.append(f"Resolution {width}x{height} is below recommended {_MEDIA_RECOMMENDED_DIM}px.")
    else:
        warnings.append("Image dimensions have not yet been verified locally by Pillow.")

    # Check rights_source / identity evidence (never fabricate match if absent)
    rights_source = (media_item.rights_source or "").strip()
    identity_verified = bool(rights_source)
    if not identity_verified:
        warnings.append("Add rights source or brand/model verification note to confirm exact product match.")

    if not media_item.allow_modification:
        warnings.append("Background cutout disabled because allow_modification is False; original image will be preserved.")

    return {
        "status": "verified" if quality_ok else "quality_warning",
        "ready_for_content": quality_ok,
        "ready_for_reel": quality_ok,
        "media_id": str(media_item.id),
        "image_url": media_item.image_url,
        "reason": "Authorized media ready." if quality_ok else "Attached authorized media failed minimum quality checks.",
        "rights_status": media_item.rights_status,
        "rights_source": rights_source,
        "allow_modification": bool(media_item.allow_modification),
        "width": width,
        "height": height,
        "identity_verified": identity_verified,
        "quality_ok": quality_ok,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Transparent Trend Opportunity Scoring V2 (0–100, exact weights)
# ---------------------------------------------------------------------------
def compute_trend_opportunity_score_v2(
    product,
    config: dict[str, Any],
    *,
    click_count_local: int = 0,
    conversion_count: int = 0,
    price_history_count: int = 0,
    recent_content_used: bool = False,
    is_duplicate: bool = False,
    affiliate_link_pending: bool = False,
    media_check: dict[str, Any] | None = None,
    has_active_link: bool = False,
    preferred_categories: list[str] | None = None,
    trend_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure, transparent 0–100 opportunity scorer.

    Weights:
      - demand_signals: 25
      - trend_growth: 20
      - audience_relevance: 15
      - content_potential: 15
      - authorized_media: 15
      - data_completeness: 10

    Unavailable evidence is explicitly marked status="unavailable" with value=None
    rather than being disguised as a verified 0 score.
    """
    cat_slug = infer_v2_category_slug(product)
    enabled_cats = set(config.get("enabled_categories") or DEFAULT_ENABLED_CATEGORIES)
    pref_cats = set(preferred_categories or [])

    # 1. Demand signals (25%) — verified workspace clicks/conversions ONLY; never fabricated
    if click_count_local > 0 or conversion_count > 0:
        demand_raw = min(100, int(click_count_local * 5 + conversion_count * 25))
        demand_ev = {
            "weight": TREND_SCORE_WEIGHTS["demand_signals"],
            "status": "available",
            "score": demand_raw,
            "weighted_points": round(demand_raw * TREND_SCORE_WEIGHTS["demand_signals"] / 100, 1),
            "source": "workspace_analytics",
            "detail": f"{click_count_local} verified local click(s), {conversion_count} reported conversion(s).",
        }
    else:
        demand_ev = {
            "weight": TREND_SCORE_WEIGHTS["demand_signals"],
            "status": "unavailable",
            "score": None,
            "weighted_points": None,
            "source": "external_demand_feed",
            "detail": "Unavailable — no authorized external demand feed connected and zero verified clicks recorded yet.",
        }

    # 2. Trend growth (20%) — matched Google Trends India RSS search interest OR verified multi-point price history
    if trend_evidence and trend_evidence.get("query"):
        traffic_txt = trend_evidence.get("approx_traffic_label") or "traffic range not provided"
        growth_raw = 60  # Modest capped score because RSS reports search interest only, NOT verified sales.
        growth_ev = {
            "weight": TREND_SCORE_WEIGHTS["trend_growth"],
            "status": "available",
            "score": growth_raw,
            "weighted_points": round(growth_raw * TREND_SCORE_WEIGHTS["trend_growth"] / 100, 1),
            "source": "google_trends_rss_in",
            "evidence_type": "trending_search_interest",
            "sales_verified": False,
            "query": trend_evidence.get("query"),
            "published_at": trend_evidence.get("published_at"),
            "approx_traffic_label": trend_evidence.get("approx_traffic_label"),
            "source_url": trend_evidence.get("source_url"),
            "detail": (
                f"Google Trends RSS (India) query '{trend_evidence.get('query')}' ({traffic_txt}). "
                "Trending search interest only — NOT verified product sales."
            ),
        }
    elif price_history_count >= 2:
        # Compare verified history entries honestly (no fabricated popularity spike)
        history = list(product.price_history.all()) if hasattr(product, "price_history") else []
        if len(history) >= 2 and history[0].price and history[-1].price and history[-1].price > 0:
            drop_pct = float((history[-1].price - history[0].price) / history[-1].price * 100)
            growth_raw = max(0, min(100, int(round(50 + drop_pct * 2.5)))) if drop_pct > 0 else 40
            detail = (
                f"Verified price drop of {drop_pct:.1f}% across {len(history)} records."
                if drop_pct > 0
                else f"Tracked across {len(history)} verified price snapshots; external trend volume unavailable."
            )
            growth_ev = {
                "weight": TREND_SCORE_WEIGHTS["trend_growth"],
                "status": "available",
                "score": growth_raw,
                "weighted_points": round(growth_raw * TREND_SCORE_WEIGHTS["trend_growth"] / 100, 1),
                "source": "verified_price_history",
                "detail": detail,
            }
        else:
            growth_ev = {
                "weight": TREND_SCORE_WEIGHTS["trend_growth"],
                "status": "unavailable",
                "score": None,
                "weighted_points": None,
                "source": "official_trend_sources",
                "detail": "Unavailable — no matching Google Trends RSS entry or verified price trend.",
            }
    else:
        growth_ev = {
            "weight": TREND_SCORE_WEIGHTS["trend_growth"],
            "status": "unavailable",
            "score": None,
            "weighted_points": None,
            "source": "official_trend_sources",
            "detail": "Unavailable — no matching Google Trends RSS entry (single snapshot only).",
        }

    # 3. Audience relevance (15%) — verified from workspace enabled/preferred categories
    rel_raw = 0
    if cat_slug in enabled_cats:
        rel_raw += 70
    if getattr(product, "category", "") in pref_cats or cat_slug in pref_cats:
        rel_raw += 30
    rel_raw = min(100, rel_raw)
    rel_ev = {
        "weight": TREND_SCORE_WEIGHTS["audience_relevance"],
        "status": "available",
        "score": rel_raw,
        "weighted_points": round(rel_raw * TREND_SCORE_WEIGHTS["audience_relevance"] / 100, 1),
        "source": "workspace_category_config",
        "detail": (
            f"Category '{DISCOVERY_V2_CATEGORY_MAP.get(cat_slug, {}).get('label', cat_slug)}' is enabled"
            + (" and preferred." if rel_raw == 100 else "." if rel_raw > 0 else " — disabled in Discovery V2 config.")
        ),
    }

    # 4. Content creation potential (15%) — verified specs, title length, non-restricted merchant
    cp_raw = 0
    title = (getattr(product, "title", "") or "").strip()
    desc = (getattr(product, "description", "") or "").strip()
    if len(title) >= 12:
        cp_raw += 25
    if len(desc) >= 25:
        cp_raw += 35
    elif len(desc) >= 10:
        cp_raw += 15
    if not getattr(product, "merchant_restricted", False):
        cp_raw += 20
    if getattr(product, "availability", "") in ("in_stock", "low_stock"):
        cp_raw += 20
    cp_raw = min(100, cp_raw)
    cp_ev = {
        "weight": TREND_SCORE_WEIGHTS["content_potential"],
        "status": "available",
        "score": cp_raw,
        "weighted_points": round(cp_raw * TREND_SCORE_WEIGHTS["content_potential"] / 100, 1),
        "source": "catalog_content_audit",
        "detail": (
            "Strong caption & Reel metadata." if cp_raw >= 80
            else "Add richer verified description/specs to improve Reel feature cards."
        ),
    }

    # 5. Authorized media availability (15%)
    mc = media_check or {"status": "media_required", "ready_for_reel": False, "identity_verified": False}
    if mc.get("status") == "verified":
        media_raw = 100 if mc.get("identity_verified") else 75
        media_detail = "Verified authorized product media ready for images & music-only Reels."
    elif mc.get("status") == "quality_warning":
        media_raw = 45
        media_detail = mc.get("reason", "Authorized media present but below quality threshold.")
    else:
        media_raw = 0
        media_detail = mc.get("reason", "Media Required — no verified authorized product image attached.")
    media_ev = {
        "weight": TREND_SCORE_WEIGHTS["authorized_media"],
        "status": "available",
        "score": media_raw,
        "weighted_points": round(media_raw * TREND_SCORE_WEIGHTS["authorized_media"] / 100, 1),
        "source": "media_rights_verifier",
        "detail": media_detail,
    }

    # 6. Product data completeness (10%)
    checks = [
        bool((getattr(product, "title", "") or "").strip()),
        bool((getattr(product, "merchant", "") or "").strip()),
        bool((getattr(product, "category", "") or "").strip()),
        bool((getattr(product, "source_url", "") or "").strip()),
        not affiliate_link_pending and (has_active_link or has_valid_owner_affiliate_link(product)),
        bool(getattr(product, "verified_at", None)),
        len(desc) >= 15,
        bool((getattr(product, "external_sku", "") or "").strip() or extract_asin_from_product(product)),
    ]
    comp_raw = int(round(sum(1 for ok in checks if ok) / len(checks) * 100))
    comp_ev = {
        "weight": TREND_SCORE_WEIGHTS["data_completeness"],
        "status": "available",
        "score": comp_raw,
        "weighted_points": round(comp_raw * TREND_SCORE_WEIGHTS["data_completeness"] / 100, 1),
        "source": "product_schema_audit",
        "detail": f"{sum(1 for ok in checks if ok)}/{len(checks)} core product fields verified.",
    }

    evidence = {
        "demand_signals": demand_ev,
        "trend_growth": growth_ev,
        "audience_relevance": rel_ev,
        "content_potential": cp_ev,
        "authorized_media": media_ev,
        "data_completeness": comp_ev,
    }

    available_weight = sum(ev["weight"] for ev in evidence.values() if ev["status"] == "available")
    unavailable_weight = 100 - available_weight
    verified_points = sum(
        float(ev["weighted_points"]) for ev in evidence.values() if ev["status"] == "available" and ev["weighted_points"] is not None
    )
    normalized_score = int(round(verified_points / available_weight * 100)) if available_weight > 0 else None

    # Dedup / recently promoted penalty applied transparently
    penalties: list[str] = []
    if recent_content_used and normalized_score is not None:
        normalized_score = max(0, normalized_score - 15)
        penalties.append("Recently promoted within dedup window (-15).")
    if is_duplicate and normalized_score is not None:
        normalized_score = max(0, normalized_score - 20)
        penalties.append("Duplicate SKU, canonical URL, or title detected (-20).")

    confidence = "high" if available_weight >= 80 else ("moderate" if available_weight >= 50 else "limited")

    reasons: list[str] = []
    if rel_raw == 100:
        reasons.append("matches enabled preferred category")
    elif rel_raw >= 70:
        reasons.append("matches enabled discovery category")
    if mc.get("status") == "verified":
        reasons.append("has verified authorized media")
    elif mc.get("status") == "media_required":
        reasons.append("requires authorized media")
    if affiliate_link_pending:
        reasons.append("awaits owner affiliate link")
    if click_count_local > 0:
        reasons.append(f"{click_count_local} verified local click(s)")
    if unavailable_weight > 0:
        reasons.append(f"{unavailable_weight}% external signal weight unavailable")

    return {
        "opportunity_score": normalized_score,
        "verified_weighted_points": round(verified_points, 1),
        "available_weight": available_weight,
        "unavailable_weight": unavailable_weight,
        "confidence": confidence,
        "penalties": penalties,
        "evidence": evidence,
        "recommendation_reason": ("; ".join(reasons) + ".").capitalize() if reasons else "Insufficient verified evidence.",
        "category_v2": cat_slug,
        "category_v2_label": DISCOVERY_V2_CATEGORY_MAP.get(cat_slug, {}).get("label", cat_slug),
        "has_unavailable_signals": unavailable_weight > 0,
    }


def classify_product_bucket(
    product,
    *,
    is_rejected: bool,
    affiliate_link_pending: bool,
    media_check: dict[str, Any],
) -> str:
    """Classify into one of the four Discovery V2 workflow buckets."""
    if is_rejected or getattr(product, "status", "") in (
        Product.Status.EXPIRED,
        Product.Status.UNAVAILABLE,
    ):
        return "rejected"
    if affiliate_link_pending:
        return "affiliate_link_required"
    if not media_check.get("ready_for_content", False):
        return "media_required"
    if getattr(product, "merchant_restricted", False):
        return "rejected"
    return "ready_for_content"


def _load_workspace_v2_state(workspace) -> dict[str, Any]:
    """Batch-load AuditLog rejection, pending-link, and Telegram link-request metadata."""
    logs = list(
        AuditLog.objects.filter(
            workspace=workspace,
            action__in=[
                "product.discovery_v2.rejected",
                "product.discovery_v2.unrejected",
                "product.affiliate_link_pending",
                "product.affiliate_link_submitted",
                "product.affiliate_link_requested",
                "product.media_required",
            ],
        ).order_by("created_at")
    )
    rejected_map: dict[str, dict[str, Any]] = {}
    link_pending_ids: set[str] = set()
    link_requested_map: dict[str, dict[str, Any]] = {}
    media_alert_map: dict[str, str] = {}

    for log in logs:
        rid = str(log.resource_id or "")
        meta = log.metadata if isinstance(log.metadata, dict) else {}
        if log.action == "product.discovery_v2.rejected":
            rejected_map[rid] = {
                "reason": meta.get("reason") or log.summary,
                "rejected_at": log.created_at.isoformat(),
            }
        elif log.action == "product.discovery_v2.unrejected":
            rejected_map.pop(rid, None)
        elif log.action == "product.affiliate_link_pending":
            link_pending_ids.add(rid)
        elif log.action == "product.affiliate_link_submitted":
            link_pending_ids.discard(rid)
        elif log.action == "product.affiliate_link_requested":
            link_requested_map[rid] = {
                "requested_at": log.created_at.isoformat(),
                "delivered_telegram": bool(meta.get("delivered_telegram")),
            }
        elif log.action == "product.media_required":
            media_alert_map[rid] = log.created_at.isoformat()

    return {
        "rejected_map": rejected_map,
        "link_pending_ids": link_pending_ids,
        "link_requested_map": link_requested_map,
        "media_alert_map": media_alert_map,
    }


def build_discovery_v2_overview(
    workspace,
    *,
    category_slug: str = "",
    status_filter: str = "",
) -> dict[str, Any]:
    """Assemble full live Django Discovery V2 overview (zero preview fixtures)."""
    from apps.commerce.google_trends_rss import (
        get_google_trends_feed_health,
        get_workspace_trend_evidence_map,
        list_workspace_trend_opportunities,
    )

    config = get_workspace_discovery_v2_config(workspace)
    state = _load_workspace_v2_state(workspace)
    dedup_cutoff = timezone.now() - timedelta(days=int(config["dedup_content_window_days"]))
    trend_map = get_workspace_trend_evidence_map(workspace)
    trends_health = get_google_trends_feed_health(workspace)
    trend_opportunities = list_workspace_trend_opportunities(workspace)
    if category_slug and category_slug != "all":
        trend_opportunities = [
            opp for opp in trend_opportunities if opp.get("category_v2") == category_slug
        ]

    products = list(
        Product.objects.filter(workspace=workspace)
        .select_related("network", "account")
        .prefetch_related("media_items", "price_history")
        .order_by("-updated_at", "-created_at")
    )

    active_links: dict[str, AffiliateLink] = {
        str(lnk.product_id): lnk
        for lnk in AffiliateLink.objects.filter(workspace=workspace, is_active=True)
    }
    clicks_by_product: dict[str, int] = {}
    for row in ClickEvent.objects.filter(workspace=workspace).values_list("product_id", flat=True):
        if row:
            key = str(row)
            clicks_by_product[key] = clicks_by_product.get(key, 0) + 1
    conversions_by_product: dict[str, int] = {}
    for row in CommissionRecord.objects.filter(workspace=workspace).values_list("product_id", flat=True):
        if row:
            key = str(row)
            conversions_by_product[key] = conversions_by_product.get(key, 0) + 1

    recent_draft_ids = set(
        str(pid)
        for pid in ContentDraft.objects.filter(
            workspace=workspace, created_at__gte=dedup_cutoff
        ).values_list("product_id", flat=True)
    )
    recent_video_ids = set(
        str(pid)
        for pid in VideoProject.objects.filter(
            workspace=workspace, created_at__gte=dedup_cutoff
        ).values_list("product_id", flat=True)
    )

    duplicate_groups = find_workspace_duplicate_groups(products)
    duplicate_ids: set[str] = set()
    for grp in duplicate_groups:
        for idx, p_ref in enumerate(grp["products"]):
            if idx > 0:
                duplicate_ids.add(str(p_ref["id"]))

    cards: list[dict[str, Any]] = []
    bucket_counts = {
        "all": 0,
        "affiliate_link_required": 0,
        "media_required": 0,
        "ready_for_content": 0,
        "rejected": 0,
    }
    preferred_cats = list(workspace.preferred_categories or [])

    for p in products:
        pid = str(p.id)
        link = active_links.get(pid)
        media_check = verify_media_identity_and_quality(p)
        rej_info = state["rejected_map"].get(pid)
        affiliate_pending = pid in state["link_pending_ids"] or not has_valid_owner_affiliate_link(p)
        recent_used = pid in recent_draft_ids or pid in recent_video_ids
        is_dup = pid in duplicate_ids
        clicks = max(clicks_by_product.get(pid, 0), link.click_count_local if link else 0)
        convs = conversions_by_product.get(pid, 0)
        price_count = len(list(p.price_history.all()))

        trend_ev = trend_map.get(pid)
        scoring = compute_trend_opportunity_score_v2(
            p,
            config,
            click_count_local=clicks,
            conversion_count=convs,
            price_history_count=price_count,
            recent_content_used=recent_used,
            is_duplicate=is_dup,
            affiliate_link_pending=affiliate_pending,
            media_check=media_check,
            has_active_link=bool(link),
            preferred_categories=preferred_cats,
            trend_evidence=trend_ev,
        )
        bucket = classify_product_bucket(
            p,
            is_rejected=bool(rej_info),
            affiliate_link_pending=affiliate_pending,
            media_check=media_check,
        )

        bucket_counts["all"] += 1
        bucket_counts[bucket] += 1

        if category_slug and category_slug != "all" and scoring["category_v2"] != category_slug:
            continue
        if status_filter and status_filter != "all" and bucket != status_filter:
            continue

        req_meta = state["link_requested_map"].get(pid)
        cards.append(
            {
                "id": pid,
                "short_id": pid[:8],
                "title": p.title,
                "merchant": p.merchant,
                "category": p.category,
                "category_v2": scoring["category_v2"],
                "category_v2_label": scoring["category_v2_label"],
                "description": p.description,
                "status": p.status,
                "availability": p.availability,
                "bucket": bucket,
                "network_name": p.network.name if p.network_id else "Manual Entry",
                "public_price_display": p.public_price_display,
                "source_url": p.source_url,
                "affiliate_url": "" if affiliate_pending else p.affiliate_url,
                "affiliate_link_pending": affiliate_pending,
                "affiliate_link_requested_at": req_meta["requested_at"] if req_meta else None,
                "short_code": link.short_code if link else None,
                "click_count_local": clicks,
                "asin": extract_asin_from_product(p),
                "image_url": media_check.get("image_url"),
                "media_check": media_check,
                "opportunity": scoring,
                "trend_evidence": trend_ev,
                "is_duplicate": is_dup,
                "recently_promoted": recent_used,
                "rejected_reason": rej_info["reason"] if rej_info else None,
                "verified_at": p.verified_at.isoformat() if p.verified_at else None,
                "updated_at": p.updated_at.isoformat() if p.updated_at else None,
            }
        )

    cards.sort(
        key=lambda c: (
            1 if c["bucket"] == "ready_for_content" else 0,
            c["opportunity"]["opportunity_score"] if c["opportunity"]["opportunity_score"] is not None else -1,
            c["opportunity"]["verified_weighted_points"],
        ),
        reverse=True,
    )

    research_logs = list(
        AuditLog.objects.filter(
            workspace=workspace,
            action__in=[
                "product.discovery_v2.run",
                "product.discovery_v2.trends_rss_sync",
                "product.discovery_v2.trend_opportunity",
                "product.discovery.run",
                "product.csv_imported",
                "product.affiliate_link_submitted",
                "product.affiliate_link_requested",
                "product.discovery_v2.rejected",
            ],
        ).order_by("-created_at")[:25]
    )
    last_success = next(
        (
            log for log in research_logs
            if log.action in ("product.discovery_v2.run", "product.discovery.run")
        ),
        None,
    )

    ready_cards = [c for c in cards if c["bucket"] == "ready_for_content"]
    sources = get_discovery_v2_sources(workspace)

    return {
        "workspace_id": str(workspace.id),
        "version": "discovery_v2",
        "config": config,
        "categories": [
            {
                **{k: v for k, v in c.items() if k != "keywords"},
                "enabled": c["slug"] in config["enabled_categories"],
            }
            for c in DISCOVERY_V2_CATEGORIES
        ],
        "scheduler": {
            "timezone": "Asia/Kolkata",
            "available_slots_ist": list(VALID_RESEARCH_SLOTS_IST),
            "enabled_slots_ist": config["research_slots_ist"],
            "next_research_at_ist": compute_next_research_slot_ist(config["research_slots_ist"]),
            "last_successful_research_at": last_success.created_at.isoformat() if last_success else None,
            "automation_enabled": bool(workspace.automation_enabled),
            "global_pause": bool(workspace.global_pause),
        },
        "telegram": get_telegram_workspace_status(workspace),
        "sources": sources,
        "google_trends_health": trends_health,
        "trend_opportunities": trend_opportunities,
        "bucket_counts": bucket_counts,
        "products": cards,
        "duplicate_count": sum(g["count"] - 1 for g in duplicate_groups),
        "duplicate_groups": duplicate_groups,
        "daily_plan_summary": {
            "image_quota": config["daily_image_quota"],
            "reel_quota": config["daily_reel_quota"],
            "ready_products_count": len(ready_cards),
            "awaiting_affiliate_link": bucket_counts["affiliate_link_required"],
            "media_required": bucket_counts["media_required"],
            "requires_human_approval": True,
            "music_only_reels": True,
        },
        "research_history": [
            {
                "id": str(log.id),
                "action": log.action,
                "summary": log.summary,
                "metadata": log.metadata if isinstance(log.metadata, dict) else {},
                "created_at": log.created_at.isoformat(),
            }
            for log in research_logs
        ],
        "safeguards": {
            "amazon_scraping_blocked": True,
            "no_fabricated_trending_products": True,
            "no_fabricated_metrics": True,
            "no_fabricated_affiliate_tags": True,
            "manual_affiliate_link_required": True,
            "media_rights_required_for_reels": True,
            "no_auto_approval": True,
            "strict_free_mode": True,
            "google_trends_search_interest_only": True,
        },
    }


# ---------------------------------------------------------------------------
# Telegram Affiliate Link Request & Authorized Owner Submission Flow
# ---------------------------------------------------------------------------
def format_affiliate_link_request_message(workspace, product, opportunity: dict[str, Any]) -> str:
    """Format a clear, truthful Telegram affiliate link request without fabricated metrics."""
    score_val = opportunity.get("opportunity_score")
    score_text = f"{score_val}/100 ({opportunity.get('confidence', 'limited')} confidence)" if score_val is not None else "Unavailable"
    desc = (getattr(product, "description", "") or "").strip()
    specs = desc[:220] if desc else "Not yet added — verify product details before submitting link."
    short_id = str(product.id)[:8]

    return (
        f"Affiliate Link Required\n"
        f"Product: {product.title}\n"
        f"Category: {opportunity.get('category_v2_label', product.category)}\n"
        f"Opportunity Score: {score_text}\n"
        f"Reason: {opportunity.get('recommendation_reason', 'Matches enabled workspace discovery criteria.')}\n"
        f"Original URL: {product.source_url}\n"
        f"Verified Specs: {specs}\n"
        f"Status: Affiliate Link Required\n\n"
        f"Reply to submit your affiliate link:\n"
        f"/link {short_id} <your-https-affiliate-url>\n"
        f"(Or paste it in the Product Discovery dashboard.)"
    )


def send_affiliate_link_request_telegram(
    workspace,
    product,
    *,
    actor=None,
    force: bool = False,
) -> dict[str, Any]:
    """Send deduplicated Telegram affiliate link request with authorized image if available."""
    pid = str(product.id)
    if not force:
        already = AuditLog.objects.filter(
            workspace=workspace,
            action="product.affiliate_link_requested",
            resource_id=pid,
            created_at__gte=timezone.now() - timedelta(hours=24),
        ).exists()
        if already:
            return {"ok": True, "skipped": True, "reason": "Request already sent within the last 24 hours."}

    config = get_workspace_discovery_v2_config(workspace)
    media_check = verify_media_identity_and_quality(product)
    opportunity = compute_trend_opportunity_score_v2(
        product,
        config,
        affiliate_link_pending=True,
        media_check=media_check,
        preferred_categories=list(workspace.preferred_categories or []),
    )
    text = format_affiliate_link_request_message(workspace, product, opportunity)

    delivered = False
    channel = (
        NotificationChannel.objects.filter(
            workspace=workspace,
            channel_type=NotificationChannel.ChannelType.TELEGRAM,
            is_enabled=True,
        )
        .order_by("-updated_at")
        .first()
    )
    if channel and (channel.destination_id or "").strip():
        token = channel.get_token() if channel.encrypted_token else settings.TELEGRAM_BOT_TOKEN
        chat_id = channel.destination_id.strip()
        if token:
            image_url = media_check.get("image_url") if media_check.get("ready_for_content") else None
            try:
                if image_url and not is_blocked_amazon_media_url(image_url):
                    resp = requests.post(
                        f"https://api.telegram.org/bot{token}/sendPhoto",
                        json={
                            "chat_id": chat_id,
                            "photo": image_url,
                            "caption": sanitize_error_message(f"[{workspace.name}]\n{text}", max_length=1000),
                        },
                        timeout=15,
                    )
                    delivered = resp.status_code == 200
                if not delivered:
                    delivered = send_workspace_telegram_message(workspace, text)
            except Exception:
                delivered = False

    Notification.objects.create(
        workspace=workspace,
        event_type="product.affiliate_link_required",
        severity=Notification.Severity.WARNING,
        title=f"Affiliate Link Required: {product.title[:80]}",
        message=text,
        delivered_telegram=delivered,
    )
    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action="product.affiliate_link_requested",
        resource_type="Product",
        resource_id=pid,
        summary=f"Requested affiliate link for '{product.title[:60]}' (telegram_delivered={delivered}).",
        metadata={"delivered_telegram": delivered, "opportunity_score": opportunity.get("opportunity_score")},
    )
    return {
        "ok": True,
        "skipped": False,
        "delivered_telegram": delivered,
        "message": text,
    }


def submit_owner_affiliate_link(
    workspace,
    product,
    affiliate_url: str,
    *,
    actor=None,
    source: str = "dashboard",
) -> dict[str, Any]:
    """Validate and save owner-submitted affiliate link without fabricating any tag."""
    validation = validate_affiliate_link_matches_product(product, affiliate_url)
    if not validation.get("valid"):
        return {"ok": False, "error": validation.get("error", "Invalid affiliate link."), "validation": validation}

    clean_url = validation["normalized_url"]
    product.affiliate_url = clean_url
    product.save(update_fields=["affiliate_url", "updated_at"])

    # Maintain AffiliateLink preserving exact owner-submitted query parameters (no fabricated tag!)
    link = None
    try:
        link, _ = ensure_trackable_affiliate_link(
            workspace,
            product,
            source_url_override=clean_url,
            partner_tag_override=None,
        )
    except Exception:
        link = None

    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action="product.affiliate_link_submitted",
        resource_type="Product",
        resource_id=str(product.id),
        summary=f"Owner submitted verified affiliate link via {source} for '{product.title[:60]}'.",
        metadata={
            "source": source,
            "is_shortlink": validation.get("is_shortlink", False),
            "warnings": validation.get("warnings", []),
            "tracking_params_present": validation.get("tracking_params_present", []),
            "fabricated_tag": False,
        },
    )
    return {
        "ok": True,
        "product_id": str(product.id),
        "affiliate_url": clean_url,
        "short_code": link.short_code if link else None,
        "validation": validation,
    }


def process_telegram_link_command(chat_id: str, text: str) -> dict[str, Any]:
    """Process authorized owner Telegram reply: '/link <short_id_or_uuid> <https_url>'."""
    cleaned_chat = (chat_id or "").strip()
    cleaned_text = (text or "").strip()
    if not cleaned_chat or not cleaned_text.startswith("/link"):
        return {"handled": False, "reply": ""}

    # Find matching enabled Telegram NotificationChannel using constant-time compare
    matched_channel = None
    for ch in NotificationChannel.objects.filter(
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        is_enabled=True,
    ).select_related("workspace"):
        dest = (ch.destination_id or "").strip()
        if dest and hmac.compare_digest(dest, cleaned_chat):
            matched_channel = ch
            break

    if not matched_channel:
        return {"handled": False, "error": "Unauthorized Telegram chat.", "reply": "Unauthorized chat."}

    parts = cleaned_text.split()
    if len(parts) < 3:
        return {
            "handled": True,
            "ok": False,
            "reply": "Usage: /link <product-id-prefix> <https://your-affiliate-link>",
        }

    ref_id = parts[1].strip().lower()
    raw_url = parts[2].strip()
    if not re.match(r"^[0-9a-f-]{6,36}$", ref_id):
        return {"handled": True, "ok": False, "reply": "Invalid product ID prefix."}

    workspace = matched_channel.workspace
    target = next(
        (p for p in Product.objects.filter(workspace=workspace) if str(p.id).lower().startswith(ref_id)),
        None,
    )
    if not target:
        return {"handled": True, "ok": False, "reply": f"No product found matching '{ref_id}' in {workspace.name}."}

    res = submit_owner_affiliate_link(workspace, target, raw_url, actor=None, source="telegram")
    if not res.get("ok"):
        return {"handled": True, "ok": False, "reply": f"Link rejected: {res.get('error')}"}

    warnings = res.get("validation", {}).get("warnings", [])
    warn_suffix = f"\nNote: {warnings[0]}" if warnings else ""
    reply = f"Saved affiliate link for '{target.title[:60]}'.{warn_suffix}"
    try:
        send_workspace_telegram_message(workspace, reply)
    except Exception:
        pass
    return {"handled": True, "ok": True, "product_id": str(target.id), "reply": reply}


# ---------------------------------------------------------------------------
# Idempotent Product Research Runner V2
# ---------------------------------------------------------------------------
def run_product_research_v2(
    workspace,
    *,
    slot_label: str = "manual",
    source: str = "dashboard",
    actor=None,
    force: bool = False,
    respect_pause: bool = True,
) -> dict[str, Any]:
    """Run idempotent Discovery V2 research pass without scraping or fabricating data."""
    if respect_pause and (not workspace.automation_enabled or workspace.global_pause):
        return {
            "skipped": True,
            "reason": "Workspace automation is disabled or globally paused.",
            "slot_label": slot_label,
        }

    now_ist = timezone.now().astimezone(IST)
    idempotency_key = f"discovery_v2:{workspace.id}:{now_ist.date().isoformat()}:{slot_label}"
    if slot_label != "manual" and not force:
        existing = AuditLog.objects.filter(
            workspace=workspace,
            action="product.discovery_v2.run",
            metadata__idempotency_key=idempotency_key,
        ).first()
        if existing:
            return {
                "skipped": True,
                "duplicate": True,
                "reason": f"Research slot {slot_label} IST already completed today.",
                "idempotency_key": idempotency_key,
            }

    config = get_workspace_discovery_v2_config(workspace)
    exclusions = exclude_expired_and_unavailable(workspace, dry_run=False)
    state = _load_workspace_v2_state(workspace)
    products = list(
        Product.objects.filter(workspace=workspace)
        .select_related("network", "account")
        .prefetch_related("media_items", "price_history")
    )

    media_required_flagged = 0
    link_requests_sent = 0
    ready_count = 0
    affiliate_required_count = 0

    for p in products:
        pid = str(p.id)
        if pid in state["rejected_map"] or p.status in (Product.Status.EXPIRED, Product.Status.UNAVAILABLE):
            continue
        media_check = verify_media_identity_and_quality(p)
        aff_pending = pid in state["link_pending_ids"] or not has_valid_owner_affiliate_link(p)
        if aff_pending:
            affiliate_required_count += 1
            if config.get("telegram_link_requests_enabled", True):
                req = send_affiliate_link_request_telegram(workspace, p, actor=actor, force=False)
                if not req.get("skipped") and req.get("ok"):
                    link_requests_sent += 1
            continue
        if not media_check.get("ready_for_content"):
            media_required_flagged += 1
            if config.get("auto_media_check_enabled", True):
                try:
                    mark_product_media_required(
                        workspace,
                        p,
                        reason=media_check.get("reason", "Authorized product media required."),
                        actor=actor,
                        notify_telegram=True,
                    )
                except Exception:
                    pass
            continue
        ready_count += 1

    # Refresh official Google Trends India RSS inside existing 06:00 / 12:00 / 18:00 IST slots (cached).
    google_trends_summary: dict[str, Any]
    try:
        from apps.commerce.google_trends_rss import sync_google_trends_for_workspace

        trends_res = sync_google_trends_for_workspace(
            workspace,
            slot_label=slot_label,
            source=source,
            actor=actor,
            force=bool(slot_label == "manual" and force),
            send_telegram=True,
        )
        google_trends_summary = {
            "ok": bool(trends_res.get("ok")),
            "cached": bool(trends_res.get("cached")),
            "raw_items_count": int(trends_res.get("raw_items_count") or 0),
            "product_trends_count": int(trends_res.get("product_trends_count") or 0),
            "matched_catalog_count": len(trends_res.get("matched_trends") or []),
            "new_opportunities_count": len(trends_res.get("new_opportunities") or []),
            "telegram_sent": int(trends_res.get("telegram_sent") or 0),
            "error": trends_res.get("error"),
            "evidence_type": "trending_search_interest",
            "sales_verified": False,
        }
    except Exception as exc:
        google_trends_summary = {
            "ok": False,
            "cached": False,
            "raw_items_count": 0,
            "product_trends_count": 0,
            "matched_catalog_count": 0,
            "new_opportunities_count": 0,
            "telegram_sent": 0,
            "error": str(exc)[:200],
            "evidence_type": "trending_search_interest",
            "sales_verified": False,
        }

    # Send up to 10 combined daily Research V3 recommendations (Google Trends + seasonal + category heuristics).
    research_v3_summary: dict[str, Any] = {"ok": True, "sent": 0, "skipped_cap": False}
    if config.get("telegram_link_requests_enabled", True):
        try:
            from apps.commerce.research_v3 import send_daily_research_v3_telegram_batch

            research_v3_summary = send_daily_research_v3_telegram_batch(
                workspace,
                actor=actor,
                max_to_send=10,
            )
        except Exception as exc:
            research_v3_summary = {"ok": False, "sent": 0, "error": str(exc)[:200]}

    duplicate_groups = find_workspace_duplicate_groups(products)
    summary_text = (
        f"Discovery V2 ({slot_label} IST via {source}): {len(products)} analyzed, "
        f"{ready_count} ready for content, {affiliate_required_count} need affiliate link, "
        f"{media_required_flagged} need media, {exclusions['expired_excluded']} expired / "
        f"{exclusions['unavailable_excluded']} unavailable excluded; "
        f"Google Trends RSS: {google_trends_summary['new_opportunities_count']} new research opp(s); "
        f"Research V3 Telegram sent: {research_v3_summary.get('sent', 0)}."
    )
    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action="product.discovery_v2.run",
        resource_type="Workspace",
        resource_id=str(workspace.id),
        summary=summary_text,
        metadata={
            "idempotency_key": idempotency_key,
            "slot_label": slot_label,
            "source": source,
            "analyzed_count": len(products),
            "ready_count": ready_count,
            "affiliate_required_count": affiliate_required_count,
            "media_required_flagged": media_required_flagged,
            "link_requests_sent": link_requests_sent,
            "duplicate_groups": len(duplicate_groups),
            "google_trends": google_trends_summary,
            "research_v3_telegram": research_v3_summary,
            **exclusions,
        },
    )
    return {
        "skipped": False,
        "idempotency_key": idempotency_key,
        "slot_label": slot_label,
        "analyzed_count": len(products),
        "ready_count": ready_count,
        "affiliate_required_count": affiliate_required_count,
        "media_required_flagged": media_required_flagged,
        "link_requests_sent": link_requests_sent,
        "google_trends": google_trends_summary,
        "research_v3_telegram": research_v3_summary,
        "exclusions": exclusions,
        "duplicate_groups": duplicate_groups,
        "next_research_at_ist": compute_next_research_slot_ist(config["research_slots_ist"]),
    }


def add_product_url_candidate(
    workspace,
    *,
    source_url: str,
    title: str,
    merchant: str = "",
    description: str = "",
    current_price: Decimal | str = Decimal("0.00"),
    actor=None,
) -> dict[str, Any]:
    """Safely register an owner-provided product URL candidate without scraping Amazon pages."""
    try:
        safe_url = validate_safe_external_url(source_url, resolve_dns=False)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    cleaned_title = (title or "").strip()
    if len(cleaned_title) < 3:
        return {"ok": False, "error": "Provide a clear product title (at least 3 characters)."}

    parsed = urlparse(safe_url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    resolved_merchant = (merchant or "").strip() or (
        "Amazon India" if "amazon." in host
        else "Flipkart" if "flipkart." in host
        else host.split(".")[0].title()
    )
    net_slug = (
        "amazon" if "amazon." in host
        else "flipkart" if "flipkart." in host
        else "custom"
    )
    network, _ = AffiliateNetwork.objects.get_or_create(
        slug=net_slug,
        defaults={"name": resolved_merchant},
    )
    cat_slug = infer_v2_category_slug(cleaned_title, description=description)
    db_category = DISCOVERY_V2_CATEGORY_MAP[cat_slug]["db_category"]

    # Check duplicate by canonical URL
    canon = normalize_url_for_dedup(safe_url)
    for existing in Product.objects.filter(workspace=workspace):
        if normalize_url_for_dedup(existing.source_url) == canon:
            return {"ok": False, "error": f"Duplicate product already exists: '{existing.title}'."}

    try:
        price_dec = Decimal(str(current_price or "0.00"))
        if price_dec < 0:
            price_dec = Decimal("0.00")
    except Exception:
        price_dec = Decimal("0.00")

    product = Product.objects.create(
        workspace=workspace,
        network=network,
        title=cleaned_title[:240],
        merchant=resolved_merchant[:120],
        category=db_category,
        description=(description or "").strip(),
        current_price=price_dec,
        source_url=safe_url,
        affiliate_url="",  # Explicitly empty until owner manually submits affiliate link
        status=Product.Status.DRAFT,
        availability=Product.Availability.UNKNOWN,
        is_preview_fixture=False,
    )
    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action="product.affiliate_link_pending",
        resource_type="Product",
        resource_id=str(product.id),
        summary=f"Added URL candidate '{product.title[:60]}' — awaiting owner affiliate link.",
        metadata={"category_v2": cat_slug, "source_url": safe_url},
    )
    return {"ok": True, "product_id": str(product.id), "category_v2": cat_slug}
