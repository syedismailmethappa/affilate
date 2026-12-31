"""Comprehensive regression tests for Intelligent Trending Product Discovery V2.

Zero-migration design verified against existing AffiliatePilot AI models:
User, Workspace, WorkspaceMember, BrandKit, AffiliateNetwork, Product,
ProductMedia, AffiliateLink, NotificationChannel, Notification, AuditLog.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, User, Workspace, WorkspaceMember
from apps.analytics.models import Notification, NotificationChannel
from apps.commerce.discovery_v2 import (
    DEFAULT_RESEARCH_SLOTS_IST,
    DISCOVERY_V2_CATEGORIES,
    TREND_SCORE_WEIGHTS,
    build_discovery_v2_overview,
    classify_product_bucket,
    compute_next_research_slot_ist,
    compute_trend_opportunity_score_v2,
    get_due_research_slot_ist,
    get_workspace_discovery_v2_config,
    infer_v2_category_slug,
    process_telegram_link_command,
    run_product_research_v2,
    save_workspace_discovery_v2_config,
    send_affiliate_link_request_telegram,
    submit_owner_affiliate_link,
    validate_affiliate_link_matches_product,
    verify_media_identity_and_quality,
)
from apps.commerce.models import AffiliateNetwork, Product, ProductMedia

IST = ZoneInfo("Asia/Kolkata")


def _make_workspace(slug: str = "ws-v2"):
    owner = User.objects.create_user(email=f"owner-{slug}@example.com", password="Password123!")
    viewer = User.objects.create_user(email=f"viewer-{slug}@example.com", password="Password123!")
    ws = Workspace.objects.create(
        name=f"Workspace {slug}",
        slug=slug,
        owner=owner,
        automation_enabled=True,
        global_pause=False,
        preferred_categories=["electronics"],
    )
    WorkspaceMember.objects.create(workspace=ws, user=owner, role=WorkspaceMember.Role.OWNER, is_active=True)
    WorkspaceMember.objects.create(workspace=ws, user=viewer, role=WorkspaceMember.Role.VIEWER, is_active=True)
    net, _ = AffiliateNetwork.objects.get_or_create(slug="amazon", defaults={"name": "Amazon Associates"})
    return owner, viewer, ws, net


def _make_product(ws, net, **overrides):
    defaults = {
        "workspace": ws,
        "network": net,
        "title": "Boat Wireless Bluetooth Earbuds Pro",
        "merchant": "Amazon India",
        "category": Product.Category.ELECTRONICS,
        "description": "40 hour battery life, USB-C fast charging, ENC dual mic, IPX5 water resistant.",
        "current_price": Decimal("1499.00"),
        "source_url": "https://www.amazon.in/dp/B09V3KXJPB",
        "affiliate_url": "https://www.amazon.in/dp/B09V3KXJPB?tag=owner-21",
        "status": Product.Status.APPROVED,
        "availability": Product.Availability.IN_STOCK,
        "verified_at": timezone.now(),
        "external_sku": "B09V3KXJPB",
    }
    defaults.update(overrides)
    return Product.objects.create(**defaults)


@pytest.mark.django_db
def test_eleven_categories_and_persistence():
    _, _, ws, _ = _make_workspace("cats-v2")
    assert len(DISCOVERY_V2_CATEGORIES) == 11
    expected_slugs = {
        "electronics",
        "mobile_accessories",
        "smart_gadgets",
        "kitchen_products",
        "home_appliances",
        "beauty_personal_care",
        "fashion_accessories",
        "fitness_products",
        "home_improvement",
        "office_accessories",
        "automotive_accessories",
    }
    assert {c["slug"] for c in DISCOVERY_V2_CATEGORIES} == expected_slugs

    saved = save_workspace_discovery_v2_config(
        ws,
        {
            "enabled_categories": ["kitchen_products", "fitness_products", "invalid_slug"],
            "research_slots_ist": ["06:00", "18:00", "03:00"],
            "telegram_link_requests_enabled": False,
        },
    )
    assert saved["enabled_categories"] == ["kitchen_products", "fitness_products"]
    assert saved["research_slots_ist"] == ["06:00", "18:00"]
    assert saved["telegram_link_requests_enabled"] is False

    reloaded = get_workspace_discovery_v2_config(ws)
    assert reloaded["enabled_categories"] == ["kitchen_products", "fitness_products"]
    assert reloaded["research_slots_ist"] == ["06:00", "18:00"]


@pytest.mark.django_db
def test_transparent_scoring_distinguishes_unavailable_from_zero():
    _, _, ws, net = _make_workspace("score-v2")
    product = _make_product(ws, net, description="Short verified specs listing for testing.")
    cfg = get_workspace_discovery_v2_config(ws)

    assert sum(TREND_SCORE_WEIGHTS.values()) == 100
    assert TREND_SCORE_WEIGHTS["demand_signals"] == 25
    assert TREND_SCORE_WEIGHTS["trend_growth"] == 20
    assert TREND_SCORE_WEIGHTS["audience_relevance"] == 15
    assert TREND_SCORE_WEIGHTS["content_potential"] == 15
    assert TREND_SCORE_WEIGHTS["authorized_media"] == 15
    assert TREND_SCORE_WEIGHTS["data_completeness"] == 10

    result = compute_trend_opportunity_score_v2(
        product,
        cfg,
        click_count_local=0,
        conversion_count=0,
        price_history_count=0,
        media_check={"status": "media_required", "ready_for_reel": False, "identity_verified": False},
        preferred_categories=["electronics"],
    )
    # Demand and trend growth are unavailable (None), NOT verified 0
    assert result["evidence"]["demand_signals"]["status"] == "unavailable"
    assert result["evidence"]["demand_signals"]["score"] is None
    assert result["evidence"]["trend_growth"]["status"] == "unavailable"
    assert result["evidence"]["trend_growth"]["score"] is None

    # Authorized media IS available and verified as 0 (missing media)
    assert result["evidence"]["authorized_media"]["status"] == "available"
    assert result["evidence"]["authorized_media"]["score"] == 0
    assert result["unavailable_weight"] == 45
    assert result["available_weight"] == 55
    assert result["has_unavailable_signals"] is True


@pytest.mark.django_db
def test_affiliate_link_product_match_and_ssrf_checks():
    _, _, ws, net = _make_workspace("link-v2")
    product = _make_product(ws, net)

    # Matching ASIN succeeds without fabricating tag
    ok = validate_affiliate_link_matches_product(
        product, "https://www.amazon.in/dp/B09V3KXJPB?tag=mytag-21"
    )
    assert ok["valid"] is True
    assert ok["checks"]["asin_match"] is True
    assert ok["checks"]["fabricated_tag"] is False

    # Mismatched ASIN rejected
    bad_asin = validate_affiliate_link_matches_product(
        product, "https://www.amazon.in/dp/B0DIFFERENT?tag=mytag-21"
    )
    assert bad_asin["valid"] is False
    assert "does not match" in bad_asin["error"]

    # Wrong merchant domain rejected
    bad_domain = validate_affiliate_link_matches_product(
        product, "https://evil-example.com/product/fake"
    )
    assert bad_domain["valid"] is False

    # SSRF / private IP / non-HTTPS rejected
    assert validate_affiliate_link_matches_product(product, "http://127.0.0.1/dp/B09V3KXJPB")["valid"] is False
    assert validate_affiliate_link_matches_product(product, "javascript:alert(1)")["valid"] is False

    # No tracking param warns honestly instead of fabricating
    no_tag = validate_affiliate_link_matches_product(
        product, "https://www.amazon.in/dp/B09V3KXJPB"
    )
    assert no_tag["valid"] is True
    assert no_tag["checks"]["has_tracking_param"] is False
    assert any("never fabricates" in w for w in no_tag["warnings"])


@pytest.mark.django_db
def test_ist_scheduler_slots_and_idempotency():
    _, _, ws, net = _make_workspace("sched-v2")
    _make_product(ws, net)

    assert DEFAULT_RESEARCH_SLOTS_IST == ["06:00", "12:00", "18:00"]
    morning = datetime(2026, 6, 15, 6, 10, tzinfo=IST)
    assert get_due_research_slot_ist(DEFAULT_RESEARCH_SLOTS_IST, now=morning) == "06:00"
    assert compute_next_research_slot_ist(DEFAULT_RESEARCH_SLOTS_IST, now=morning).startswith("2026-06-15T12:00:00")

    first = run_product_research_v2(ws, slot_label="06:00", source="test-cron", respect_pause=True)
    assert first["skipped"] is False

    second = run_product_research_v2(ws, slot_label="06:00", source="test-cron", respect_pause=True)
    assert second["skipped"] is True
    assert second["duplicate"] is True

    # Respects global_pause on scheduled runs
    ws.global_pause = True
    ws.save(update_fields=["global_pause"])
    paused = run_product_research_v2(ws, slot_label="12:00", source="test-cron", respect_pause=True)
    assert paused["skipped"] is True


@pytest.mark.django_db
def test_media_required_blocks_ready_bucket_and_amazon_cdn():
    _, _, ws, net = _make_workspace("media-v2")
    product = _make_product(ws, net)
    ProductMedia.objects.create(
        product=product,
        image_url="https://m.media-amazon.com/images/I/test.jpg",
        rights_status=ProductMedia.RightsStatus.AUTHORIZED,
        rights_source="test",
        allow_modification=True,
        is_primary=True,
    )
    media_check = verify_media_identity_and_quality(product)
    assert media_check["status"] == "media_required"
    assert media_check["ready_for_reel"] is False

    bucket = classify_product_bucket(
        product,
        is_rejected=False,
        affiliate_link_pending=False,
        media_check=media_check,
    )
    assert bucket == "media_required"


@pytest.mark.django_db
def test_telegram_link_request_and_authorized_webhook_submission():
    _, _, ws, net = _make_workspace("tg-v2")
    product = _make_product(ws, net, affiliate_url="")
    AuditLog.objects.create(
        workspace=ws,
        action="product.affiliate_link_pending",
        resource_type="Product",
        resource_id=str(product.id),
        summary="Awaiting owner affiliate link",
    )
    NotificationChannel.objects.create(
        workspace=ws,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="123456789",
        is_enabled=True,
    )

    with patch("apps.commerce.discovery_v2.send_workspace_telegram_message", return_value=True):
        req = send_affiliate_link_request_telegram(ws, product, force=True)
    assert req["ok"] is True
    assert "Affiliate Link Required" in req["message"]
    assert f"/link {str(product.id)[:8]}" in req["message"]
    assert Notification.objects.filter(workspace=ws, event_type="product.affiliate_link_required").exists()

    # Unauthorized chat rejected
    unauth = process_telegram_link_command(
        "999999999", f"/link {str(product.id)[:8]} https://www.amazon.in/dp/B09V3KXJPB?tag=x-21"
    )
    assert unauth["handled"] is False

    # Authorized chat saves link
    with patch("apps.commerce.discovery_v2.send_workspace_telegram_message", return_value=True):
        ok = process_telegram_link_command(
            "123456789", f"/link {str(product.id)[:8]} https://www.amazon.in/dp/B09V3KXJPB?tag=owner-21"
        )
    assert ok["ok"] is True
    product.refresh_from_db()
    assert product.affiliate_url == "https://www.amazon.in/dp/B09V3KXJPB?tag=owner-21"


@pytest.mark.django_db
def test_api_rbac_isolation_and_webhook_secret():
    owner, viewer, ws, net = _make_workspace("api-v2")
    _, _, other_ws, other_net = _make_workspace("other-v2")
    product = _make_product(ws, net)
    _make_product(other_ws, other_net, title="Other Workspace Product")

    viewer_client = APIClient()
    viewer_client.force_authenticate(user=viewer)
    # Viewer can read overview (isolated to own workspace only)
    res = viewer_client.get(f"/api/v1/commerce/discovery/v2/overview/?workspace={ws.id}")
    assert res.status_code == 200
    assert len(res.data["products"]) == 1
    assert res.data["safeguards"]["no_auto_approval"] is True
    assert res.data["safeguards"]["amazon_scraping_blocked"] is True

    # Viewer cannot mutate config or trigger Research Now
    assert (
        viewer_client.patch(
            "/api/v1/commerce/discovery/v2/config/",
            {"workspace": str(ws.id), "enabled_categories": ["electronics"]},
            format="json",
        ).status_code
        == 403
    )
    assert (
        viewer_client.post(
            "/api/v1/commerce/discovery/v2/research-now/",
            {"workspace": str(ws.id)},
            format="json",
        ).status_code
        == 403
    )

    # Owner cannot access other workspace
    owner_client = APIClient()
    owner_client.force_authenticate(user=owner)
    assert (
        owner_client.get(f"/api/v1/commerce/discovery/v2/overview/?workspace={other_ws.id}").status_code
        == 404
    )

    # Telegram webhook enforces secret header
    anon = APIClient()
    with override_settings(TELEGRAM_WEBHOOK_SECRET="top-secret-token"):
        bad = anon.post(
            "/api/v1/commerce/discovery/v2/telegram-webhook/",
            {"message": {"chat": {"id": "123"}, "text": "/link abc https://amazon.in"}},
            format="json",
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="wrong",
        )
        assert bad.status_code == 403
    assert infer_v2_category_slug("Stainless Steel Mixer Grinder 750W") == "kitchen_products"
    assert infer_v2_category_slug("Car Dashcam Full HD") == "automotive_accessories"
    assert build_discovery_v2_overview(ws)["products"][0]["id"] == str(product.id)
    assert submit_owner_affiliate_link(ws, product, "https://www.amazon.in/dp/B09V3KXJPB?tag=real-21")["ok"] is True
