"""Regression tests for Contextual Shopping-Intent Classification Engine."""
from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, User, Workspace, WorkspaceMember
from apps.commerce.discovery_v2 import DISCOVERY_V2_CATEGORIES
from apps.commerce.google_trends_rss import (
    _AUDIT_ACTION_OPPORTUNITY,
    list_workspace_trend_opportunities,
    reclassify_workspace_trend_opportunities,
    send_trend_opportunity_telegram,
)
from apps.commerce.models import AffiliateNetwork, Product
from apps.commerce.research_v3 import build_combined_daily_recommendations_v3
from apps.commerce.shopping_intent import classify_shopping_intent

pytestmark = pytest.mark.django_db


def _make_ws(slug: str = "intent-ws"):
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
    net, _ = AffiliateNetwork.objects.get_or_create(slug="amazon", defaults={"name": "Amazon India"})
    return owner, viewer, ws, net


@pytest.mark.parametrize(
    "query,headline",
    [
        ("reporter tv", ""),
        ("reporter tv", "Breaking news live updates from Kerala"),
        ("live cricket", ""),
        ("breaking news", ""),
        ("IND vs AUS live cricket score", "Playing XI and match highlights"),
        ("Mumbai weather cyclone forecast", "IMD red alert heavy rain"),
        ("tv9 live news channel", "Press conference broadcast"),
        ("actor movie review", "Box office collection after trailer released"),
        ("minister election rally", "Lok Sabha parliament speech"),
        ("sensex nifty stock price", "Shares fall on RBI update"),
    ],
)
def test_rejects_news_media_sports_politics_and_entertainment(query, headline):
    res = classify_shopping_intent(query, news_headline=headline, categories=DISCOVERY_V2_CATEGORIES)
    assert res["routing"] == "rejected"
    assert res["is_product_related"] is False
    assert res["telegram_eligible"] is False
    assert res["category_v2"] is None


@pytest.mark.parametrize(
    "query,headline,expected_cat",
    [
        ("43 inch smart TV", "", "electronics"),
        ("43 inch smart TV", "43 inch smart TV price in India starting at Rs 21999 on Amazon", "electronics"),
        ("wireless earbuds", "", "electronics"),
        ("10000mAh power bank", "", "mobile_accessories"),
        ("portable blender", "", "kitchen_products"),
        ("boat earbuds pro", "Boat earbuds pro price and specs in India", "electronics"),
        ("stainless electric kettle", "", "kitchen_products"),
        ("Sony WH-1000XM5 headphones", "Price in India and review", "electronics"),
    ],
)
def test_accepts_genuine_high_confidence_product_keywords(query, headline, expected_cat):
    res = classify_shopping_intent(query, news_headline=headline, categories=DISCOVERY_V2_CATEGORIES)
    assert res["routing"] == "accepted"
    assert res["is_product_related"] is True
    assert res["intent_confidence"] == "high"
    assert res["telegram_eligible"] is True
    assert res["category_v2"] == expected_cat


@pytest.mark.parametrize(
    "query,headline",
    [
        ("smart tv", ""),
        ("earbuds", ""),
        ("blender", ""),
        ("wireless earbuds arrest", "Police arrested man over fake earbuds"),
    ],
)
def test_routes_ambiguous_or_conflicting_trends_to_manual_review(query, headline):
    res = classify_shopping_intent(query, news_headline=headline, categories=DISCOVERY_V2_CATEGORIES)
    assert res["routing"] == "manual_review"
    assert res["needs_manual_review"] is True
    assert res["is_product_related"] is False
    assert res["telegram_eligible"] is False


def test_rss_context_distinguishes_media_from_commerce():
    media = classify_shopping_intent("tv debate live", news_headline="News channel broadcast anchor")
    assert media["rss_context"] == "media_news"
    assert media["routing"] == "rejected"

    commerce = classify_shopping_intent(
        "43 inch smart TV",
        news_headline="Price in India with bank offer available on Amazon",
    )
    assert commerce["rss_context"] == "commerce"
    assert commerce["routing"] == "accepted"
    assert commerce["intent_confidence"] == "high"


def test_telegram_blocks_non_high_confidence_opportunities():
    _, _, ws, _ = _make_ws("intent-tg")
    ambiguous = {
        "opportunity_id": "opp-ambig",
        "query": "smart tv",
        "routing": "manual_review",
        "intent_confidence": "moderate",
        "telegram_eligible": False,
        "category_v2_label": "Electronics",
        "amazon_search_url": "https://www.amazon.in/s?k=smart+tv",
    }
    with patch("apps.commerce.google_trends_rss.send_workspace_telegram_message") as mock_tg:
        res = send_trend_opportunity_telegram(ws, ambiguous)
        assert res["skipped"] is True
        mock_tg.assert_not_called()

    combined = build_combined_daily_recommendations_v3(
        ws,
        live_trends=[ambiguous],
        seasonal_opps=[],
        category_keywords=[],
    )
    assert combined == []


def test_reclassify_legacy_reporter_tv_without_deleting_verified_products():
    owner, viewer, ws, net = _make_ws("intent-reclass")
    verified_prod = Product.objects.create(
        workspace=ws,
        network=net,
        title="LG 43 inch 4K Smart LED TV",
        merchant="Amazon India",
        category=Product.Category.ELECTRONICS,
        source_url="https://www.amazon.in/dp/B09G9BL5CP",
        affiliate_url="https://www.amazon.in/dp/B09G9BL5CP?tag=real-21",
        current_price=Decimal("28990.00"),
        status=Product.Status.APPROVED,
        verified_at=timezone.now(),
    )
    AuditLog.objects.create(
        workspace=ws,
        actor=owner,
        action=_AUDIT_ACTION_OPPORTUNITY,
        resource_type="TrendOpportunity",
        resource_id="opp-reporter-tv",
        summary="Legacy false positive",
        metadata={
            "opportunity_id": "opp-reporter-tv",
            "query": "reporter tv",
            "normalized_query": "reporter tv",
            "category_v2": "electronics",
            "category_v2_label": "Electronics",
            "news_headline": "Reporter TV live news updates",
        },
    )
    AuditLog.objects.create(
        workspace=ws,
        actor=owner,
        action=_AUDIT_ACTION_OPPORTUNITY,
        resource_type="TrendOpportunity",
        resource_id="opp-43-tv",
        summary="Genuine product trend",
        metadata={
            "opportunity_id": "opp-43-tv",
            "query": "43 inch smart TV",
            "normalized_query": "43 inch smart tv",
            "category_v2": "electronics",
            "category_v2_label": "Electronics",
            "news_headline": "43 inch smart TV price in India on Amazon",
        },
    )

    res = reclassify_workspace_trend_opportunities(ws, actor=owner)
    assert res["ok"] is True
    assert res["scanned"] == 2
    assert res["rejected"] == 1
    assert res["accepted"] == 1
    assert res["verified_products_touched"] is False
    assert Product.objects.filter(id=verified_prod.id).exists()

    active = list_workspace_trend_opportunities(ws)
    assert [r["query"] for r in active] == ["43 inch smart TV"]

    # RBAC check on API endpoint
    client = APIClient()
    client.force_authenticate(user=viewer)
    forbidden = client.post("/api/v1/commerce/discovery/v2/google-trends/reclassify/", {"workspace": str(ws.id)}, format="json")
    assert forbidden.status_code == 403

    client.force_authenticate(user=owner)
    ok_resp = client.post("/api/v1/commerce/discovery/v2/google-trends/reclassify/", {"workspace": str(ws.id)}, format="json")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["ok"] is True
    assert ok_resp.json()["verified_products_touched"] is False
