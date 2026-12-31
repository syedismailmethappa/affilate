"""Regression tests for Intelligent Product Research V3.

Zero-migration design verified against existing AffiliatePilot AI models:
User, Workspace, WorkspaceMember, AffiliateNetwork, Product, AffiliateLink,
ClickEvent, PublishedPost, ContentDraft, AuditLog, Notification.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, User, Workspace, WorkspaceMember
from apps.analytics.models import ClickEvent, Notification
from apps.automation.models import PublishedPost
from apps.commerce.discovery_v2 import DISCOVERY_V2_CATEGORIES
from apps.commerce.models import AffiliateLink, AffiliateNetwork, Product
from apps.commerce.research_v3 import (
    CATEGORY_RESEARCH_KEYWORDS_V3,
    DAILY_TELEGRAM_RECOMMENDATION_CAP,
    DEFAULT_SEASONAL_EVENTS_V3,
    build_research_v3_overview,
    compute_category_performance_v3,
    evaluate_seasonal_event_phase,
    format_research_v3_telegram_message,
    generate_category_keywords_v3,
    generate_seasonal_opportunities_v3,
    get_telegram_daily_quota_status_v3,
    get_workspace_seasonal_calendar_v3,
    save_workspace_seasonal_calendar_v3,
    send_daily_research_v3_telegram_batch,
)
from apps.content.models import ContentDraft

REQUIRED_EVENTS = {
    "new_year",
    "pongal",
    "republic_day",
    "summer_essentials",
    "back_to_school",
    "independence_day",
    "diwali",
    "christmas",
}


def _make_ws(slug: str):
    owner = User.objects.create_user(email=f"owner-{slug}@example.com", password="Password123!")
    viewer = User.objects.create_user(email=f"viewer-{slug}@example.com", password="Password123!")
    ws = Workspace.objects.create(
        name=f"WS {slug}",
        slug=slug,
        owner=owner,
        automation_enabled=True,
        global_pause=False,
    )
    WorkspaceMember.objects.create(workspace=ws, user=owner, role=WorkspaceMember.Role.OWNER, is_active=True)
    WorkspaceMember.objects.create(workspace=ws, user=viewer, role=WorkspaceMember.Role.VIEWER, is_active=True)
    net, _ = AffiliateNetwork.objects.get_or_create(slug="amazon", defaults={"name": "Amazon Associates"})
    return owner, viewer, ws, net


def test_all_11_categories_and_8_seasonal_events_configured():
    cat_slugs = {c["slug"] for c in DISCOVERY_V2_CATEGORIES}
    assert len(cat_slugs) == 11
    assert set(CATEGORY_RESEARCH_KEYWORDS_V3.keys()) == cat_slugs
    for slug, kws in CATEGORY_RESEARCH_KEYWORDS_V3.items():
        assert len(kws) >= 4, f"Category {slug} needs research keywords"

    ev_slugs = {e["slug"] for e in DEFAULT_SEASONAL_EVENTS_V3}
    assert ev_slugs == REQUIRED_EVENTS


def test_seasonal_phase_year_wrap_and_advance_prep():
    ev_by_slug = {e["slug"]: e for e in DEFAULT_SEASONAL_EVENTS_V3}
    ny = ev_by_slug["new_year"]
    assert evaluate_seasonal_event_phase(ny, date(2026, 12, 31))["phase"] == "active"
    assert evaluate_seasonal_event_phase(ny, date(2027, 1, 3))["phase"] == "active"
    assert evaluate_seasonal_event_phase(ny, date(2026, 12, 10))["phase"] == "advance_prep"

    pongal = ev_by_slug["pongal"]
    assert evaluate_seasonal_event_phase(pongal, date(2026, 12, 31))["phase"] == "advance_prep"
    assert evaluate_seasonal_event_phase(pongal, date(2027, 1, 14))["phase"] == "active"

    diwali = ev_by_slug["diwali"]
    assert evaluate_seasonal_event_phase(diwali, date(2026, 10, 1))["phase"] == "advance_prep"
    disabled_diwali = {**diwali, "enabled": False}
    assert evaluate_seasonal_event_phase(disabled_diwali, date(2026, 10, 20))["phase"] == "disabled"


@pytest.mark.django_db
def test_heuristics_labeling_performance_boost_and_anti_repetition():
    owner, _, ws, net = _make_ws("ws-v3-perf")
    p_hot = Product.objects.create(
        workspace=ws,
        network=net,
        title="Insulated Steel Water Bottle 1L",
        merchant="Amazon India",
        category=Product.Category.HOME_KITCHEN,
        description="Vacuum insulated stainless flask.",
        current_price=Decimal("799.00"),
        source_url="https://www.amazon.in/dp/B08EXAMPLE1",
        affiliate_url="https://www.amazon.in/dp/B08EXAMPLE1?tag=owner-21",
        status=Product.Status.APPROVED,
    )
    link = AffiliateLink.objects.create(
        workspace=ws,
        product=p_hot,
        network=net,
        short_code="v3hot1",
        destination_url=p_hot.affiliate_url,
        click_count_local=4,
    )
    ClickEvent.objects.create(workspace=ws, product=p_hot, affiliate_link=link)
    PublishedPost.objects.create(
        workspace=ws,
        product=p_hot,
        channel="instagram",
        platform_post_id="ig-live-1",
        impressions=1200,
        reach=850,
        is_dry_run=False,
    )
    # Create 2 recent drafts to trigger anti-repetition warning
    for i in range(2):
        ContentDraft.objects.create(
            workspace=ws,
            product=p_hot,
            language="en",
            short_caption=f"Draft {i}",
        )

    perf = compute_category_performance_v3(ws)
    assert perf["kitchen_products"]["performance_status"] == "measured"
    assert perf["kitchen_products"]["tracked_clicks"] >= 4
    assert perf["kitchen_products"]["ig_reach"] == 850
    assert perf["kitchen_products"]["priority_boost"] > 0
    assert perf["automotive_accessories"]["performance_status"] == "insufficient_data"
    assert perf["automotive_accessories"]["priority_boost"] == 0

    kws = generate_category_keywords_v3(ws, perf_map=perf, per_category_limit=2)
    assert len(kws) == 22  # 11 categories * 2 keywords
    assert kws[0]["category_v2"] == "kitchen_products"  # boosted by real clicks + IG reach
    for row in kws:
        assert row["evidence_type"] == "heuristic_suggestion"
        assert row["is_verified_trend"] is False
        assert row["sales_verified"] is False
        assert row["asin"] is None
        assert row["content_generation_blocked"] is True
        assert row["amazon_search_url"].startswith("https://www.amazon.in/s?k=")
        assert "tag=" not in row["amazon_search_url"]

    seasonal = generate_seasonal_opportunities_v3(ws, ref_date=date(2026, 12, 31))
    assert len(seasonal) > 0
    assert all(r["evidence_type"] == "seasonal_heuristic" for r in seasonal)
    assert all(r["is_verified_trend"] is False and r["sales_verified"] is False for r in seasonal)

    ov = build_research_v3_overview(ws, ref_date=date(2026, 12, 31))
    assert ov["safeguards"]["heuristics_clearly_labeled"] is True
    assert ov["safeguards"]["daily_telegram_cap_10"] is True
    assert ov["safeguards"]["daily_image_quota"] == 6
    assert ov["safeguards"]["daily_reel_quota"] == 2
    top_row = ov["top_performing_products"][0]
    assert top_row["id"] == str(p_hot.id)
    assert top_row["ig_reach"] == 850
    assert top_row["repetitive_promotion_warning"] is True

    # Configurable calendar override persists via AuditLog
    save_workspace_seasonal_calendar_v3(ws, {"events": [{"slug": "diwali", "enabled": False, "lead_days": 30}]}, actor=owner)
    cal = {e["slug"]: e for e in get_workspace_seasonal_calendar_v3(ws, ref_date=date(2026, 10, 20))}
    assert cal["diwali"]["enabled"] is False
    assert cal["diwali"]["lead_days"] == 30
    assert cal["diwali"]["phase"] == "disabled"


@pytest.mark.django_db
def test_daily_telegram_cap_10_dedup_rbac_and_isolation():
    owner, viewer, ws, _ = _make_ws("ws-v3-tg")
    other_owner, _, other_ws, _ = _make_ws("ws-v3-other")

    with patch("apps.commerce.research_v3.send_workspace_telegram_message", return_value=True) as mock_tg:
        batch1 = send_daily_research_v3_telegram_batch(ws, actor=owner, max_to_send=25)
    assert batch1["ok"] is True
    assert batch1["sent"] == DAILY_TELEGRAM_RECOMMENDATION_CAP
    assert batch1["delivered_telegram"] == 10
    assert mock_tg.call_count == 10
    first_msg = mock_tg.call_args_list[0][0][1]
    assert "https://www.amazon.in/s?k=" in first_msg
    assert "NOT verified" in first_msg

    # Second send on same IST day is strictly capped at 10/10
    with patch("apps.commerce.research_v3.send_workspace_telegram_message", return_value=True) as mock_tg_2:
        batch2 = send_daily_research_v3_telegram_batch(ws, actor=owner, max_to_send=10)
    assert batch2["sent"] == 0
    assert batch2["skipped_cap"] is True
    assert mock_tg_2.call_count == 0
    assert get_telegram_daily_quota_status_v3(ws)["sent_today"] == 10
    assert get_telegram_daily_quota_status_v3(other_ws)["sent_today"] == 0

    # Message helper check
    formatted = format_research_v3_telegram_message(
        {
            "query": "cordless car vacuum cleaner",
            "category_v2_label": "Automotive Accessories",
            "is_verified_trend": False,
            "evidence_label": "Category heuristic suggestion",
            "recommendation_reason": "Heuristic pick",
            "amazon_search_url": "https://www.amazon.in/s?k=cordless+car+vacuum+cleaner",
        }
    )
    assert "manual product-specific affiliate link" in formatted.lower()

    # API RBAC, validation & workspace isolation
    client = APIClient()
    client.force_authenticate(user=viewer)
    assert client.patch("/api/v1/commerce/discovery/v3/calendar/", {"workspace": str(ws.id), "events": []}, format="json").status_code == 403
    assert client.post("/api/v1/commerce/discovery/v3/telegram-send/", {"workspace": str(ws.id)}, format="json").status_code == 403

    client.force_authenticate(user=other_owner)
    assert client.get(f"/api/v1/commerce/discovery/v3/overview/?workspace={ws.id}").status_code in (403, 404)

    client.force_authenticate(user=owner)
    assert client.post(
        "/api/v1/commerce/discovery/v3/telegram-send/",
        {"workspace": str(ws.id), "max_to_send": "invalid"},
        format="json",
    ).status_code == 400
    ov = client.get(f"/api/v1/commerce/discovery/v3/overview/?workspace={ws.id}")
    assert ov.status_code == 200
    assert ov["Cache-Control"] == "no-store"
    assert len(ov.data["seasonal_calendar"]) == 8
    assert Notification.objects.filter(workspace=ws, event_type="product.research_v3_recommendation").count() == 10
    assert AuditLog.objects.filter(workspace=ws, action="product.research_v3.telegram_recommendation").count() == 10
