"""Free Google Trends India RSS Research Connector for AffiliatePilot AI Discovery V2.

Strict Compliance Guarantees:
- Free official public RSS feed ONLY: https://trends.google.com/trending/rss?geo=IN
- Zero paid APIs, zero unauthorized HTML scraping, zero new DB migrations.
- Hardened XML parser: 1 MB size cap, rejects <!DOCTYPE / <!ENTITY declarations (no XXE).
- Clearly distinguishes trending SEARCH INTEREST from VERIFIED PRODUCT SALES.
- Never invents product identities, brands, prices, ratings, ASINs, or sales metrics.
- Unmatched trends become research opportunities with safe Amazon search links only;
  manual product-specific affiliate links, verified identity, and authorized media are
  mandatory before content generation is permitted.
- Reuses existing AuditLog / Notification / NotificationChannel models.
"""
from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone as dt_timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote_plus, urlparse
from zoneinfo import ZoneInfo

import requests
from django.utils import timezone

from apps.accounts.models import AuditLog
from apps.analytics.models import Notification
from apps.analytics.services import send_workspace_telegram_message
from apps.core.security import sanitize_error_message

IST = ZoneInfo("Asia/Kolkata")

OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL = "https://trends.google.com/trending/rss?geo=IN"
ALLOWED_RSS_HOST = "trends.google.com"
ALLOWED_RSS_PATHS = frozenset({"/trending/rss", "/trends/trendingsearches/daily/rss"})
MAX_RSS_BYTES = 1024 * 1024  # 1 MB hard cap
DEFAULT_CACHE_TTL_MINUTES = 90
OPPORTUNITY_DEDUP_HOURS = 72
TELEGRAM_DEDUP_HOURS = 24
REQUEST_TIMEOUT_SECONDS = 12

# Namespace used by Google Trends RSS extensions
_HT_NS = "https://trends.google.com/trending/rss"
_LEGACY_HT_NS = "https://trends.google.com/trends/trendingsearches/daily"

_AUDIT_ACTION_SYNC = "product.discovery_v2.trends_rss_sync"
_AUDIT_ACTION_OPPORTUNITY = "product.discovery_v2.trend_opportunity"
_AUDIT_ACTION_RECLASSIFIED = "product.discovery_v2.trend_reclassified"
_AUDIT_ACTION_TELEGRAM = "product.discovery_v2.trend_telegram_sent"

# Shopping / product-intent terms that raise confidence a query is product-related
_PRODUCT_INTENT_KEYWORDS = frozenset(
    {
        "price",
        "review",
        "buy",
        "launch",
        "sale",
        "discount",
        "deal",
        "offer",
        "specs",
        "unboxing",
        "amazon",
        "flipkart",
        "series",
        "ultra",
        "mini",
        "max",
        "plus",
        "pro",
        "5g",
        "wireless",
        "bluetooth",
        "portable",
        "automatic",
        "stainless",
        "cordless",
        "rechargeable",
        "electric",
        "smartwatch",
        "earbuds",
        "headphones",
        "speaker",
        "smartphone",
        "laptop",
        "tablet",
        "printer",
        "monitor",
        "keyboard",
        "mouse",
        "charger",
        "powerbank",
        "trimmer",
        "shaver",
        "serum",
        "sunscreen",
        "perfume",
        "vacuum",
        "purifier",
        "blender",
        "mixer",
        "kettle",
        "fryer",
        "cooker",
        "dashcam",
        "helmet",
        "dumbbell",
        "treadmill",
        "backpack",
        "sunglasses",
    }
)

# Strong non-product noise signals (rejected unless matched to a strong hardware/product noun)
_NON_PRODUCT_NOISE_TERMS = frozenset(
    {
        "election",
        "minister",
        "parliament",
        "court",
        "verdict",
        "earthquake",
        "cyclone",
        "weather",
        "forecast",
        "result",
        "exam",
        "admit card",
        "syllabus",
        "score",
        "vs ",
        "match",
        "innings",
        "wicket",
        "ipl",
        "odi",
        "t20",
        "football",
        "holiday",
        "festival",
        "trailer",
        "box office",
        "episode",
        "release date movie",
        "died",
        "death",
        "passed away",
        "arrest",
        "police",
        "sensex",
        "nifty",
        "stock price",
        "share price",
        "gold rate",
        "petrol price",
    }
)

_MATCH_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "new",
        "best",
        "india",
        "online",
        "buy",
        "price",
        "sale",
        "offer",
        "deal",
        "review",
        "launch",
        "2025",
        "2026",
        "2027",
        "in",
        "on",
        "at",
        "to",
        "of",
        "is",
        "vs",
    }
)


def normalize_trend_query(query: str | None) -> str:
    """Normalize a search query for deterministic deduplication."""
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (query or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _query_tokens(text: str | None) -> set[str]:
    words = re.findall(r"[a-z0-9]{2,}", (text or "").lower())
    return {w for w in words if w not in _MATCH_STOPWORDS}


def build_amazon_india_search_url(query: str) -> str:
    """Build a safe Amazon India search URL (never fabricates an ASIN or affiliate tag)."""
    safe_q = re.sub(r"\s+", " ", (query or "").strip())[:120]
    return f"https://www.amazon.in/s?k={quote_plus(safe_q)}"


def validate_official_google_trends_rss_url(url: str) -> str:
    """Strictly allowlist the official HTTPS Google Trends RSS endpoint (blocks SSRF)."""
    cleaned = (url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme != "https":
        raise ValueError("Google Trends RSS URL must use HTTPS.")
    host = (parsed.hostname or "").lower().strip(".")
    if host != ALLOWED_RSS_HOST:
        raise ValueError(f"Unauthorized RSS host '{host}'. Only '{ALLOWED_RSS_HOST}' is permitted.")
    if parsed.path.rstrip("/") not in ALLOWED_RSS_PATHS:
        raise ValueError(f"Unauthorized Google Trends RSS path '{parsed.path}'.")
    return cleaned


def _parse_pub_date(raw_date: str | None) -> str:
    if not raw_date:
        return timezone.now().astimezone(IST).isoformat()
    try:
        dt = parsedate_to_datetime(raw_date.strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=dt_timezone.utc)
        return dt.astimezone(IST).isoformat()
    except Exception:
        return timezone.now().astimezone(IST).isoformat()


def _find_child_text(elem: ET.Element, tag_name: str, namespaces: tuple[str, ...]) -> str:
    direct = elem.find(tag_name)
    if direct is not None and direct.text:
        return direct.text.strip()
    for ns in namespaces:
        node = elem.find(f"{{{ns}}}{tag_name}")
        if node is not None and node.text:
            return node.text.strip()
    # Fallback matching localname regardless of namespace prefix
    suffix = f"}}{tag_name}"
    for child in elem:
        if child.tag == tag_name or child.tag.endswith(suffix):
            if child.text and child.text.strip():
                return child.text.strip()
    return ""


def parse_google_trends_rss_xml(
    xml_bytes: bytes | str,
    *,
    source_url: str = OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL,
) -> list[dict[str, Any]]:
    """Safely parse official Google Trends RSS XML into raw trend entries.

    Security:
    - Enforces MAX_RSS_BYTES (1 MB) limit.
    - Rejects <!DOCTYPE and <!ENTITY declarations to prevent XXE / entity expansion.
    """
    raw = xml_bytes.encode("utf-8") if isinstance(xml_bytes, str) else bytes(xml_bytes or b"")
    if not raw:
        raise ValueError("Empty RSS feed response.")
    if len(raw) > MAX_RSS_BYTES:
        raise ValueError(f"RSS feed exceeds maximum permitted size ({MAX_RSS_BYTES} bytes).")

    lowered = raw.lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise ValueError("Unsafe XML DTD/ENTITY declaration rejected.")

    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed Google Trends RSS XML: {exc}") from exc

    items: list[dict[str, Any]] = []
    seen_queries: set[str] = set()
    nss = (_HT_NS, _LEGACY_HT_NS)

    for node in root.iter("item"):
        title = _find_child_text(node, "title", nss)
        if not title:
            continue
        norm = normalize_trend_query(title)
        if not norm or norm in seen_queries:
            continue
        seen_queries.add(norm)

        pub_date_iso = _parse_pub_date(_find_child_text(node, "pubDate", nss))
        traffic_raw = _find_child_text(node, "approx_traffic", nss) or None
        link = _find_child_text(node, "link", nss) or source_url
        news_title = ""
        news_url = ""
        for child in node:
            if child.tag.endswith("news_item"):
                news_title = _find_child_text(child, "news_item_title", nss)
                news_url = _find_child_text(child, "news_item_url", nss)
                if news_title:
                    break

        items.append(
            {
                "query": title[:160],
                "normalized_query": norm,
                "published_at": pub_date_iso,
                "approx_traffic_label": traffic_raw,  # Verbatim search-interest range from RSS (never sales!)
                "source_url": link if link.startswith("https://") else source_url,
                "source_name": "Google Trends RSS (India)",
                "news_headline": news_title[:240] if news_title else "",
                "news_url": news_url if news_url.startswith("https://") else "",
                "evidence_type": "trending_search_interest",
                "sales_verified": False,
            }
        )
    return items


def classify_product_trend_query(
    query: str,
    *,
    news_headline: str = "",
    categories: list[dict[str, Any]] | None = None,
    enabled_categories: list[str] | None = None,
) -> dict[str, Any]:
    """Classify a Google Trends query using the contextual shopping-intent engine."""
    from apps.commerce.shopping_intent import classify_shopping_intent

    return classify_shopping_intent(
        query,
        news_headline=news_headline,
        categories=categories,
        enabled_categories=enabled_categories,
    )


def match_trend_to_catalog_products(
    query: str,
    products: list[Any],
) -> list[dict[str, Any]]:
    """Match a trending search query strictly to verified workspace catalog products."""
    norm_q = normalize_trend_query(query)
    q_tokens = _query_tokens(query)
    if not norm_q or not q_tokens:
        return []

    matches: list[dict[str, Any]] = []
    for p in products:
        title = (getattr(p, "title", "") or "").strip()
        if not title:
            continue
        norm_title = normalize_trend_query(title)
        t_tokens = _query_tokens(title)
        shared = q_tokens & t_tokens
        exact_phrase = len(norm_q) >= 4 and norm_q in norm_title
        if exact_phrase or len(shared) >= 2 or (len(q_tokens) == 1 and len(shared) == 1 and len(next(iter(q_tokens))) >= 5):
            overlap = round(len(shared) / max(len(q_tokens), 1), 2)
            matches.append(
                {
                    "product_id": str(p.id),
                    "title": title,
                    "overlap": 1.0 if exact_phrase else overlap,
                    "shared_tokens": sorted(shared),
                    "status": getattr(p, "status", ""),
                }
            )
    matches.sort(key=lambda m: (m["overlap"], len(m["shared_tokens"])), reverse=True)
    return matches[:5]


def fetch_google_trends_india_rss(
    *,
    feed_url: str = OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Fetch and parse the official Google Trends India RSS feed safely."""
    safe_url = validate_official_google_trends_rss_url(feed_url)
    try:
        resp = requests.get(
            safe_url,
            headers={"User-Agent": "AffiliatePilotAI/2.0 (Discovery RSS Connector)"},
            timeout=timeout,
            allow_redirects=False,
        )
        if resp.status_code != 200:
            return {
                "ok": False,
                "error": f"Google Trends RSS returned HTTP {resp.status_code}.",
                "http_status": resp.status_code,
                "source_url": safe_url,
                "items": [],
            }
        items = parse_google_trends_rss_xml(resp.content, source_url=safe_url)
        return {
            "ok": True,
            "http_status": 200,
            "source_url": safe_url,
            "fetched_at": timezone.now().astimezone(IST).isoformat(),
            "items": items,
            "raw_count": len(items),
        }
    except ValueError as exc:
        return {
            "ok": False,
            "error": sanitize_error_message(str(exc)),
            "source_url": safe_url,
            "items": [],
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": sanitize_error_message(f"RSS fetch failed: {exc}"),
            "source_url": safe_url,
            "items": [],
        }


def _opportunity_id(workspace_id: str, normalized_query: str) -> str:
    return hashlib.sha256(f"{workspace_id}:{normalized_query}".encode("utf-8")).hexdigest()[:16]


def _latest_sync_logs(workspace, limit: int = 25):
    """Fetch recent sync AuditLogs portably (works identically on SQLite & PostgreSQL)."""
    return list(
        AuditLog.objects.filter(workspace=workspace, action=_AUDIT_ACTION_SYNC)
        .order_by("-created_at")[:limit]
    )


def _is_sync_log_ok(log) -> bool:
    meta = log.metadata if isinstance(log.metadata, dict) else {}
    return meta.get("ok") is True


def _extract_health_counts(meta: dict[str, Any]) -> dict[str, int]:
    raw_items_count = int(meta.get("raw_items_count") or 0)
    product_trends_count = int(meta.get("product_trends_count") or 0)
    matched_catalog_count = int(meta.get("matched_catalog_count") or 0)
    unmatched_trends_count = int(
        meta["unmatched_trends_count"]
        if "unmatched_trends_count" in meta and meta["unmatched_trends_count"] is not None
        else max(0, product_trends_count - matched_catalog_count)
    )
    filtered_out_count = int(
        meta["filtered_out_count"]
        if "filtered_out_count" in meta and meta["filtered_out_count"] is not None
        else max(0, raw_items_count - product_trends_count)
    )
    new_opportunities_count = int(meta.get("new_opportunities_count") or 0)
    return {
        "raw_items_count": raw_items_count,
        "filtered_out_count": filtered_out_count,
        "product_trends_count": product_trends_count,
        "matched_catalog_count": matched_catalog_count,
        "unmatched_trends_count": unmatched_trends_count,
        "new_opportunities_count": new_opportunities_count,
    }


def get_google_trends_feed_health(
    workspace,
    *,
    cache_ttl_minutes: int = DEFAULT_CACHE_TTL_MINUTES,
) -> dict[str, Any]:
    """Return honest Google Trends India RSS feed health & cache status from AuditLog."""
    logs = _latest_sync_logs(workspace, limit=25)
    last_sync = logs[0] if logs else None
    last_ok = next((log for log in logs if _is_sync_log_ok(log)), None)

    if not last_sync:
        return {
            "source_id": "google_trends_rss_in",
            "source_name": "Google Trends RSS (India)",
            "source_url": OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL,
            "status": "not_synced",
            "sync_outcome": "not_synced",
            "healthy": False,
            "empty_product_matches": False,
            "cache_fresh": False,
            "cache_ttl_minutes": cache_ttl_minutes,
            "last_fetched_at": None,
            "last_success_at": None,
            "last_error": None,
            "raw_items_count": 0,
            "filtered_out_count": 0,
            "product_trends_count": 0,
            "matched_catalog_count": 0,
            "unmatched_trends_count": 0,
            "new_opportunities_count": 0,
            "metric_note": "Reports trending search interest only — never verified product sales.",
        }

    meta = last_sync.metadata if isinstance(last_sync.metadata, dict) else {}
    ok_meta = last_ok.metadata if (last_ok and isinstance(last_ok.metadata, dict)) else {}
    age_min = (timezone.now() - last_sync.created_at).total_seconds() / 60.0
    is_ok = _is_sync_log_ok(last_sync)
    cache_fresh = bool(is_ok and age_min <= cache_ttl_minutes)
    status = "healthy" if cache_fresh else ("stale" if is_ok else "error")

    counts = _extract_health_counts(meta if is_ok else (ok_meta or meta))
    empty_product_matches = bool(is_ok and counts["product_trends_count"] == 0)
    if not is_ok:
        sync_outcome = "error"
    elif counts["product_trends_count"] == 0:
        sync_outcome = "no_product_trends"
    else:
        sync_outcome = "ok_with_matches"

    last_success_at = (
        ok_meta.get("synced_at") or last_ok.created_at.astimezone(IST).isoformat()
        if last_ok
        else None
    )

    return {
        "source_id": "google_trends_rss_in",
        "source_name": "Google Trends RSS (India)",
        "source_url": meta.get("source_url") or OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL,
        "status": status,
        "sync_outcome": sync_outcome,
        "healthy": is_ok,
        "empty_product_matches": empty_product_matches,
        "cache_fresh": cache_fresh,
        "cache_ttl_minutes": cache_ttl_minutes,
        "last_fetched_at": meta.get("synced_at") or last_sync.created_at.astimezone(IST).isoformat(),
        "last_success_at": last_success_at,
        "last_error": meta.get("error") if not is_ok else None,
        **counts,
        "metric_note": "Reports trending search interest only — never verified product sales.",
    }


def format_trend_opportunity_telegram_message(opportunity: dict[str, Any]) -> str:
    """Format an honest Telegram alert with keyword + Amazon search link (no invented ASIN/price)."""
    traffic = opportunity.get("approx_traffic_label") or "Not provided by Google Trends RSS"
    return (
        f"Trending Search Opportunity (India)\n"
        f"Note: Search interest signal only — NOT verified product sales.\n\n"
        f"Keyword: {opportunity['query']}\n"
        f"Category: {opportunity.get('category_v2_label') or 'General'}\n"
        f"Search Interest Range: {traffic}\n"
        f"Detected: {opportunity.get('published_at') or opportunity.get('detected_at')}\n"
        f"Source: {opportunity.get('source_name', 'Google Trends RSS (India)')}\n"
        f"Source URL: {opportunity.get('source_url')}\n"
        f"Amazon Search: {opportunity.get('amazon_search_url')}\n\n"
        f"Action Required:\n"
        f"- Pick the exact real product listing and submit your manual affiliate link.\n"
        f"- Verify product identity & attach authorized media before content generation."
    )


def send_trend_opportunity_telegram(
    workspace,
    opportunity: dict[str, Any],
    *,
    actor=None,
    force: bool = False,
) -> dict[str, Any]:
    """Send deduplicated Telegram recommendation ONLY for high-confidence accepted opportunities."""
    routing = opportunity.get("routing", "accepted")
    confidence = opportunity.get("intent_confidence", "high")
    if opportunity.get("telegram_eligible") is False or routing != "accepted" or confidence != "high":
        return {
            "ok": True,
            "skipped": True,
            "reason": (
                f"Blocked from Telegram: requires high-confidence accepted shopping intent "
                f"(got routing={routing}, confidence={confidence})."
            ),
        }

    opp_key = opportunity.get("opportunity_id") or _opportunity_id(
        str(workspace.id), normalize_trend_query(opportunity.get("query"))
    )
    if not force:
        cutoff = timezone.now() - timedelta(hours=TELEGRAM_DEDUP_HOURS)
        exists = AuditLog.objects.filter(
            workspace=workspace,
            action=_AUDIT_ACTION_TELEGRAM,
            resource_id=opp_key,
            created_at__gte=cutoff,
        ).exists()
        if exists:
            return {"ok": True, "skipped": True, "reason": "Trend recommendation already sent within 24 hours."}

    text = format_trend_opportunity_telegram_message(opportunity)
    delivered = False
    try:
        delivered = bool(send_workspace_telegram_message(workspace, text))
    except Exception:
        delivered = False

    Notification.objects.create(
        workspace=workspace,
        event_type="product.trend_opportunity",
        severity=Notification.Severity.INFO,
        title=f"Trending Search: {str(opportunity.get('query', ''))[:80]}",
        message=text,
        delivered_telegram=delivered,
    )
    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action=_AUDIT_ACTION_TELEGRAM,
        resource_type="TrendOpportunity",
        resource_id=opp_key,
        summary=f"Sent trend opportunity '{str(opportunity.get('query', ''))[:60]}' (telegram_delivered={delivered}).",
        metadata={
            "normalized_query": opportunity.get("normalized_query"),
            "query": opportunity.get("query"),
            "delivered_telegram": delivered,
            "evidence_type": "trending_search_interest",
        },
    )
    return {"ok": True, "skipped": False, "delivered_telegram": delivered, "message": text}


def sync_google_trends_for_workspace(
    workspace,
    *,
    slot_label: str = "manual",
    source: str = "dashboard",
    actor=None,
    force: bool = False,
    cache_ttl_minutes: int = DEFAULT_CACHE_TTL_MINUTES,
    send_telegram: bool = True,
    feed_url: str = OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL,
) -> dict[str, Any]:
    """Fetch, filter, match, cache, and store Google Trends India RSS evidence (zero migrations)."""
    from apps.commerce.discovery_v2 import DISCOVERY_V2_CATEGORIES, get_workspace_discovery_v2_config
    from apps.commerce.models import Product

    if not force:
        health = get_google_trends_feed_health(workspace, cache_ttl_minutes=cache_ttl_minutes)
        if health.get("cache_fresh"):
            return {
                "ok": True,
                "cached": True,
                "skipped": False,
                "health": health,
                "raw_items_count": health["raw_items_count"],
                "filtered_out_count": health["filtered_out_count"],
                "product_trends_count": health["product_trends_count"],
                "matched_catalog_count": health["matched_catalog_count"],
                "unmatched_trends_count": health["unmatched_trends_count"],
                "matched_trends": [],
                "new_opportunities": [],
                "telegram_sent": 0,
            }

    config = get_workspace_discovery_v2_config(workspace)
    enabled_cats = config.get("enabled_categories") or []
    fetched = fetch_google_trends_india_rss(feed_url=feed_url)
    now_iso = timezone.now().astimezone(IST).isoformat()

    if not fetched.get("ok"):
        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action=_AUDIT_ACTION_SYNC,
            resource_type="Workspace",
            resource_id=str(workspace.id),
            summary=f"Google Trends India RSS sync failed ({slot_label}): {fetched.get('error')}",
            metadata={
                "ok": False,
                "sync_outcome": "error",
                "synced_at": now_iso,
                "slot_label": slot_label,
                "source": source,
                "source_url": fetched.get("source_url", OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL),
                "error": fetched.get("error"),
                "raw_items_count": 0,
                "filtered_out_count": 0,
                "product_trends_count": 0,
                "matched_catalog_count": 0,
                "unmatched_trends_count": 0,
                "new_opportunities_count": 0,
            },
        )
        return {
            "ok": False,
            "cached": False,
            "error": fetched.get("error"),
            "health": get_google_trends_feed_health(workspace, cache_ttl_minutes=cache_ttl_minutes),
            "raw_items_count": 0,
            "filtered_out_count": 0,
            "product_trends_count": 0,
            "matched_catalog_count": 0,
            "unmatched_trends_count": 0,
            "matched_trends": [],
            "new_opportunities": [],
            "telegram_sent": 0,
        }

    raw_items = fetched.get("items") or []
    products = list(Product.objects.filter(workspace=workspace))
    dedup_cutoff = timezone.now() - timedelta(hours=OPPORTUNITY_DEDUP_HOURS)
    existing_opp_keys = set(
        str(log.resource_id or "")
        for log in AuditLog.objects.filter(
            workspace=workspace,
            action=_AUDIT_ACTION_OPPORTUNITY,
            created_at__gte=dedup_cutoff,
        )
    )

    product_trends: list[dict[str, Any]] = []
    matched_trends: list[dict[str, Any]] = []
    new_opportunities: list[dict[str, Any]] = []
    telegram_sent = 0
    now_iso = timezone.now().astimezone(IST).isoformat()

    manual_review_opportunities: list[dict[str, Any]] = []
    for item in raw_items:
        cls = classify_product_trend_query(
            item["query"],
            news_headline=item.get("news_headline", ""),
            categories=DISCOVERY_V2_CATEGORIES,
            enabled_categories=enabled_cats,
        )
        routing = cls.get("routing", "rejected")
        if routing == "rejected":
            continue
        if routing == "accepted" and not cls.get("enabled_category"):
            continue

        matches = match_trend_to_catalog_products(item["query"], products) if routing == "accepted" else []
        amazon_search_url = build_amazon_india_search_url(item["query"])
        opp_id = _opportunity_id(str(workspace.id), item["normalized_query"])
        record = {
            "opportunity_id": opp_id,
            "query": item["query"],
            "normalized_query": item["normalized_query"],
            "news_headline": item.get("news_headline", ""),
            "category_v2": cls["category_v2"],
            "category_v2_label": cls["category_v2_label"],
            "matched_keywords": cls["matched_keywords"],
            "intent_confidence": cls.get("intent_confidence", "low"),
            "intent_score": int(cls.get("intent_score") or 0),
            "routing": routing,
            "needs_manual_review": bool(cls.get("needs_manual_review")),
            "telegram_eligible": bool(cls.get("telegram_eligible")),
            "intent_reason": cls.get("reason", ""),
            "rss_context": cls.get("rss_context", "neutral"),
            "detected_brands": cls.get("detected_brands", []),
            "detected_specs": cls.get("detected_specs", []),
            "detected_models": cls.get("detected_models", []),
            "non_product_signals": cls.get("non_product_signals", []),
            "published_at": item["published_at"],
            "detected_at": now_iso,
            "approx_traffic_label": item["approx_traffic_label"],
            "source_name": item["source_name"],
            "source_url": item["source_url"],
            "amazon_search_url": amazon_search_url,
            "evidence_type": "trending_search_interest",
            "sales_verified": False,
            "matched_products": matches,
            "matched_product_ids": [m["product_id"] for m in matches],
        }

        if routing == "manual_review":
            if opp_id not in existing_opp_keys:
                existing_opp_keys.add(opp_id)
                review_payload = {
                    **record,
                    "status": "manual_review",
                    "asin": None,
                    "affiliate_link_required": True,
                    "identity_verified": False,
                    "media_verified": False,
                    "content_generation_blocked": True,
                }
                AuditLog.objects.create(
                    workspace=workspace,
                    actor=actor,
                    action=_AUDIT_ACTION_OPPORTUNITY,
                    resource_type="TrendOpportunity",
                    resource_id=opp_id,
                    summary=(
                        f"Ambiguous trend '{item['query'][:60]}' routed to manual review "
                        f"({cls.get('intent_confidence')} confidence) — Telegram suppressed."
                    ),
                    metadata=review_payload,
                )
                manual_review_opportunities.append(review_payload)
            continue

        product_trends.append(record)

        if matches:
            matched_trends.append(record)
            continue

        # Unmatched high-confidence trend -> research opportunity (NO fabricated ASIN/price/identity!)
        if opp_id in existing_opp_keys:
            continue
        existing_opp_keys.add(opp_id)
        opportunity_payload = {
            **record,
            "status": "research_opportunity",
            "asin": None,
            "affiliate_link_required": True,
            "identity_verified": False,
            "media_verified": False,
            "content_generation_blocked": True,
        }
        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action=_AUDIT_ACTION_OPPORTUNITY,
            resource_type="TrendOpportunity",
            resource_id=opp_id,
            summary=(
                f"Trend research opportunity '{item['query'][:60]}' ({cls['category_v2_label']}, "
                f"{cls.get('intent_confidence')} intent) — search interest only, manual affiliate link required."
            ),
            metadata=opportunity_payload,
        )
        new_opportunities.append(opportunity_payload)

        if send_telegram and cls.get("telegram_eligible") and config.get("telegram_link_requests_enabled", True):
            tg_res = send_trend_opportunity_telegram(workspace, opportunity_payload, actor=actor, force=False)
            if not tg_res.get("skipped") and tg_res.get("delivered_telegram"):
                telegram_sent += 1

    filtered_out_count = max(0, len(raw_items) - len(product_trends))
    unmatched_trends_count = max(0, len(product_trends) - len(matched_trends))
    sync_outcome = "no_product_trends" if len(product_trends) == 0 else "ok_with_matches"
    summary_suffix = (
        "No product-related trends found (sync succeeded; nothing fabricated)."
        if sync_outcome == "no_product_trends"
        else f"{len(new_opportunities)} new research opportunities."
    )

    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action=_AUDIT_ACTION_SYNC,
        resource_type="Workspace",
        resource_id=str(workspace.id),
        summary=(
            f"Google Trends India RSS ({slot_label}): {len(raw_items)} parsed, "
            f"{len(product_trends)} product-related ({filtered_out_count} filtered out), "
            f"{len(matched_trends)} matched catalog, {unmatched_trends_count} unmatched — "
            f"{summary_suffix}"
        ),
        metadata={
            "ok": True,
            "sync_outcome": sync_outcome,
            "empty_product_matches": sync_outcome == "no_product_trends",
            "synced_at": now_iso,
            "slot_label": slot_label,
            "source": source,
            "source_url": fetched.get("source_url", OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL),
            "raw_items_count": len(raw_items),
            "filtered_out_count": filtered_out_count,
            "product_trends_count": len(product_trends),
            "matched_catalog_count": len(matched_trends),
            "unmatched_trends_count": unmatched_trends_count,
            "new_opportunities_count": len(new_opportunities),
            "evidence_type": "trending_search_interest",
            "sales_verified": False,
            "matched_by_product": {
                m["product_id"]: {
                    "query": tr["query"],
                    "category_v2": tr["category_v2"],
                    "published_at": tr["published_at"],
                    "approx_traffic_label": tr["approx_traffic_label"],
                    "source_url": tr["source_url"],
                    "source_name": tr["source_name"],
                    "evidence_type": "trending_search_interest",
                    "sales_verified": False,
                }
                for tr in matched_trends
                for m in tr["matched_products"]
            },
        },
    )
    return {
        "ok": True,
        "cached": False,
        "skipped": False,
        "health": get_google_trends_feed_health(workspace, cache_ttl_minutes=cache_ttl_minutes),
        "raw_items_count": len(raw_items),
        "filtered_out_count": filtered_out_count,
        "product_trends_count": len(product_trends),
        "matched_catalog_count": len(matched_trends),
        "unmatched_trends_count": unmatched_trends_count,
        "manual_review_count": len(manual_review_opportunities),
        "matched_trends": matched_trends,
        "new_opportunities": new_opportunities,
        "manual_review_opportunities": manual_review_opportunities,
        "telegram_sent": telegram_sent,
    }


def get_workspace_trend_evidence_map(workspace) -> dict[str, dict[str, Any]]:
    """Return latest Google Trends RSS search-interest evidence keyed by catalog product_id."""
    logs = _latest_sync_logs(workspace, limit=25)
    last_ok = next((log for log in logs if _is_sync_log_ok(log)), None)
    if not last_ok or not isinstance(last_ok.metadata, dict):
        return {}
    mapping = last_ok.metadata.get("matched_by_product")
    return mapping if isinstance(mapping, dict) else {}


def _latest_reclassifications_map(workspace) -> dict[str, dict[str, Any]]:
    reclass_map: dict[str, dict[str, Any]] = {}
    logs = AuditLog.objects.filter(
        workspace=workspace,
        action=_AUDIT_ACTION_RECLASSIFIED,
    ).order_by("created_at")
    for log in logs:
        rid = str(log.resource_id or "")
        if rid and isinstance(log.metadata, dict):
            reclass_map[rid] = log.metadata
    return reclass_map


def reclassify_workspace_trend_opportunities(workspace, *, actor=None) -> dict[str, Any]:
    """Non-destructively reclassify existing TrendOpportunity records with contextual shopping intent.

    Never modifies or deletes verified Product catalog records.
    """
    from apps.commerce.discovery_v2 import DISCOVERY_V2_CATEGORIES, get_workspace_discovery_v2_config

    config = get_workspace_discovery_v2_config(workspace)
    enabled_cats = config.get("enabled_categories") or []
    logs = list(
        AuditLog.objects.filter(
            workspace=workspace,
            action=_AUDIT_ACTION_OPPORTUNITY,
        ).order_by("-created_at")[:200]
    )
    prev_map = _latest_reclassifications_map(workspace)
    seen: set[str] = set()
    counts = {"scanned": 0, "accepted": 0, "manual_review": 0, "rejected": 0, "updated": 0}
    updated_items: list[dict[str, Any]] = []

    for log in logs:
        meta = log.metadata if isinstance(log.metadata, dict) else {}
        opp_id = str(meta.get("opportunity_id") or log.resource_id or "")
        query = str(meta.get("query") or "").strip()
        if not opp_id or not query or opp_id in seen:
            continue
        seen.add(opp_id)
        counts["scanned"] += 1

        cls = classify_product_trend_query(
            query,
            news_headline=str(meta.get("news_headline") or ""),
            categories=DISCOVERY_V2_CATEGORIES,
            enabled_categories=enabled_cats,
        )
        routing = cls["routing"]
        counts[routing] = counts.get(routing, 0) + 1

        prev = prev_map.get(opp_id)
        new_status = "research_opportunity" if routing == "accepted" else routing
        unchanged = (
            prev is not None
            and prev.get("routing") == routing
            and prev.get("intent_confidence") == cls["intent_confidence"]
        )
        if unchanged:
            continue

        reclass_meta = {
            "opportunity_id": opp_id,
            "query": query,
            "previous_category_v2": meta.get("category_v2"),
            "category_v2": cls["category_v2"],
            "category_v2_label": cls["category_v2_label"],
            "routing": routing,
            "status": new_status,
            "intent_confidence": cls["intent_confidence"],
            "intent_score": cls["intent_score"],
            "needs_manual_review": cls["needs_manual_review"],
            "telegram_eligible": cls["telegram_eligible"],
            "rss_context": cls["rss_context"],
            "non_product_signals": cls["non_product_signals"],
            "intent_reason": cls["reason"],
            "reclassified_at": timezone.now().astimezone(IST).isoformat(),
        }
        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action=_AUDIT_ACTION_RECLASSIFIED,
            resource_type="TrendOpportunity",
            resource_id=opp_id,
            summary=(
                f"Reclassified trend '{query[:60]}' -> {routing} "
                f"({cls['intent_confidence']} confidence, score={cls['intent_score']})."
            ),
            metadata=reclass_meta,
        )
        counts["updated"] += 1
        updated_items.append(reclass_meta)

    return {"ok": True, **counts, "updated_items": updated_items, "verified_products_touched": False}


def list_workspace_trend_opportunities(
    workspace,
    *,
    limit: int = 25,
    include_manual_review: bool = False,
    include_rejected: bool = False,
) -> list[dict[str, Any]]:
    """Return recent unmatched Google Trends opportunities (live contextual classification applied)."""
    logs = list(
        AuditLog.objects.filter(
            workspace=workspace,
            action=_AUDIT_ACTION_OPPORTUNITY,
        ).order_by("-created_at")[: max(limit * 3, 50)]
    )
    reclass_map = _latest_reclassifications_map(workspace)
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    for log in logs:
        meta = log.metadata if isinstance(log.metadata, dict) else {}
        opp_id = str(meta.get("opportunity_id") or log.resource_id or "")
        norm = str(meta.get("normalized_query") or opp_id)
        if not norm or norm in seen:
            continue
        seen.add(norm)

        query = str(meta.get("query") or "")
        headline = str(meta.get("news_headline") or "")
        rc = reclass_map.get(opp_id)
        if rc:
            routing = str(rc.get("routing") or "rejected")
            intent_confidence = str(rc.get("intent_confidence") or "low")
            intent_score = int(rc.get("intent_score") or 0)
            cat_slug = rc.get("category_v2")
            cat_label = rc.get("category_v2_label")
            intent_reason = str(rc.get("intent_reason") or "")
            telegram_eligible = bool(rc.get("telegram_eligible"))
            rss_context = str(rc.get("rss_context") or "neutral")
        else:
            # Always classify deterministically so legacy records like "reporter tv"
            # cannot bypass the contextual shopping-intent gate even before manual re-sync.
            cls = classify_product_trend_query(query, news_headline=headline)
            routing = cls["routing"]
            intent_confidence = cls["intent_confidence"]
            intent_score = int(cls["intent_score"])
            cat_slug = cls["category_v2"]
            cat_label = cls["category_v2_label"]
            intent_reason = cls["reason"]
            telegram_eligible = bool(cls["telegram_eligible"])
            rss_context = cls["rss_context"]

        if routing == "rejected" and not include_rejected:
            continue
        if routing == "manual_review" and not include_manual_review:
            continue

        rows.append(
            {
                "opportunity_id": opp_id,
                "query": query,
                "news_headline": headline,
                "category_v2": cat_slug,
                "category_v2_label": cat_label,
                "matched_keywords": meta.get("matched_keywords") or [],
                "intent_confidence": intent_confidence,
                "intent_score": intent_score,
                "routing": routing,
                "needs_manual_review": routing == "manual_review",
                "telegram_eligible": telegram_eligible,
                "intent_reason": intent_reason,
                "rss_context": rss_context,
                "published_at": meta.get("published_at") or log.created_at.astimezone(IST).isoformat(),
                "detected_at": meta.get("detected_at") or log.created_at.astimezone(IST).isoformat(),
                "approx_traffic_label": meta.get("approx_traffic_label"),
                "source_name": meta.get("source_name") or "Google Trends RSS (India)",
                "source_url": meta.get("source_url") or OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL,
                "amazon_search_url": meta.get("amazon_search_url") or build_amazon_india_search_url(query),
                "evidence_type": "trending_search_interest",
                "sales_verified": False,
                "status": "research_opportunity" if routing == "accepted" else routing,
                "asin": None,
                "affiliate_link_required": True,
                "identity_verified": False,
                "media_verified": False,
                "content_generation_blocked": True,
            }
        )
        if len(rows) >= limit:
            break
    return rows
