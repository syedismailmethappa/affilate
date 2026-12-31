"""Intelligent Product Research V3 Engine for AffiliatePilot AI.

Zero-migration design reusing existing models:
Workspace, Product, AffiliateLink, ClickEvent, CommissionRecord,
PublishedPost, ScheduledPost, ContentDraft, VideoProject, AuditLog, Notification.

Strict Compliance Guarantees:
- Zero paid APIs, zero unauthorized scraping, zero new database migrations.
- Clearly labels HEURISTIC SUGGESTIONS (category & seasonal) separately from
  VERIFIED Google Trends India RSS search-interest evidence.
- Never invents ASINs, products, prices, sales, popularity metrics, or media rights.
- Enforces verified product identity & authorized media before content generation.
- Caps daily Telegram research opportunity alerts at 10 per workspace per IST day.
- Uses ONLY real tracked clicks (ClickEvent / AffiliateLink.click_count_local)
  and real Instagram PublishedPost reach/impressions for performance optimization.
- Preserves 6-image / 2-Reel daily limits, human approval, workspace isolation,
  and STRICT_FREE_MODE.
"""
from __future__ import annotations

import hashlib
from datetime import date, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.accounts.models import AuditLog
from apps.analytics.models import ClickEvent, CommissionRecord, Notification
from apps.analytics.services import send_workspace_telegram_message
from apps.automation.models import PublishedPost, ScheduledPost
from apps.commerce.discovery_v2 import (
    DISCOVERY_V2_CATEGORIES,
    DISCOVERY_V2_CATEGORY_MAP,
    build_discovery_v2_overview,
    get_workspace_discovery_v2_config,
    infer_v2_category_slug,
)
from apps.commerce.google_trends_rss import (
    build_amazon_india_search_url,
    get_google_trends_feed_health,
    list_workspace_trend_opportunities,
    normalize_trend_query,
)
from apps.commerce.models import AffiliateLink, Product
from apps.content.models import ContentDraft, VideoProject

IST = ZoneInfo("Asia/Kolkata")

DAILY_TELEGRAM_RECOMMENDATION_CAP = 10
TELEGRAM_REC_DEDUP_HOURS = 72

_AUDIT_ACTION_V3_CONFIG = "product.research_v3.config_updated"
_AUDIT_ACTION_V3_TELEGRAM = "product.research_v3.telegram_recommendation"

# ---------------------------------------------------------------------------
# 1. Category Keyword Engine (all 11 existing product categories)
#    Explicitly labeled as heuristic suggestions — NEVER verified trend data.
# ---------------------------------------------------------------------------
CATEGORY_RESEARCH_KEYWORDS_V3: dict[str, list[str]] = {
    "electronics": [
        "wireless bluetooth earbuds ANC",
        "portable bluetooth speaker waterproof",
        "27 inch IPS monitor work from home",
        "wireless over ear headphones",
        "action camera 4K stabilization",
        "full HD webcam low light",
    ],
    "mobile_accessories": [
        "65W GaN fast charger USB-C",
        "20000mAh power bank PD fast charging",
        "MagSafe magnetic phone mount",
        "braided USB-C fast charging cable",
        "tempered glass screen guard kit",
        "compact tabletop phone tripod",
    ],
    "smart_gadgets": [
        "smartwatch AMOLED calling",
        "smart WiFi LED strip lights",
        "portable mini LED projector",
        "smart plug energy monitor WiFi",
        "fitness band heart rate tracker",
        "motion sensor rechargeable night light",
    ],
    "kitchen_products": [
        "stainless steel electric kettle",
        "digital air fryer 4L family size",
        "750W mixer grinder stainless jars",
        "insulated steel water bottle 1L",
        "USB rechargeable mini chopper",
        "ceramic non-stick frying pan",
    ],
    "home_appliances": [
        "HEPA room air purifier bedroom",
        "cordless stick vacuum cleaner",
        "portable handheld garment steamer",
        "compact ultrasonic humidifier",
        "quiet BLDC ceiling fan remote",
        "steam iron ceramic soleplate",
    ],
    "beauty_personal_care": [
        "cordless beard trimmer USB-C",
        "ionic hair dryer foldable",
        "SPF 50 sunscreen gel matte",
        "vitamin C face serum dropper",
        "electric toothbrush sonic heads",
        "portable mini lint remover",
    ],
    "fashion_accessories": [
        "polarized UV400 sunglasses",
        "RFID slim leather wallet",
        "waterproof laptop backpack 25L",
        "analog minimalist wrist watch",
        "canvas travel tote bag",
        "reversible genuine leather belt",
    ],
    "fitness_products": [
        "adjustable dumbbell set home gym",
        "anti-slip TPE yoga mat 6mm",
        "fabric resistance bands set",
        "digital body weight scale",
        "weighted skipping rope counter",
        "foam roller muscle recovery",
    ],
    "home_improvement": [
        "cordless electric screwdriver kit",
        "rechargeable LED desk lamp",
        "adhesive wall organizer rack",
        "under cabinet sensor LED bar",
        "bathroom corner shelf rustproof",
        "digital laser measuring tape",
    ],
    "office_accessories": [
        "ergonomic aluminum laptop stand",
        "mechanical wireless keyboard compact",
        "ergonomic vertical wireless mouse",
        "USB-C 7-in-1 multiport hub",
        "minimalist desk mat stitched edge",
        "cable management tray under desk",
    ],
    "automotive_accessories": [
        "dual channel car dashcam full HD",
        "portable digital car tyre inflator",
        "cordless car vacuum cleaner",
        "magnetic dashboard phone holder",
        "fast dual USB car charger",
        "microfiber car cleaning cloth kit",
    ],
}

# ---------------------------------------------------------------------------
# 2. Configurable Indian Festival & Seasonal Shopping Calendar (8 events)
#    Supports advance preparation (lead_days) and year-wrap date windows.
# ---------------------------------------------------------------------------
DEFAULT_SEASONAL_EVENTS_V3: list[dict[str, Any]] = [
    {
        "slug": "new_year",
        "name": "New Year",
        "enabled": True,
        "start_month": 12,
        "start_day": 20,
        "end_month": 1,
        "end_day": 5,
        "lead_days": 14,
        "categories": ["smart_gadgets", "fitness_products", "office_accessories", "electronics"],
        "keywords": [
            "smartwatch fitness goal new year",
            "adjustable dumbbell set home workout",
            "minimalist desk organizer planner setup",
            "portable party bluetooth speaker",
        ],
    },
    {
        "slug": "pongal",
        "name": "Pongal",
        "enabled": True,
        "start_month": 1,
        "start_day": 10,
        "end_month": 1,
        "end_day": 18,
        "lead_days": 14,
        "categories": ["kitchen_products", "home_appliances", "fashion_accessories", "home_improvement"],
        "keywords": [
            "stainless steel cookware festive set",
            "mixer grinder 750W kitchen upgrade",
            "warm LED fairy lights home decor",
            "traditional gift wallet watch combo",
        ],
    },
    {
        "slug": "republic_day",
        "name": "Republic Day",
        "enabled": True,
        "start_month": 1,
        "start_day": 20,
        "end_month": 1,
        "end_day": 28,
        "lead_days": 12,
        "categories": ["electronics", "mobile_accessories", "home_appliances", "office_accessories"],
        "keywords": [
            "bluetooth earbuds sale comparison",
            "65W GaN fast charger travel",
            "cordless vacuum cleaner home deal",
            "ergonomic laptop stand WFH setup",
        ],
    },
    {
        "slug": "summer_essentials",
        "name": "Summer Essentials",
        "enabled": True,
        "start_month": 3,
        "start_day": 15,
        "end_month": 6,
        "end_day": 15,
        "lead_days": 21,
        "categories": ["beauty_personal_care", "home_appliances", "kitchen_products", "fashion_accessories"],
        "keywords": [
            "SPF 50 gel sunscreen humid weather",
            "insulated steel water bottle cold 24h",
            "BLDC energy saving ceiling fan",
            "polarized UV400 sunglasses summer",
        ],
    },
    {
        "slug": "back_to_school",
        "name": "Back-to-School",
        "enabled": True,
        "start_month": 5,
        "start_day": 20,
        "end_month": 7,
        "end_day": 10,
        "lead_days": 21,
        "categories": ["office_accessories", "fashion_accessories", "electronics", "mobile_accessories"],
        "keywords": [
            "waterproof college laptop backpack",
            "rechargeable study desk LED lamp",
            "USB-C hub adapter student laptop",
            "wireless keyboard mouse study combo",
        ],
    },
    {
        "slug": "independence_day",
        "name": "Independence Day",
        "enabled": True,
        "start_month": 8,
        "start_day": 8,
        "end_month": 8,
        "end_day": 18,
        "lead_days": 14,
        "categories": ["electronics", "smart_gadgets", "automotive_accessories", "fitness_products"],
        "keywords": [
            "wireless headphones ANC travel",
            "dual channel car dashcam road trip",
            "20000mAh power bank flight safe",
            "smartwatch AMOLED health tracking",
        ],
    },
    {
        "slug": "diwali",
        "name": "Diwali",
        "enabled": True,
        "start_month": 10,
        "start_day": 15,
        "end_month": 11,
        "end_day": 15,
        "lead_days": 28,
        "categories": ["home_improvement", "kitchen_products", "home_appliances", "electronics", "smart_gadgets"],
        "keywords": [
            "smart LED strip lights festive decor",
            "digital air fryer festive kitchen gift",
            "HEPA air purifier post festive home",
            "wireless earbuds Diwali gift pick",
        ],
    },
    {
        "slug": "christmas",
        "name": "Christmas",
        "enabled": True,
        "start_month": 12,
        "start_day": 1,
        "end_month": 12,
        "end_day": 26,
        "lead_days": 21,
        "categories": ["fashion_accessories", "smart_gadgets", "beauty_personal_care", "electronics"],
        "keywords": [
            "grooming trimmer gift kit men",
            "minimalist watch wallet gift set",
            "portable mini projector movie night",
            "bluetooth speaker holiday gift idea",
        ],
    },
]

_SEASONAL_BY_SLUG = {ev["slug"]: ev for ev in DEFAULT_SEASONAL_EVENTS_V3}


def _safe_date(year: int, month: int, day: int) -> date:
    """Clamp day to valid calendar range (e.g., Feb 28/29 safety)."""
    m = max(1, min(12, int(month)))
    d = max(1, min(31, int(day)))
    for attempt in (d, 30, 29, 28):
        try:
            return date(year, m, attempt)
        except ValueError:
            continue
    return date(year, m, 28)


def evaluate_seasonal_event_phase(event: dict[str, Any], today: date) -> dict[str, Any]:
    """Evaluate whether a seasonal event is active, in advance prep, upcoming, or inactive."""
    enabled = bool(event.get("enabled", True))
    lead_days = max(0, min(60, int(event.get("lead_days", 14) or 0)))
    sm, sd = int(event["start_month"]), int(event["start_day"])
    em, ed = int(event["end_month"]), int(event["end_day"])
    wraps_year = (sm, sd) > (em, ed)

    # Build candidate windows spanning previous, current, and next year
    candidates: list[tuple[date, date]] = []
    for yr in (today.year - 1, today.year, today.year + 1):
        start_d = _safe_date(yr, sm, sd)
        end_d = _safe_date(yr + 1 if wraps_year else yr, em, ed)
        candidates.append((start_d, end_d))

    chosen_start, chosen_end = candidates[1]
    for s, e in candidates:
        if s <= today <= e:
            chosen_start, chosen_end = s, e
            phase = "active" if enabled else "disabled"
            days_until = 0
            break
    else:
        future = [(s, e) for s, e in candidates if s > today]
        chosen_start, chosen_end = min(future, key=lambda pair: pair[0]) if future else candidates[-1]
        days_until = (chosen_start - today).days
        if not enabled:
            phase = "disabled"
        elif days_until <= lead_days:
            phase = "advance_prep"
        elif days_until <= 60:
            phase = "upcoming"
        else:
            phase = "inactive"

    return {
        "phase": phase,
        "is_actionable": phase in ("active", "advance_prep"),
        "days_until_start": max(0, days_until),
        "window_start": chosen_start.isoformat(),
        "window_end": chosen_end.isoformat(),
        "lead_days": lead_days,
    }


def _merge_seasonal_calendar(overrides: dict[str, Any] | None) -> list[dict[str, Any]]:
    ov_map = overrides.get("events", {}) if isinstance(overrides, dict) else {}
    if not isinstance(ov_map, dict):
        ov_map = {}

    merged: list[dict[str, Any]] = []
    for base in DEFAULT_SEASONAL_EVENTS_V3:
        slug = base["slug"]
        custom = ov_map.get(slug) if isinstance(ov_map.get(slug), dict) else {}
        item = {
            **base,
            "enabled": bool(custom.get("enabled", base["enabled"])),
            "lead_days": max(0, min(60, int(custom.get("lead_days", base["lead_days"])))),
            "start_month": max(1, min(12, int(custom.get("start_month", base["start_month"])))),
            "start_day": max(1, min(31, int(custom.get("start_day", base["start_day"])))),
            "end_month": max(1, min(12, int(custom.get("end_month", base["end_month"])))),
            "end_day": max(1, min(31, int(custom.get("end_day", base["end_day"])))),
        }
        if isinstance(custom.get("keywords"), list) and custom["keywords"]:
            item["keywords"] = [str(k).strip()[:120] for k in custom["keywords"] if str(k).strip()][:12]
        merged.append(item)
    return merged


def get_workspace_seasonal_calendar_v3(workspace, *, ref_date: date | None = None) -> list[dict[str, Any]]:
    """Return workspace's configurable Indian festival & seasonal shopping calendar."""
    today = ref_date or timezone.now().astimezone(IST).date()
    log = (
        AuditLog.objects.filter(workspace=workspace, action=_AUDIT_ACTION_V3_CONFIG)
        .order_by("-created_at")
        .first()
    )
    overrides = log.metadata if (log and isinstance(log.metadata, dict)) else {}
    events = _merge_seasonal_calendar(overrides)
    return [{**ev, **evaluate_seasonal_event_phase(ev, today)} for ev in events]


def save_workspace_seasonal_calendar_v3(
    workspace,
    updates: dict[str, Any],
    *,
    actor=None,
) -> list[dict[str, Any]]:
    """Persist per-workspace seasonal calendar overrides via AuditLog (zero migrations)."""
    log = (
        AuditLog.objects.filter(workspace=workspace, action=_AUDIT_ACTION_V3_CONFIG)
        .order_by("-created_at")
        .first()
    )
    current = log.metadata if (log and isinstance(log.metadata, dict)) else {}
    events_map = dict(current.get("events") or {}) if isinstance(current.get("events"), dict) else {}

    incoming_events = updates.get("events")
    if isinstance(incoming_events, list):
        for row in incoming_events:
            if not isinstance(row, dict):
                continue
            slug = str(row.get("slug") or "").strip()
            if slug not in _SEASONAL_BY_SLUG:
                continue
            entry = dict(events_map.get(slug) or {})
            for key in ("enabled", "lead_days", "start_month", "start_day", "end_month", "end_day", "keywords"):
                if key in row:
                    entry[key] = row[key]
            events_map[slug] = entry
    elif isinstance(incoming_events, dict):
        for slug, row in incoming_events.items():
            if slug not in _SEASONAL_BY_SLUG or not isinstance(row, dict):
                continue
            entry = dict(events_map.get(slug) or {})
            for key in ("enabled", "lead_days", "start_month", "start_day", "end_month", "end_day", "keywords"):
                if key in row:
                    entry[key] = row[key]
            events_map[slug] = entry

    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action=_AUDIT_ACTION_V3_CONFIG,
        resource_type="Workspace",
        resource_id=str(workspace.id),
        summary=f"Updated Indian festival & seasonal shopping calendar ({len(events_map)} custom event override(s)).",
        metadata={"events": events_map},
    )
    return get_workspace_seasonal_calendar_v3(workspace)


# ---------------------------------------------------------------------------
# 3. Real Performance Optimization (actual clicks + Instagram reach/impressions)
# ---------------------------------------------------------------------------
def compute_category_performance_v3(workspace) -> dict[str, dict[str, Any]]:
    """Aggregate real tracked clicks, reported conversions, and live Instagram reach/impressions."""
    products = list(Product.objects.filter(workspace=workspace))
    prod_cat = {str(p.id): infer_v2_category_slug(p) for p in products}

    stats: dict[str, dict[str, Any]] = {
        c["slug"]: {
            "category_v2": c["slug"],
            "category_v2_label": c["label"],
            "product_count": 0,
            "tracked_clicks": 0,
            "reported_conversions": 0,
            "ig_live_posts": 0,
            "ig_impressions": 0,
            "ig_reach": 0,
            "has_ig_metrics": False,
            "has_click_data": False,
            "performance_status": "insufficient_data",
            "priority_boost": 0,
        }
        for c in DISCOVERY_V2_CATEGORIES
    }
    for slug in prod_cat.values():
        if slug in stats:
            stats[slug]["product_count"] += 1

    # Actual tracked outbound clicks (max of ClickEvent rows and AffiliateLink.click_count_local per product)
    click_event_counts: dict[str, int] = {}
    for pid in ClickEvent.objects.filter(workspace=workspace).values_list("product_id", flat=True):
        if pid:
            k = str(pid)
            click_event_counts[k] = click_event_counts.get(k, 0) + 1
    link_clicks: dict[str, int] = {}
    for pid, cnt in AffiliateLink.objects.filter(workspace=workspace).values_list("product_id", "click_count_local"):
        if pid:
            k = str(pid)
            link_clicks[k] = max(link_clicks.get(k, 0), int(cnt or 0))
    for pid in set(click_event_counts) | set(link_clicks):
        slug = prod_cat.get(pid)
        if slug in stats:
            c = max(click_event_counts.get(pid, 0), link_clicks.get(pid, 0))
            stats[slug]["tracked_clicks"] += c
            if c > 0:
                stats[slug]["has_click_data"] = True

    # Reported conversions (real CommissionRecord entries only)
    for pid in CommissionRecord.objects.filter(workspace=workspace).values_list("product_id", flat=True):
        if pid:
            slug = prod_cat.get(str(pid))
            if slug in stats:
                stats[slug]["reported_conversions"] += 1

    # Real Instagram live engagement metrics (impressions / reach on non-dry-run PublishedPost)
    for pid, imps, reach in PublishedPost.objects.filter(
        workspace=workspace,
        channel__iexact="instagram",
        is_dry_run=False,
    ).values_list("product_id", "impressions", "reach"):
        slug = prod_cat.get(str(pid)) if pid else None
        if slug not in stats:
            continue
        stats[slug]["ig_live_posts"] += 1
        if imps is not None:
            stats[slug]["ig_impressions"] += int(imps)
            stats[slug]["has_ig_metrics"] = True
        if reach is not None:
            stats[slug]["ig_reach"] += int(reach)
            stats[slug]["has_ig_metrics"] = True

    for row in stats.values():
        has_real = row["has_click_data"] or row["has_ig_metrics"] or row["reported_conversions"] > 0
        if not has_real:
            row["performance_status"] = "insufficient_data"
            row["priority_boost"] = 0
            continue
        row["performance_status"] = "measured"
        click_pts = min(15, row["tracked_clicks"] * 2)
        conv_pts = min(10, row["reported_conversions"] * 5)
        ig_pts = min(10, int((row["ig_reach"] or row["ig_impressions"]) / 200))
        row["priority_boost"] = min(30, click_pts + conv_pts + ig_pts)

    return stats


def _recent_promotion_counts(workspace, days: int = 7) -> dict[str, int]:
    cutoff = timezone.now() - timedelta(days=max(1, int(days)))
    counts: dict[str, int] = {}
    for model_qs in (
        ContentDraft.objects.filter(workspace=workspace, created_at__gte=cutoff).values_list("product_id", flat=True),
        VideoProject.objects.filter(workspace=workspace, created_at__gte=cutoff).values_list("product_id", flat=True),
        ScheduledPost.objects.filter(workspace=workspace, scheduled_for__gte=cutoff)
        .exclude(status=ScheduledPost.Status.SKIPPED)
        .values_list("product_id", flat=True),
    ):
        for pid in model_qs:
            if pid:
                k = str(pid)
                counts[k] = counts.get(k, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# 4. Heuristic Generators (clearly separated from verified Google Trends RSS)
# ---------------------------------------------------------------------------
def _rec_id(workspace_id: str, kind: str, normalized_query: str) -> str:
    return hashlib.sha256(f"{workspace_id}:{kind}:{normalized_query}".encode("utf-8")).hexdigest()[:16]


def generate_seasonal_opportunities_v3(
    workspace,
    *,
    enabled_categories: list[str] | None = None,
    calendar: list[dict[str, Any]] | None = None,
    perf_map: dict[str, dict[str, Any]] | None = None,
    ref_date: date | None = None,
) -> list[dict[str, Any]]:
    """Build seasonal keyword suggestions for active/advance-prep Indian shopping events."""
    cfg = get_workspace_discovery_v2_config(workspace)
    enabled = set(enabled_categories if enabled_categories is not None else cfg["enabled_categories"])
    cal = calendar if calendar is not None else get_workspace_seasonal_calendar_v3(workspace, ref_date=ref_date)
    perf = perf_map if perf_map is not None else compute_category_performance_v3(workspace)

    opps: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ev in cal:
        if ev["phase"] not in ("active", "advance_prep", "upcoming"):
            continue
        ev_cats = [c for c in ev.get("categories", []) if c in enabled]
        if not ev_cats:
            continue
        ev_cats.sort(key=lambda s: perf.get(s, {}).get("priority_boost", 0), reverse=True)
        for idx, kw in enumerate(ev.get("keywords", [])):
            norm = normalize_trend_query(kw)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            cat_slug = ev_cats[idx % len(ev_cats)]
            cat_label = DISCOVERY_V2_CATEGORY_MAP.get(cat_slug, {}).get("label", cat_slug)
            boost = perf.get(cat_slug, {}).get("priority_boost", 0)
            phase_label = (
                "Active event"
                if ev["phase"] == "active"
                else f"Advance prep ({ev['days_until_start']}d before {ev['name']})"
                if ev["phase"] == "advance_prep"
                else f"Upcoming ({ev['days_until_start']}d away)"
            )
            opps.append(
                {
                    "opportunity_id": _rec_id(str(workspace.id), "seasonal", norm),
                    "query": kw,
                    "normalized_query": norm,
                    "category_v2": cat_slug,
                    "category_v2_label": cat_label,
                    "event_slug": ev["slug"],
                    "event_name": ev["name"],
                    "event_phase": ev["phase"],
                    "days_until_start": ev["days_until_start"],
                    "window_start": ev["window_start"],
                    "window_end": ev["window_end"],
                    "evidence_type": "seasonal_heuristic",
                    "evidence_label": "Seasonal heuristic suggestion (not verified trend data)",
                    "is_verified_trend": False,
                    "sales_verified": False,
                    "priority_score": (40 if ev["phase"] == "active" else 30 if ev["phase"] == "advance_prep" else 15) + boost,
                    "recommendation_reason": (
                        f"{phase_label} — heuristic keyword suggestion for {cat_label}. "
                        f"{'Boosted by measured category clicks/Instagram reach.' if boost > 0 else 'No measured category performance data yet.'}"
                    ),
                    "amazon_search_url": build_amazon_india_search_url(kw),
                    "asin": None,
                    "affiliate_link_required": True,
                    "identity_verified": False,
                    "media_verified": False,
                    "content_generation_blocked": True,
                }
            )
    opps.sort(key=lambda r: (r["event_phase"] == "active", r["event_phase"] == "advance_prep", r["priority_score"]), reverse=True)
    return opps


def generate_category_keywords_v3(
    workspace,
    *,
    enabled_categories: list[str] | None = None,
    perf_map: dict[str, dict[str, Any]] | None = None,
    per_category_limit: int = 3,
) -> list[dict[str, Any]]:
    """Generate heuristic product research keywords across all enabled categories (all 11 supported)."""
    cfg = get_workspace_discovery_v2_config(workspace)
    enabled = set(enabled_categories if enabled_categories is not None else cfg["enabled_categories"])
    perf = perf_map if perf_map is not None else compute_category_performance_v3(workspace)

    items: list[dict[str, Any]] = []
    ordered_cats = sorted(
        [c for c in DISCOVERY_V2_CATEGORIES if c["slug"] in enabled],
        key=lambda c: perf.get(c["slug"], {}).get("priority_boost", 0),
        reverse=True,
    )
    for cat in ordered_cats:
        slug = cat["slug"]
        cat_perf = perf.get(slug, {})
        boost = int(cat_perf.get("priority_boost", 0))
        kws = CATEGORY_RESEARCH_KEYWORDS_V3.get(slug, [])[: max(1, per_category_limit)]
        for kw in kws:
            norm = normalize_trend_query(kw)
            reason = (
                f"Heuristic keyword for {cat['label']} — prioritized by {cat_perf.get('tracked_clicks', 0)} tracked click(s)"
                + (f" and {cat_perf.get('ig_reach', 0)} Instagram reach." if cat_perf.get("has_ig_metrics") else ".")
                if boost > 0
                else f"Heuristic category research suggestion for {cat['label']} (not verified trend data)."
            )
            items.append(
                {
                    "opportunity_id": _rec_id(str(workspace.id), "category", norm),
                    "query": kw,
                    "normalized_query": norm,
                    "category_v2": slug,
                    "category_v2_label": cat["label"],
                    "evidence_type": "heuristic_suggestion",
                    "evidence_label": "Category heuristic suggestion (not verified trend data)",
                    "is_verified_trend": False,
                    "sales_verified": False,
                    "priority_score": 10 + boost,
                    "category_performance_status": cat_perf.get("performance_status", "insufficient_data"),
                    "recommendation_reason": reason,
                    "amazon_search_url": build_amazon_india_search_url(kw),
                    "asin": None,
                    "affiliate_link_required": True,
                    "identity_verified": False,
                    "media_verified": False,
                    "content_generation_blocked": True,
                }
            )
    return items


# ---------------------------------------------------------------------------
# 5. Daily Telegram Recommendations (strict 10/day cap per workspace IST day)
# ---------------------------------------------------------------------------
def get_telegram_daily_quota_status_v3(workspace) -> dict[str, Any]:
    now_ist = timezone.now().astimezone(IST)
    start_ist = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)
    sent_today = AuditLog.objects.filter(
        workspace=workspace,
        action=_AUDIT_ACTION_V3_TELEGRAM,
        created_at__gte=start_ist,
    ).count()
    return {
        "daily_cap": DAILY_TELEGRAM_RECOMMENDATION_CAP,
        "sent_today": sent_today,
        "remaining_today": max(0, DAILY_TELEGRAM_RECOMMENDATION_CAP - sent_today),
        "date_ist": now_ist.date().isoformat(),
    }


def format_research_v3_telegram_message(rec: dict[str, Any]) -> str:
    """Honest Telegram recommendation message with keyword, category, reason & Amazon search link."""
    ev_header = (
        "Verified Google Trends RSS (search interest only — NOT verified sales)"
        if rec.get("is_verified_trend")
        else f"{rec.get('evidence_label', 'Heuristic suggestion')} (NOT verified trend or sales data)"
    )
    return (
        f"Research Opportunity V3\n"
        f"Signal: {ev_header}\n\n"
        f"Keyword: {rec['query']}\n"
        f"Category: {rec.get('category_v2_label') or 'General'}\n"
        f"Why: {rec.get('recommendation_reason', '')}\n"
        f"Amazon Search: {rec['amazon_search_url']}\n\n"
        f"Next step: Choose a real product listing, submit your manual product-specific "
        f"affiliate link, and attach authorized media before content generation."
    )


def build_combined_daily_recommendations_v3(
    workspace,
    *,
    live_trends: list[dict[str, Any]] | None = None,
    seasonal_opps: list[dict[str, Any]] | None = None,
    category_keywords: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Combine verified Google Trends RSS + seasonal + category heuristics (verified ranked first)."""
    lt = live_trends if live_trends is not None else list_workspace_trend_opportunities(workspace)
    so = seasonal_opps if seasonal_opps is not None else generate_seasonal_opportunities_v3(workspace)
    ck = category_keywords if category_keywords is not None else generate_category_keywords_v3(workspace)

    combined: list[dict[str, Any]] = []
    seen: set[str] = set()

    for opp in lt:
        routing = opp.get("routing", "accepted")
        conf = opp.get("intent_confidence", "high")
        if opp.get("telegram_eligible") is False or routing != "accepted" or conf != "high":
            continue
        norm = normalize_trend_query(opp.get("query"))
        if not norm or norm in seen:
            continue
        seen.add(norm)
        combined.append(
            {
                **opp,
                "is_verified_trend": True,
                "evidence_label": "Verified Google Trends RSS (search interest only — not sales)",
                "recommendation_reason": (
                    f"Trending search query in India ({opp.get('approx_traffic_label') or 'traffic range unavailable'}). "
                    f"High-confidence shopping intent ({opp.get('intent_score', 0)}/100). "
                    "Search interest only — NOT verified product sales."
                ),
            }
        )

    for opp in so:
        if opp.get("event_phase") not in ("active", "advance_prep"):
            continue
        if opp["normalized_query"] in seen:
            continue
        seen.add(opp["normalized_query"])
        combined.append(opp)

    for kw in ck:
        if kw["normalized_query"] in seen:
            continue
        seen.add(kw["normalized_query"])
        combined.append(kw)

    return combined


def send_daily_research_v3_telegram_batch(
    workspace,
    *,
    actor=None,
    max_to_send: int = DAILY_TELEGRAM_RECOMMENDATION_CAP,
) -> dict[str, Any]:
    """Send up to 10 deduplicated daily research opportunity alerts per workspace per IST day."""
    quota = get_telegram_daily_quota_status_v3(workspace)
    allowed = min(quota["remaining_today"], max(0, min(DAILY_TELEGRAM_RECOMMENDATION_CAP, int(max_to_send))))
    if allowed == 0:
        return {
            "ok": True,
            "sent": 0,
            "delivered_telegram": 0,
            "skipped_cap": True,
            "quota": quota,
            "reason": f"Daily Telegram recommendation cap ({DAILY_TELEGRAM_RECOMMENDATION_CAP}/day) reached.",
        }

    cutoff = timezone.now() - timedelta(hours=TELEGRAM_REC_DEDUP_HOURS)
    recent_keys = set(
        str(log.resource_id or "")
        for log in AuditLog.objects.filter(
            workspace=workspace,
            action=_AUDIT_ACTION_V3_TELEGRAM,
            created_at__gte=cutoff,
        )
    )

    candidates = build_combined_daily_recommendations_v3(workspace)
    sent = 0
    delivered_count = 0
    for rec in candidates:
        if sent >= allowed:
            break
        # Strictly suppress non-high-confidence or manual-review verified-trend alerts from Telegram
        if rec.get("is_verified_trend") and (
            rec.get("routing", "accepted") != "accepted"
            or rec.get("intent_confidence", "high") != "high"
            or rec.get("telegram_eligible") is False
        ):
            continue
        key = str(rec.get("opportunity_id") or _rec_id(str(workspace.id), "v3", rec.get("normalized_query", "")))
        if key in recent_keys:
            continue
        recent_keys.add(key)
        text = format_research_v3_telegram_message(rec)
        delivered = False
        try:
            delivered = bool(send_workspace_telegram_message(workspace, text))
        except Exception:
            delivered = False
        Notification.objects.create(
            workspace=workspace,
            event_type="product.research_v3_recommendation",
            severity=Notification.Severity.INFO,
            title=f"Research V3: {str(rec.get('query', ''))[:72]}",
            message=text,
            delivered_telegram=delivered,
        )
        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action=_AUDIT_ACTION_V3_TELEGRAM,
            resource_type="ResearchOpportunityV3",
            resource_id=key,
            summary=f"Research V3 recommendation '{str(rec.get('query', ''))[:60]}' ({rec.get('evidence_type')}).",
            metadata={
                "query": rec.get("query"),
                "category_v2": rec.get("category_v2"),
                "evidence_type": rec.get("evidence_type"),
                "is_verified_trend": bool(rec.get("is_verified_trend")),
                "delivered_telegram": delivered,
            },
        )
        sent += 1
        if delivered:
            delivered_count += 1

    return {
        "ok": True,
        "sent": sent,
        "delivered_telegram": delivered_count,
        "skipped_cap": False,
        "quota": get_telegram_daily_quota_status_v3(workspace),
    }


# ---------------------------------------------------------------------------
# 6. Full Research V3 Overview Builder (powers the 5 Discovery UI tabs)
# ---------------------------------------------------------------------------
def build_research_v3_overview(
    workspace,
    *,
    category_slug: str = "",
    ref_date: date | None = None,
) -> dict[str, Any]:
    """Assemble live Research V3 dashboard payload with zero fabricated data."""
    v2 = build_discovery_v2_overview(workspace, category_slug=category_slug)
    enabled_cats = v2["config"]["enabled_categories"]
    perf_map = compute_category_performance_v3(workspace)
    promo_counts = _recent_promotion_counts(workspace, days=int(v2["config"]["dedup_content_window_days"]))
    calendar = get_workspace_seasonal_calendar_v3(workspace, ref_date=ref_date)

    filter_cats = [category_slug] if (category_slug and category_slug != "all") else enabled_cats
    live_trends = [
        {
            **t,
            "is_verified_trend": True,
            "evidence_label": "Verified Google Trends RSS (search interest only — not sales)",
            "recommendation_reason": (
                f"Trending search query in India ({t.get('approx_traffic_label') or 'traffic range unavailable'}). "
                "Search interest only — NOT verified product sales."
            ),
        }
        for t in (v2.get("trend_opportunities") or [])
    ]
    seasonal_opps = generate_seasonal_opportunities_v3(
        workspace,
        enabled_categories=filter_cats,
        calendar=calendar,
        perf_map=perf_map,
        ref_date=ref_date,
    )
    recommended_keywords = generate_category_keywords_v3(
        workspace,
        enabled_categories=filter_cats,
        perf_map=perf_map,
        per_category_limit=3,
    )

    # Real Instagram engagement per product (non-dry-run PublishedPost only)
    ig_by_product: dict[str, dict[str, int]] = {}
    for pid, imps, reach in PublishedPost.objects.filter(
        workspace=workspace,
        channel__iexact="instagram",
        is_dry_run=False,
    ).values_list("product_id", "impressions", "reach"):
        if not pid:
            continue
        k = str(pid)
        slot = ig_by_product.setdefault(k, {"posts": 0, "impressions": 0, "reach": 0, "has_metrics": 0})
        slot["posts"] += 1
        if imps is not None:
            slot["impressions"] += int(imps)
            slot["has_metrics"] = 1
        if reach is not None:
            slot["reach"] += int(reach)
            slot["has_metrics"] = 1

    # Top Performing Products — sorted honestly by REAL clicks, Instagram reach, and anti-repetition
    top_performing: list[dict[str, Any]] = []
    for card in v2["products"]:
        if card["bucket"] == "rejected":
            continue
        pid = card["id"]
        ig = ig_by_product.get(pid, {"posts": 0, "impressions": 0, "reach": 0, "has_metrics": 0})
        recent_count = promo_counts.get(pid, 0)
        repetitive = recent_count >= 2
        real_score = (card["click_count_local"] * 5) + (ig["reach"] // 50) + (ig["impressions"] // 100)
        if card["click_count_local"] > 0 or ig["has_metrics"] or card["bucket"] == "ready_for_content":
            top_performing.append(
                {
                    **card,
                    "ig_posts": ig["posts"],
                    "ig_impressions": ig["impressions"] if ig["has_metrics"] else None,
                    "ig_reach": ig["reach"] if ig["has_metrics"] else None,
                    "recent_promotion_count": recent_count,
                    "repetitive_promotion_warning": repetitive,
                    "performance_measured": bool(card["click_count_local"] > 0 or ig["has_metrics"]),
                    "performance_rank_score": real_score - (10 if repetitive else 0),
                }
            )
    top_performing.sort(
        key=lambda c: (1 if c["performance_measured"] else 0, c["performance_rank_score"], c["click_count_local"]),
        reverse=True,
    )

    affiliate_links_required = [c for c in v2["products"] if c["bucket"] == "affiliate_link_required"]
    manual_review_trends = [
        t
        for t in list_workspace_trend_opportunities(
            workspace, include_manual_review=True, include_rejected=False
        )
        if t.get("routing") == "manual_review"
    ]

    return {
        "version": "research_v3",
        "workspace_id": v2["workspace_id"],
        "google_trends_health": v2.get("google_trends_health") or get_google_trends_feed_health(workspace),
        "live_trends": live_trends,
        "manual_review_trends": manual_review_trends,
        "seasonal_calendar": calendar,
        "seasonal_opportunities": seasonal_opps,
        "recommended_keywords": recommended_keywords,
        "top_performing_products": top_performing,
        "affiliate_links_required": affiliate_links_required,
        "category_performance": list(perf_map.values()),
        "telegram_daily_quota": get_telegram_daily_quota_status_v3(workspace),
        "safeguards": {
            **v2["safeguards"],
            "heuristics_clearly_labeled": True,
            "contextual_shopping_intent_enabled": True,
            "high_confidence_only_telegram": True,
            "no_fabricated_asins": True,
            "no_fabricated_prices": True,
            "no_fabricated_sales": True,
            "no_fabricated_media_rights": True,
            "daily_telegram_cap_10": True,
            "daily_image_quota": v2["config"]["daily_image_quota"],
            "daily_reel_quota": v2["config"]["daily_reel_quota"],
        },
    }
