"""Regression tests for the free Google Trends India RSS connector (Discovery V2).

Zero-migration design verified against existing AffiliatePilot AI models:
User, Workspace, WorkspaceMember, AffiliateNetwork, Product, AuditLog, Notification.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, User, Workspace, WorkspaceMember
from apps.analytics.models import Notification
from apps.commerce.discovery_v2 import (
    DISCOVERY_V2_CATEGORIES,
    build_discovery_v2_overview,
    compute_trend_opportunity_score_v2,
    get_workspace_discovery_v2_config,
    run_product_research_v2,
    save_workspace_discovery_v2_config,
)
from apps.commerce.google_trends_rss import (
    MAX_RSS_BYTES,
    OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL,
    build_amazon_india_search_url,
    classify_product_trend_query,
    format_trend_opportunity_telegram_message,
    get_google_trends_feed_health,
    list_workspace_trend_opportunities,
    match_trend_to_catalog_products,
    parse_google_trends_rss_xml,
    send_trend_opportunity_telegram,
    sync_google_trends_for_workspace,
    validate_official_google_trends_rss_url,
)
from apps.commerce.models import AffiliateNetwork, Product

SAMPLE_RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:ht="https://trends.google.com/trending/rss">
  <channel>
    <title>Daily Search Trends</title>
    <item>
      <title>boat earbuds pro</title>
      <ht:approx_traffic>20000+</ht:approx_traffic>
      <pubDate>Thu, 31 Dec 2026 06:00:00 +0530</pubDate>
      <link>https://trends.google.com/trending/rss?geo=IN</link>
      <ht:news_item>
        <ht:news_item_title>Boat earbuds pro price and specs in India</ht:news_item_title>
        <ht:news_item_url>https://example.com/news/earbuds</ht:news_item_url>
      </ht:news_item>
    </item>
    <item>
      <title>stainless electric kettle</title>
      <ht:approx_traffic>10000+</ht:approx_traffic>
      <pubDate>Thu, 31 Dec 2026 05:30:00 +0530</pubDate>
      <link>https://trends.google.com/trending/rss?geo=IN</link>
    </item>
    <item>
      <title>Boat Earbuds Pro!</title>
      <ht:approx_traffic>20000+</ht:approx_traffic>
      <pubDate>Thu, 31 Dec 2026 06:00:00 +0530</pubDate>
      <link>https://trends.google.com/trending/rss?geo=IN</link>
    </item>
    <item>
      <title>IND vs AUS live cricket score</title>
      <ht:approx_traffic>500000+</ht:approx_traffic>
      <pubDate>Thu, 31 Dec 2026 06:00:00 +0530</pubDate>
      <link>https://trends.google.com/trending/rss?geo=IN</link>
    </item>
    <item>
      <title>Mumbai weather cyclone forecast</title>
      <ht:approx_traffic>100000+</ht:approx_traffic>
      <pubDate>Thu, 31 Dec 2026 06:00:00 +0530</pubDate>
      <link>https://trends.google.com/trending/rss?geo=IN</link>
    </item>
  </channel>
</rss>
""".encode("utf-8")


def _make_workspace(slug: str = "ws-trends"):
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
        "description": "40 hour battery life, USB-C fast charging, ENC dual mic.",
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


def test_url_allowlist_and_amazon_search_link_builder():
    assert validate_official_google_trends_rss_url(OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL) == OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL

    with pytest.raises(ValueError, match="HTTPS"):
        validate_official_google_trends_rss_url("http://trends.google.com/trending/rss?geo=IN")
    with pytest.raises(ValueError, match="Unauthorized RSS host"):
        validate_official_google_trends_rss_url("https://evil.example.com/trending/rss?geo=IN")
    with pytest.raises(ValueError, match="Unauthorized Google Trends RSS path"):
        validate_official_google_trends_rss_url("https://trends.google.com/api/private")

    search_url = build_amazon_india_search_url("stainless electric kettle")
    assert search_url == "https://www.amazon.in/s?k=stainless+electric+kettle"
    assert "tag=" not in search_url
    assert "/dp/" not in search_url


def test_rss_xml_parser_security_and_deduplication():
    items = parse_google_trends_rss_xml(SAMPLE_RSS_XML)
    assert len(items) == 4  # "Boat Earbuds Pro!" deduplicated against "boat earbuds pro"
    first = items[0]
    assert first["query"] == "boat earbuds pro"
    assert first["approx_traffic_label"] == "20000+"
    assert first["evidence_type"] == "trending_search_interest"
    assert first["sales_verified"] is False
    assert first["news_headline"] == "Boat earbuds pro price and specs in India"

    # Reject empty, malformed, oversized, and XXE/DOCTYPE payloads
    with pytest.raises(ValueError, match="Empty"):
        parse_google_trends_rss_xml(b"")
    with pytest.raises(ValueError, match="Malformed"):
        parse_google_trends_rss_xml(b"<rss><unclosed>")
    with pytest.raises(ValueError, match="maximum permitted size"):
        parse_google_trends_rss_xml(b"x" * (MAX_RSS_BYTES + 1))
    with pytest.raises(ValueError, match="DTD/ENTITY"):
        parse_google_trends_rss_xml(b'<!DOCTYPE rss [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><rss>&xxe;</rss>')


def test_product_intent_noise_filtering_and_11_categories():
    assert len(DISCOVERY_V2_CATEGORIES) == 11

    earbuds = classify_product_trend_query(
        "boat earbuds pro",
        news_headline="price and specs in India",
        enabled_categories=[c["slug"] for c in DISCOVERY_V2_CATEGORIES],
    )
    assert earbuds["is_product_related"] is True
    assert earbuds["enabled_category"] is True
    assert earbuds["category_v2"] in {"electronics", "mobile_accessories", "smart_gadgets"}

    cricket = classify_product_trend_query("IND vs AUS live cricket score")
    assert cricket["is_product_related"] is False

    cyclone = classify_product_trend_query("Mumbai weather cyclone forecast")
    assert cyclone["is_product_related"] is False

    disabled = classify_product_trend_query(
        "stainless electric kettle",
        enabled_categories=["automotive_accessories"],
    )
    assert disabled["is_product_related"] is True
    assert disabled["enabled_category"] is False


def test_catalog_matching_vs_unmatched_research_opportunities():
    p = SimpleNamespace(id="prod-1", title="Boat Wireless Bluetooth Earbuds Pro", status="approved")
    matches = match_trend_to_catalog_products("boat earbuds pro", [p])
    assert len(matches) == 1
    assert matches[0]["product_id"] == "prod-1"

    no_match = match_trend_to_catalog_products("stainless electric kettle", [p])
    assert no_match == []


@pytest.mark.django_db
def test_sync_caching_dedup_telegram_and_health_states():
    owner, _, ws, net = _make_workspace("ws-trends-sync")
    product = _make_product(ws, net)

    # Initial state before any sync
    initial_health = get_google_trends_feed_health(ws)
    assert initial_health["status"] == "not_synced"
    assert initial_health["healthy"] is False
    assert "never verified product sales" in initial_health["metric_note"].lower()

    mock_fetch_ok = {
        "ok": True,
        "http_status": 200,
        "source_url": OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL,
        "items": parse_google_trends_rss_xml(SAMPLE_RSS_XML),
        "raw_count": 4,
    }
    with (
        patch("apps.commerce.google_trends_rss.fetch_google_trends_india_rss", return_value=mock_fetch_ok),
        patch("apps.commerce.google_trends_rss.send_workspace_telegram_message", return_value=True) as mock_tg,
    ):
        res1 = sync_google_trends_for_workspace(ws, slot_label="06:00", source="scheduler", actor=owner)

    assert res1["ok"] is True
    assert res1["cached"] is False
    assert len(res1["matched_trends"]) == 1
    assert str(product.id) in res1["matched_trends"][0]["matched_product_ids"]
    assert len(res1["new_opportunities"]) == 1

    opp = res1["new_opportunities"][0]
    assert opp["query"] == "stainless electric kettle"
    assert opp["asin"] is None
    assert opp["sales_verified"] is False
    assert opp["evidence_type"] == "trending_search_interest"
    assert opp["affiliate_link_required"] is True
    assert opp["identity_verified"] is False
    assert opp["media_verified"] is False
    assert opp["content_generation_blocked"] is True
    assert opp["amazon_search_url"].startswith("https://www.amazon.in/s?k=")
    assert "tag=" not in opp["amazon_search_url"]

    # Telegram alert sent with honest wording & Amazon search link
    assert mock_tg.call_count == 1
    sent_text = mock_tg.call_args[0][1]
    assert "NOT verified product sales" in sent_text
    assert "stainless electric kettle" in sent_text
    assert "https://www.amazon.in/s?k=" in sent_text

    # Second call inside cache TTL returns cached result without refetching
    with patch("apps.commerce.google_trends_rss.fetch_google_trends_india_rss") as mock_fetch_cached:
        res_cached = sync_google_trends_for_workspace(ws, slot_label="06:00", source="scheduler", actor=owner)
    assert res_cached["cached"] is True
    assert mock_fetch_cached.call_count == 0

    # Forced refresh within 72h deduplicates the unmatched opportunity and 24h Telegram alert
    with (
        patch("apps.commerce.google_trends_rss.fetch_google_trends_india_rss", return_value=mock_fetch_ok),
        patch("apps.commerce.google_trends_rss.send_workspace_telegram_message", return_value=True) as mock_tg_2,
    ):
        res_forced = sync_google_trends_for_workspace(ws, slot_label="12:00", source="scheduler", actor=owner, force=True)
    assert res_forced["new_opportunities"] == []
    assert mock_tg_2.call_count == 0

    # Telegram helper direct dedup check
    tg_dup = send_trend_opportunity_telegram(ws, opp, actor=owner, force=False)
    assert tg_dup["skipped"] is True

    # Healthy -> Stale transition
    health_ok = get_google_trends_feed_health(ws)
    assert health_ok["status"] == "healthy"
    assert health_ok["healthy"] is True
    assert health_ok["cache_fresh"] is True

    AuditLog.objects.filter(workspace=ws, action="product.discovery_v2.trends_rss_sync").update(
        created_at=timezone.now() - timedelta(minutes=120)
    )
    health_stale = get_google_trends_feed_health(ws)
    assert health_stale["status"] == "stale"
    assert health_stale["cache_fresh"] is False

    # Failed fetch records honest error health state
    with patch(
        "apps.commerce.google_trends_rss.fetch_google_trends_india_rss",
        return_value={"ok": False, "error": "Google Trends RSS returned HTTP 503.", "items": []},
    ):
        res_err = sync_google_trends_for_workspace(ws, slot_label="18:00", source="scheduler", actor=owner, force=True)
    assert res_err["ok"] is False
    assert res_err["health"]["status"] == "error"
    assert "503" in (res_err["health"]["last_error"] or "")

    # Opportunities remain distinct from catalog products
    assert Product.objects.filter(workspace=ws).count() == 1
    assert len(list_workspace_trend_opportunities(ws)) == 1
    assert Notification.objects.filter(workspace=ws, event_type="product.trend_opportunity").count() == 1


@pytest.mark.django_db
def test_scoring_overview_and_ist_slot_integration():
    owner, viewer, ws, net = _make_workspace("ws-trends-slot")
    other_owner, _, other_ws, _ = _make_workspace("ws-trends-other")
    product = _make_product(ws, net)
    cfg = get_workspace_discovery_v2_config(ws)
    save_workspace_discovery_v2_config(ws, {"enabled_categories": cfg["enabled_categories"]})

    mock_fetch_ok = {
        "ok": True,
        "http_status": 200,
        "source_url": OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL,
        "items": parse_google_trends_rss_xml(SAMPLE_RSS_XML),
        "raw_count": 4,
    }
    with (
        patch("apps.commerce.google_trends_rss.fetch_google_trends_india_rss", return_value=mock_fetch_ok),
        patch("apps.commerce.google_trends_rss.send_workspace_telegram_message", return_value=False),
    ):
        run_res = run_product_research_v2(ws, slot_label="12:00", source="scheduler", actor=owner)

    assert run_res["skipped"] is False
    assert run_res["google_trends"]["ok"] is True
    assert run_res["google_trends"]["sales_verified"] is False
    assert run_res["google_trends"]["new_opportunities_count"] == 1

    overview = build_discovery_v2_overview(ws)
    assert overview["safeguards"]["google_trends_search_interest_only"] is True
    assert overview["google_trends_health"]["status"] == "healthy"
    assert len(overview["trend_opportunities"]) == 1
    card = overview["products"][0]
    assert card["id"] == str(product.id)
    assert card["trend_evidence"]["query"] == "boat earbuds pro"
    assert card["trend_evidence"]["sales_verified"] is False
    tg_factor = card["opportunity"]["evidence"]["trend_growth"]
    assert tg_factor["source"] == "google_trends_rss_in"
    assert tg_factor["sales_verified"] is False
    assert "NOT verified product sales" in tg_factor["detail"]

    # Direct scorer check without trend evidence keeps status unavailable
    score_no_trend = compute_trend_opportunity_score_v2(product, cfg, trend_evidence=None)
    assert score_no_trend["evidence"]["trend_growth"]["status"] == "unavailable"

    # API RBAC & workspace isolation on /google-trends/sync/
    client = APIClient()
    client.force_authenticate(user=viewer)
    resp_forbidden = client.post(
        "/api/v1/commerce/discovery/v2/google-trends/sync/",
        {"workspace": str(ws.id)},
        format="json",
    )
    assert resp_forbidden.status_code == 403

    client.force_authenticate(user=other_owner)
    resp_iso = client.post(
        "/api/v1/commerce/discovery/v2/google-trends/sync/",
        {"workspace": str(ws.id)},
        format="json",
    )
    assert resp_iso.status_code in (403, 404)

    # Other workspace sees zero leaked opportunities
    assert list_workspace_trend_opportunities(other_ws) == []

    client.force_authenticate(user=owner)
    with patch("apps.commerce.google_trends_rss.fetch_google_trends_india_rss", return_value=mock_fetch_ok):
        resp_ok = client.post(
            "/api/v1/commerce/discovery/v2/google-trends/sync/",
            {"workspace": str(ws.id), "force": True},
            format="json",
        )
    assert resp_ok.status_code == 200
    assert resp_ok.data["ok"] is True
    assert len(resp_ok.data["trend_opportunities"]) == 1
    assert resp_ok["Cache-Control"] == "no-store"


@pytest.mark.django_db
def test_successful_zero_product_trends_and_empty_feed_persist_health():
    owner, _, ws, _ = _make_workspace("ws-trends-empty-ok")

    non_product_8_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0" xmlns:ht="https://trends.google.com/trending/rss">
      <channel>
        <title>Daily Search Trends</title>
        <item><title>IND vs AUS live cricket score</title><ht:approx_traffic>500000+</ht:approx_traffic></item>
        <item><title>Mumbai weather cyclone forecast</title><ht:approx_traffic>100000+</ht:approx_traffic></item>
        <item><title>parliament election verdict</title><ht:approx_traffic>50000+</ht:approx_traffic></item>
        <item><title>board exam result date</title><ht:approx_traffic>200000+</ht:approx_traffic></item>
        <item><title>NIFTY sensex stock price today</title><ht:approx_traffic>50000+</ht:approx_traffic></item>
        <item><title>Delhi earthquake update</title><ht:approx_traffic>20000+</ht:approx_traffic></item>
        <item><title>football match innings score</title><ht:approx_traffic>10000+</ht:approx_traffic></item>
        <item><title>national holiday list</title><ht:approx_traffic>10000+</ht:approx_traffic></item>
      </channel>
    </rss>
    """.encode("utf-8")

    parsed_8 = parse_google_trends_rss_xml(non_product_8_xml)
    assert len(parsed_8) == 8

    mock_fetch_8 = {
        "ok": True,
        "http_status": 200,
        "source_url": OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL,
        "items": parsed_8,
        "raw_count": 8,
    }
    client = APIClient()
    client.force_authenticate(user=owner)
    with patch("apps.commerce.google_trends_rss.fetch_google_trends_india_rss", return_value=mock_fetch_8):
        sync_resp = client.post(
            "/api/v1/commerce/discovery/v2/google-trends/sync/",
            {"workspace": str(ws.id), "force": True},
            format="json",
        )

    assert sync_resp.status_code == 200
    assert sync_resp["Cache-Control"] == "no-store"
    assert sync_resp.data["ok"] is True
    assert sync_resp.data["raw_items_count"] == 8
    assert sync_resp.data["filtered_out_count"] == 8
    assert sync_resp.data["product_trends_count"] == 0
    assert sync_resp.data["matched_catalog_count"] == 0
    assert sync_resp.data["unmatched_trends_count"] == 0
    assert sync_resp.data["new_opportunities"] == []
    assert sync_resp.data["trend_opportunities"] == []

    h = sync_resp.data["health"]
    assert h["status"] == "healthy"
    assert h["healthy"] is True
    assert h["sync_outcome"] == "no_product_trends"
    assert h["empty_product_matches"] is True
    assert h["last_success_at"] is not None
    assert h["last_error"] is None
    assert h["raw_items_count"] == 8
    assert h["filtered_out_count"] == 8
    assert h["product_trends_count"] == 0
    assert h["matched_catalog_count"] == 0
    assert h["unmatched_trends_count"] == 0
    first_success_ts = h["last_success_at"]

    # Fresh overview GET (simulating page refresh / separate worker process) preserves health
    ov_resp = client.get(f"/api/v1/commerce/discovery/v2/overview/?workspace={ws.id}")
    assert ov_resp.status_code == 200
    assert ov_resp["Cache-Control"] == "no-store"
    ov_h = ov_resp.data["google_trends_health"]
    assert ov_h["status"] == "healthy"
    assert ov_h["sync_outcome"] == "no_product_trends"
    assert ov_h["last_success_at"] == first_success_ts
    assert ov_h["raw_items_count"] == 8
    trend_src = next(s for s in ov_resp.data["sources"] if s["id"] == "official_trend_sources")
    assert trend_src["status"] == "healthy"
    assert "8 parsed" in trend_src["detail"]
    assert "0 product-related" in trend_src["detail"]

    # Cache hit preserves counts without refetching
    with patch("apps.commerce.google_trends_rss.fetch_google_trends_india_rss") as mock_refetch:
        cached = sync_google_trends_for_workspace(ws, slot_label="manual", source="dashboard", actor=owner, force=False)
    assert cached["cached"] is True
    assert mock_refetch.call_count == 0
    assert cached["raw_items_count"] == 8
    assert cached["filtered_out_count"] == 8
    assert cached["product_trends_count"] == 0

    # A valid HTTP 200 RSS feed containing 0 <item> entries is still healthy (not_synced / error)
    empty_xml = b'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Daily</title></channel></rss>'
    mock_fetch_0 = {
        "ok": True,
        "http_status": 200,
        "source_url": OFFICIAL_GOOGLE_TRENDS_INDIA_RSS_URL,
        "items": parse_google_trends_rss_xml(empty_xml),
        "raw_count": 0,
    }
    with patch("apps.commerce.google_trends_rss.fetch_google_trends_india_rss", return_value=mock_fetch_0):
        res_0 = sync_google_trends_for_workspace(ws, slot_label="12:00", source="scheduler", actor=owner, force=True)
    assert res_0["ok"] is True
    assert res_0["health"]["status"] == "healthy"
    assert res_0["health"]["sync_outcome"] == "no_product_trends"
    assert res_0["health"]["empty_product_matches"] is True
    assert res_0["health"]["last_success_at"] is not None
    assert res_0["health"]["raw_items_count"] == 0
    assert res_0["new_opportunities"] == []
    assert list_workspace_trend_opportunities(ws) == []

    # Subsequent failure reports error while preserving last_success_at from the healthy empty sync
    last_ok_ts = res_0["health"]["last_success_at"]
    with patch(
        "apps.commerce.google_trends_rss.fetch_google_trends_india_rss",
        return_value={"ok": False, "error": "Timeout fetching Google Trends RSS.", "items": []},
    ):
        res_err = sync_google_trends_for_workspace(ws, slot_label="18:00", source="scheduler", actor=owner, force=True)
    assert res_err["ok"] is False
    assert res_err["health"]["status"] == "error"
    assert res_err["health"]["sync_outcome"] == "error"
    assert res_err["health"]["last_success_at"] == last_ok_ts
    assert "Timeout" in (res_err["health"]["last_error"] or "")

