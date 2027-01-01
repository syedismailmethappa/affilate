"""Comprehensive regression tests for Cuelinks Publisher API v3, Strict Free Mode,
tracking ID isolation, Neon persistence, and honest Telegram merchant intake.
"""
from __future__ import annotations

import importlib
from unittest.mock import patch

import pytest
import requests
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import BrandKit, User, Workspace, WorkspaceMember
from apps.automation.free_tier import check_connector_operation_free_mode
from apps.commerce.connectors.cuelinks import (
    CUELINKS_API_V3_BASE,
    CuelinksApiClient,
    CuelinksConfig,
)
from apps.commerce.connectors.registry import BaseAffiliateConnector, get_connector
from apps.commerce.discovery import resolve_workspace_partner_tag
from apps.commerce.intake_v4 import handle_telegram_v4_command
from apps.commerce.models import AffiliateAccount, AffiliateNetwork, Product, ProductMedia
from apps.commerce.serializers import AffiliateAccountSerializer
from apps.analytics.models import NotificationChannel

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _isolate_merchant_enrichment_state():
    """Keep production rate limits & robots.txt caching active while isolating state per test."""
    from apps.commerce.merchant_enrichment import reset_merchant_enrichment_state

    reset_merchant_enrichment_state()
    yield
    reset_merchant_enrichment_state()


class _MockResp:
    def __init__(self, status_code=200, json_data=None, headers=None, raise_json=False):
        self.status_code = status_code
        self._json_data = json_data if json_data is not None else {}
        self.headers = headers or {}
        self._raise_json = raise_json

    def json(self):
        if self._raise_json:
            raise ValueError("Invalid JSON")
        return self._json_data


def _make_workspace_with_owner(slug: str = "alpha"):
    owner = User.objects.create_user(email=f"owner-{slug}@example.com", password="StrongPassword!123")
    ws = Workspace.objects.create(
        name=f"Workspace {slug}",
        slug=f"ws-{slug}",
        owner=owner,
        global_pause=False,
    )
    WorkspaceMember.objects.create(
        workspace=ws,
        user=owner,
        role=WorkspaceMember.Role.OWNER,
        is_active=True,
    )
    BrandKit.objects.create(workspace=ws, store_name=f"Workspace {slug}")
    client = APIClient()
    client.force_authenticate(user=owner)
    return owner, ws, client


def test_cuelinks_config_missing_token_and_no_hardcoded_tag():
    with override_settings(CUELINKS_API_KEY="", CUELINKS_TRACKING_TAG=""):
        with patch.dict("os.environ", {"CUELINKS_API_KEY": "", "CUELINKS_API_TOKEN": "", "CUELINKS_TRACKING_TAG": ""}):
            cfg = CuelinksConfig.from_credentials({})
            assert cfg.is_configured is False
            assert cfg.tracking_tag == ""
            client = CuelinksApiClient(cfg)
            res = client.verify_credentials_live()
            assert res["connected"] is False
            assert res["status"] == "not_configured"
            assert res["detail_status"] == "missing_api_key"
            assert res["free_operation_available"] is True
            assert res["product_feed_available"] is False
            assert res["product_images_available"] is False


@patch("requests.get")
def test_cuelinks_v3_ping_header_only_auth_and_no_query_param_secret(mock_get):
    mock_get.return_value = _MockResp(
        200,
        {
            "publisher": {"id": 293452, "currency": "INR"},
            "scopes": ["read:campaigns", "write:links", "read:offers", "read:transactions"],
        },
        headers={"X-RateLimit-Remaining": "98"},
    )
    cfg = CuelinksConfig(api_token="super-secret-key", tracking_tag="293452")
    client = CuelinksApiClient(cfg)
    res = client.verify_credentials_live()

    assert res["connected"] is True
    assert res["status"] == "connected"
    assert res["detail_status"] == "connected"
    assert res["publisher_id"] == "293452"
    assert res["rate_limit_remaining"] == 98
    assert res["product_feed_available"] is False
    assert res["product_images_available"] is False
    assert "super-secret-key" not in res["message"]

    called_url = mock_get.call_args[0][0]
    called_headers = mock_get.call_args[1]["headers"]
    called_params = mock_get.call_args[1].get("params") or {}
    assert called_url == f"{CUELINKS_API_V3_BASE}/ping"
    assert called_headers["Authorization"] == "Token super-secret-key"
    assert "super-secret-key" not in called_url
    assert "apikey" not in called_params and "api_key" not in called_params


@patch("requests.get")
def test_cuelinks_auth_failures_401_403_404_429_none_and_timeout(mock_get):
    cfg = CuelinksConfig(api_token="bad-key", tracking_tag="293452")
    client = CuelinksApiClient(cfg)

    # 401: invalid credentials, single call (no auth retry)
    mock_get.reset_mock()
    mock_get.return_value = _MockResp(401, {"error": "Invalid token"})
    r401 = client.verify_credentials_live()
    assert r401["connected"] is False
    assert r401["detail_status"] == "invalid_credentials"
    assert mock_get.call_count == 1

    # 403: insufficient permissions
    mock_get.return_value = _MockResp(403, {"error": "Forbidden"})
    r403 = client.verify_credentials_live()
    assert r403["connected"] is False
    assert r403["detail_status"] == "insufficient_permissions"

    # 404: unsupported API version
    mock_get.return_value = _MockResp(404, {"error": "Not found"})
    r404 = client.verify_credentials_live()
    assert r404["connected"] is False
    assert r404["detail_status"] == "unsupported_api_version"

    # 429: rate limit exceeded with resets_at metadata
    mock_get.return_value = _MockResp(
        429,
        {"error": "Rate limit exceeded", "limit": 100, "used": 100, "resets_at": "2027-01-01T12:00:00Z"},
    )
    r429 = client.verify_credentials_live()
    assert r429["connected"] is False
    assert r429["detail_status"] == "rate_limit_exceeded"
    assert r429["rate_limit_remaining"] == 0
    assert r429["resets_at"] == "2027-01-01T12:00:00Z"

    # None status_code
    mock_get.return_value = _MockResp(None, {})
    rnone = client.verify_credentials_live()
    assert rnone["connected"] is False
    assert rnone["detail_status"] == "connection_failure"

    # Network timeout
    mock_get.side_effect = requests.exceptions.Timeout("timeout")
    rnet = client.verify_credentials_live()
    assert rnet["connected"] is False
    assert rnet["detail_status"] == "connection_failure"


@patch("requests.get")
@patch("requests.post")
def test_cuelinks_supported_free_endpoints_and_unavailable_product_feeds(mock_post, mock_get):
    cfg = CuelinksConfig(api_token="valid-key", tracking_tag="293452")
    client = CuelinksApiClient(cfg)

    mock_get.return_value = _MockResp(
        200,
        {"campaigns": [{"id": 10, "name": "Myntra", "url": "https://www.myntra.com", "access_status": "open"}]},
    )
    match = client.find_matching_campaign("https://www.myntra.com/shoes/123")
    assert match["ok"] is True
    assert match["campaign"]["name"] == "Myntra"

    mock_get.return_value = _MockResp(
        200,
        {"campaigns": [{"id": 11, "name": "Ajio", "url": "https://www.ajio.com", "access_status": "pending"}]},
    )
    pending = client.find_matching_campaign("https://www.ajio.com/shirt")
    assert pending["ok"] is False
    assert pending["detail_status"] == "campaign_approval_required"

    mock_post.return_value = _MockResp(
        200,
        {"affiliate_url": "https://clnk.in/abc123", "short_url": "https://clnk.in/abc123"},
    )
    conv = client.convert_link("https://www.myntra.com/shoes/123")
    assert conv["ok"] is True
    assert conv["affiliate_url"] == "https://clnk.in/abc123"
    assert mock_post.call_args[1]["json"]["subid"] == "293452"

    # Reject non-HTTPS target URLs
    bad_conv = client.convert_link("http://www.myntra.com/shoes/123")
    assert bad_conv["ok"] is False
    assert bad_conv["detail_status"] == "invalid_url"

    # Honestly report unavailable product feeds and product images
    feed = client.get_product_feed()
    images = client.get_product_images()
    assert feed["ok"] is False and feed["detail_status"] == "product_feed_unavailable"
    assert images["ok"] is False and images["detail_status"] == "product_feed_unavailable"


@override_settings(STRICT_FREE_MODE=True, MONTHLY_PAID_API_BUDGET_INR=0, ALLOW_PAID_INTEGRATIONS=False)
def test_strict_free_mode_allows_cuelinks_free_blocks_paid_and_unverified():
    _, ws, _ = _make_workspace_with_owner("sfm")
    cl = get_connector("cuelinks")
    gate_ping = check_connector_operation_free_mode(cl, "verify_credentials", ws)
    assert gate_ping["allowed"] is True
    assert gate_ping["status"] == "free_operation_available"

    gate_feed = check_connector_operation_free_mode(cl, "product_feed", ws)
    assert gate_feed["allowed"] is False
    assert gate_feed["status"] == "product_feed_unavailable"

    creators = get_connector("amazon-creators-india")
    gate_creators = check_connector_operation_free_mode(creators, "verify_credentials", ws)
    assert gate_creators["allowed"] is False
    assert gate_creators["status"] == "disabled_by_default"
    assert gate_creators["detail_status"] == "pricing_unverified"
    assert gate_creators["optional_disabled"] is True

    class _FakePaidConnector(BaseAffiliateConnector):
        slug = "fake-paid"
        name = "Fake Paid API"
        pricing_tier = "paid"
        operation_pricing = {"sync": "paid"}

    gate_paid = check_connector_operation_free_mode(_FakePaidConnector(), "sync", ws)
    assert gate_paid["allowed"] is False
    assert gate_paid["status"] == "paid_operation_blocked"


@override_settings(CUELINKS_TRACKING_TAG="293452")
def test_cross_network_tracking_id_contamination_blocked_and_isolated():
    _, ws, _ = _make_workspace_with_owner("iso")
    cl_net, _ = AffiliateNetwork.objects.get_or_create(
        slug="cuelinks",
        defaults={"name": "Cuelinks", "supports_api": True},
    )
    amz_net, _ = AffiliateNetwork.objects.get_or_create(
        slug="amazon-creators-india",
        defaults={"name": "Amazon Creators API India", "supports_api": True},
    )
    AffiliateAccount.objects.create(
        workspace=ws,
        network=cl_net,
        account_label="Cuelinks Primary",
        partner_tag="293452",
    )

    # resolve_workspace_partner_tag MUST NOT leak Cuelinks ID onto Amazon
    assert resolve_workspace_partner_tag(ws, cl_net) == "293452"
    assert resolve_workspace_partner_tag(ws, amz_net) == ""

    # Serializer rejects numeric Cuelinks publisher ID on Amazon account
    bad_amz = AffiliateAccountSerializer(
        data={
            "workspace": str(ws.id),
            "network": str(amz_net.id),
            "account_label": "Amazon Creators",
            "partner_tag": "293452",
        }
    )
    assert bad_amz.is_valid() is False
    assert "partner_tag" in bad_amz.errors

    # Serializer rejects Amazon '-21' tag on Cuelinks account
    bad_cl = AffiliateAccountSerializer(
        data={
            "workspace": str(ws.id),
            "network": str(cl_net.id),
            "account_label": "Cuelinks Dup",
            "partner_tag": "ismaaffiliate-21",
        }
    )
    assert bad_cl.is_valid() is False
    assert "partner_tag" in bad_cl.errors

    # Data migration cleans up existing contaminated Amazon records without touching valid tags
    contaminated = AffiliateAccount.objects.create(
        workspace=ws,
        network=amz_net,
        account_label="Contaminated Amazon",
        partner_tag="293452",
        status=AffiliateAccount.Status.CONNECTED,
    )
    legit_amz_net, _ = AffiliateNetwork.objects.get_or_create(
        slug="amazon",
        defaults={"name": "Amazon Associates India"},
    )
    legit = AffiliateAccount.objects.create(
        workspace=ws,
        network=legit_amz_net,
        account_label="Valid Amazon",
        partner_tag="ismaaffiliate-21",
    )
    mig = importlib.import_module("apps.commerce.migrations.0002_cuelinks_network_and_cleanup_tags")
    from django.apps import apps as django_apps

    mig.ensure_cuelinks_and_cleanup_contaminated_tags(django_apps, None)
    contaminated.refresh_from_db()
    legit.refresh_from_db()
    assert contaminated.partner_tag == ""
    assert contaminated.status == AffiliateAccount.Status.NOT_CONFIGURED
    assert legit.partner_tag == "ismaaffiliate-21"


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
)
@patch("requests.get")
def test_neon_account_persistence_dedup_and_test_connection_endpoint(mock_get):
    _, ws, client = _make_workspace_with_owner("persist")
    cl_net, _ = AffiliateNetwork.objects.get_or_create(
        slug="cuelinks",
        defaults={"name": "Cuelinks", "supports_api": True},
    )

    r1 = client.post(
        "/api/v1/commerce/accounts/",
        {
            "workspace": str(ws.id),
            "network": str(cl_net.id),
            "account_label": "Cuelinks Account A",
            "partner_tag": "293452",
        },
        format="json",
    )
    assert r1.status_code == 201
    r2 = client.post(
        "/api/v1/commerce/accounts/",
        {
            "workspace": str(ws.id),
            "network": str(cl_net.id),
            "account_label": "Cuelinks Account B",
            "partner_tag": "293452",
        },
        format="json",
    )
    assert r2.status_code == 200
    assert AffiliateAccount.objects.filter(workspace=ws, network=cl_net).count() == 1
    acc_id = r1.data["id"]

    mock_get.return_value = _MockResp(200, {"publisher": {"id": 293452}, "scopes": ["read:campaigns"]})
    tc = client.post(f"/api/v1/commerce/accounts/{acc_id}/test-connection/", {}, format="json")
    assert tc.status_code == 200
    assert tc.data["connected"] is True
    assert tc.data["pricing_tier"] == "free_documented"
    assert tc.data["product_feed_available"] is False

    acc = AffiliateAccount.objects.get(id=acc_id)
    assert acc.status == AffiliateAccount.Status.CONNECTED
    assert acc.last_verified_at is not None


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
)
@patch("requests.get")
@patch("requests.post")
def test_telegram_bare_merchant_link_intake_honest_pending_enrichment_and_no_duplicates(mock_post, mock_get):
    user, ws, _ = _make_workspace_with_owner("tg")
    NotificationChannel.objects.create(
        workspace=ws,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="999888777",
        is_enabled=True,
    )
    cl_net, _ = AffiliateNetwork.objects.get_or_create(
        slug="cuelinks",
        defaults={"name": "Cuelinks", "supports_api": True},
    )
    AffiliateAccount.objects.create(
        workspace=ws,
        network=cl_net,
        account_label="Cuelinks",
        partner_tag="293452",
        status=AffiliateAccount.Status.CONNECTED,
    )

    mock_get.return_value = _MockResp(
        200,
        {"campaigns": [{"id": 50, "name": "Myntra", "url": "https://www.myntra.com", "access_status": "open"}]},
    )
    mock_post.return_value = _MockResp(200, {"affiliate_url": "https://clnk.in/myntra50"})

    first = handle_telegram_v4_command(
        "999888777",
        "https://www.myntra.com/sneakers/9988",
        actor_user=user,
        resolve_dns=False,
    )
    assert first["ok"] is True
    assert first["pending_enrichment"] is True
    assert first["product_images_available"] is False
    assert "does not provide product feeds" in first["reply"]

    prod = Product.objects.get(id=first["product_id"])
    assert prod.status == Product.Status.DRAFT
    assert prod.verified_at is None
    assert prod.affiliate_url == "https://clnk.in/myntra50"
    assert not ProductMedia.objects.filter(product=prod, image_url__icontains="unsplash").exists()

    # Duplicate submission updates existing draft instead of creating a duplicate
    second = handle_telegram_v4_command(
        "999888777",
        "https://www.myntra.com/sneakers/9988",
        actor_user=user,
        resolve_dns=False,
    )
    assert second["ok"] is True
    assert second["created_draft"] is False
    assert Product.objects.filter(workspace=ws).count() == 1


def _seed_telegram_cuelinks_workspace(slug: str, chat_id: str = "777666555"):
    user, ws, client = _make_workspace_with_owner(slug)
    NotificationChannel.objects.create(
        workspace=ws,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id=chat_id,
        is_enabled=True,
    )
    cl_net, _ = AffiliateNetwork.objects.get_or_create(
        slug="cuelinks",
        defaults={"name": "Cuelinks", "supports_api": True},
    )
    aff = AffiliateAccount.objects.create(
        workspace=ws,
        network=cl_net,
        account_label="Cuelinks",
        partner_tag="293452",
        status=AffiliateAccount.Status.CONNECTED,
    )
    return user, ws, client, cl_net, aff


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
)
@patch("requests.get")
@patch("requests.post")
def test_telegram_agaro_direct_url_bare_addproduct_and_wrapped_formatting(mock_post, mock_get):
    from apps.commerce.models import AffiliateLink

    user, ws, _, cl_net, _ = _seed_telegram_cuelinks_workspace("agaro-ok", chat_id="555001")
    agaro_url = "https://www.agarolifestyle.com/products/agaro-grand-coffee-maker"

    def _get_side_effect(url, params=None, **kwargs):
        # Return campaign named "AGARO" only when documented v3 query param q matches "agaro"
        q = str((params or {}).get("q", "")).strip().lower()
        assert "search" not in (params or {})
        if q == "agaro":
            return _MockResp(
                200,
                {
                    "campaigns": [
                        {
                            "id": 901,
                            "name": "AGARO",
                            "url": "https://agaro.in",
                            "access_status": "open",
                            "deeplink": True,
                        }
                    ]
                },
            )
        return _MockResp(200, {"campaigns": []})

    mock_get.side_effect = _get_side_effect
    mock_post.return_value = _MockResp(200, {"affiliate_url": "https://clnk.in/agaro901"})

    # 1. Bare HTTPS product URL with zero-width chars, NBSP, angle brackets, and trailing punctuation
    wrapped = f"\u200b\u00a0<{agaro_url}>.\u200d "
    res = handle_telegram_v4_command("555001", wrapped, actor_user=user, resolve_dns=False)
    assert res["ok"] is True
    assert res["merchant"] == "AGARO"
    assert res["affiliate_url"] == "https://clnk.in/agaro901"
    assert res["deeplink_supported"] is True
    assert res["pending_enrichment"] is True
    assert res["created_draft"] is True

    prod = Product.objects.get(id=res["product_id"])
    assert prod.network == cl_net
    assert prod.status == Product.Status.DRAFT
    assert prod.verified_at is None
    assert prod.affiliate_url == "https://clnk.in/agaro901"
    assert AffiliateLink.objects.filter(workspace=ws, product=prod).exists()
    assert not ProductMedia.objects.filter(product=prod, image_url__icontains="unsplash").exists()

    # 2. /addproduct with same AGARO URL + trailing slash + UTM params deduplicates
    add_res = handle_telegram_v4_command(
        "555001",
        f"/addproduct {agaro_url}/?utm_source=telegram&utm_campaign=deal",
        actor_user=user,
        resolve_dns=False,
    )
    assert add_res["ok"] is True
    assert add_res["created_draft"] is False
    assert add_res["product_id"] == res["product_id"]
    assert Product.objects.filter(workspace=ws).count() == 1


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
)
@patch("requests.get")
@patch("requests.post")
def test_telegram_agaro_campaign_errors_are_merchant_specific(mock_post, mock_get):
    user, _, _, _, _ = _seed_telegram_cuelinks_workspace("agaro-err", chat_id="555002")
    agaro_url = "https://www.agarolifestyle.com/products/agaro-imperial-air-fryer"

    # deeplink=False -> blocked with merchant-specific message, never converts
    mock_get.return_value = _MockResp(
        200,
        {
            "campaigns": [
                {
                    "id": 902,
                    "name": "AGARO",
                    "url": "https://www.agarolifestyle.com",
                    "access_status": "open",
                    "deeplink": False,
                }
            ]
        },
    )
    dl_res = handle_telegram_v4_command("555002", agaro_url, actor_user=user, resolve_dns=False)
    assert dl_res["ok"] is False
    assert dl_res["detail_status"] == "deeplink_not_supported"
    assert "AGARO" in dl_res["reply"]
    assert "Amazon link" not in dl_res["reply"]
    assert mock_post.call_count == 0

    # access_status=pending -> campaign_approval_required
    mock_get.return_value = _MockResp(
        200,
        {
            "campaigns": [
                {
                    "id": 903,
                    "name": "AGARO",
                    "url": "https://www.agarolifestyle.com",
                    "access_status": "pending",
                }
            ]
        },
    )
    pend_res = handle_telegram_v4_command("555002", agaro_url, actor_user=user, resolve_dns=False)
    assert pend_res["ok"] is False
    assert pend_res["detail_status"] == "campaign_approval_required"
    assert "AGARO" in pend_res["reply"]
    assert "Amazon link" not in pend_res["reply"]

    # No matching campaign -> direct convert fallback returns affiliated=false, still no_eligible_campaign
    mock_get.return_value = _MockResp(200, {"data": [], "meta": {"page": 1, "per_page": 50, "total": 0, "total_pages": 1}})
    mock_post.return_value = _MockResp(200, {"data": {"affiliated": False}})
    none_res = handle_telegram_v4_command("555002", agaro_url, actor_user=user, resolve_dns=False)
    assert none_res["ok"] is False
    assert none_res["detail_status"] == "no_eligible_campaign"
    assert "agarolifestyle.com" in none_res["reply"]
    assert "Amazon link" not in none_res["reply"]
    assert mock_post.call_count == 1


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
    TELEGRAM_WEBHOOK_SECRET="tg-secret-token",
)
@patch("apps.commerce.intake_v4.validate_safe_external_url", side_effect=lambda u, resolve_dns=True: u)
@patch("apps.analytics.services.send_workspace_telegram_message")
@patch("requests.get")
@patch("requests.post")
def test_telegram_webhook_url_entities_utf16_text_link_and_caption_entities(
    mock_post, mock_get, _mock_send, _mock_ssrf
):
    _, ws, _, _, _ = _seed_telegram_cuelinks_workspace("tg-entities", chat_id="555003")
    mock_get.return_value = _MockResp(
        200,
        {
            "campaigns": [
                {
                    "id": 904,
                    "name": "AGARO",
                    "url": "https://www.agarolifestyle.com",
                    "access_status": "open",
                    "deeplink": True,
                }
            ]
        },
    )
    def _convert_distinct(url, json=None, **kwargs):
        submitted = (json or {}).get("url", "")
        if "agaro-vacuum" in submitted:
            return _MockResp(200, {"affiliate_url": "https://clnk.in/agaro905"})
        if "agaro-kettle" in submitted:
            return _MockResp(200, {"affiliate_url": "https://clnk.in/agaro906"})
        return _MockResp(200, {"affiliate_url": "https://clnk.in/agaro904"})

    mock_post.side_effect = _convert_distinct

    api = APIClient()
    headers = {"HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": "tg-secret-token"}

    # 1. URL entity after emoji (UTF-16 offset = 3, not Python index 2)
    url1 = "https://www.agarolifestyle.com/products/agaro-blender"
    text1 = f"🔥 {url1}"
    r1 = api.post(
        "/api/v1/commerce/discovery/v2/telegram-webhook/",
        {
            "message": {
                "chat": {"id": 555003},
                "text": text1,
                "entities": [{"type": "url", "offset": 3, "length": len(url1)}],
            }
        },
        format="json",
        **headers,
    )
    assert r1.status_code == 200
    assert r1.data["ok"] is True
    assert r1.data["merchant"] == "AGARO"
    assert r1.data["affiliate_url"] == "https://clnk.in/agaro904"

    # 2. text_link entity where URL is hidden in entity metadata
    url2 = "https://www.agarolifestyle.com/products/agaro-vacuum"
    r2 = api.post(
        "/api/v1/commerce/discovery/v2/telegram-webhook/",
        {
            "message": {
                "chat": {"id": 555003},
                "text": "Check this AGARO deal",
                "entities": [{"type": "text_link", "offset": 11, "length": 10, "url": url2}],
            }
        },
        format="json",
        **headers,
    )
    assert r2.status_code == 200
    assert r2.data["ok"] is True
    assert r2.data["merchant"] == "AGARO"

    # 3. caption_entities on a media message
    url3 = "https://www.agarolifestyle.com/products/agaro-kettle"
    r3 = api.post(
        "/api/v1/commerce/discovery/v2/telegram-webhook/",
        {
            "message": {
                "chat": {"id": 555003},
                "caption": "AGARO kettle",
                "caption_entities": [{"type": "text_link", "offset": 0, "length": 12, "url": url3}],
            }
        },
        format="json",
        **headers,
    )
    assert r3.status_code == 200
    assert r3.data["ok"] is True
    assert Product.objects.filter(workspace=ws).count() == 3


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
)
@patch("requests.get")
@patch("requests.post")
def test_distinct_products_sharing_cuelinks_url_are_not_merged(mock_post, mock_get):
    user, ws, _, _, _ = _seed_telegram_cuelinks_workspace("shared-cl-url", chat_id="555013")
    mock_get.return_value = _MockResp(
        200,
        {
            "campaigns": [
                {
                    "id": 904,
                    "name": "AGARO",
                    "url": "https://www.agarolifestyle.com",
                    "access_status": "open",
                    "deeplink": True,
                }
            ]
        },
    )
    mock_post.return_value = _MockResp(200, {"affiliate_url": "https://clnk.in/shared904"})

    p1 = handle_telegram_v4_command(
        "555013",
        "https://www.agarolifestyle.com/products/agaro-blender",
        actor_user=user,
        resolve_dns=False,
    )
    p2 = handle_telegram_v4_command(
        "555013",
        "https://www.agarolifestyle.com/products/agaro-kettle",
        actor_user=user,
        resolve_dns=False,
    )
    p1_dup = handle_telegram_v4_command(
        "555013",
        "https://www.agarolifestyle.com/products/agaro-blender/?utm_source=telegram",
        actor_user=user,
        resolve_dns=False,
    )
    assert p1["ok"] is True and p1["created_draft"] is True
    assert p2["ok"] is True and p2["created_draft"] is True
    assert p2["product_id"] != p1["product_id"]
    assert p1_dup["ok"] is True and p1_dup["created_draft"] is False
    assert p1_dup["product_id"] == p1["product_id"]
    assert Product.objects.filter(workspace=ws).count() == 2


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
)
@patch("requests.get")
@patch("requests.post")
def test_telegram_existing_cuelinks_tracking_urls_prevent_double_monetization(mock_post, mock_get):
    user, ws, _, cl_net, _ = _seed_telegram_cuelinks_workspace("cl-existing", chat_id="555004")

    for raw_url in (
        "https://clnk.in/existing123",
        "https://links.cuelinks.com/click?s=293452&u=https%3A%2F%2Fwww.agarolifestyle.com",
    ):
        res = handle_telegram_v4_command("555004", raw_url, actor_user=user, resolve_dns=False)
        assert res["ok"] is True
        assert res["double_monetization_prevented"] is True
        assert res["affiliate_url"] == raw_url
        assert "no double monetization" in res["reply"].lower()
        prod = Product.objects.get(id=res["product_id"])
        assert prod.network == cl_net
        assert prod.status == Product.Status.DRAFT
        assert prod.verified_at is None

    # Must NEVER call campaigns lookup or POST /links/convert for existing Cuelinks links
    assert mock_get.call_count == 0
    assert mock_post.call_count == 0
    assert Product.objects.filter(workspace=ws).count() == 2


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
)
@patch("apps.commerce.intake_v4.intake_merchant_via_cuelinks_v4")
@patch("apps.commerce.intake_v4.intake_affiliate_link_v4")
def test_telegram_amazon_affiliate_url_routes_to_amazon_handler_not_cuelinks(mock_amz, mock_cl):
    user, _, _, _, _ = _seed_telegram_cuelinks_workspace("amz-route", chat_id="555005")
    amz_url = "https://www.amazon.in/dp/B0GCSKS7QG?tag=ismaaffiliate-21"
    mock_amz.return_value = {
        "ok": True,
        "product_id": "00000000-0000-0000-0000-000000000001",
        "short_id": "00000000",
        "title": "Amazon Test Product",
        "created_draft": True,
        "verification": {"missing_fields": []},
    }

    r_bare = handle_telegram_v4_command("555005", amz_url, actor_user=user, resolve_dns=False)
    assert r_bare["ok"] is True
    assert mock_amz.call_count == 1
    assert mock_cl.call_count == 0

    r_cmd = handle_telegram_v4_command(
        "555005",
        f"/addproduct {amz_url}",
        actor_user=user,
        resolve_dns=False,
    )
    assert r_cmd["ok"] is True
    assert mock_amz.call_count == 2
    assert mock_cl.call_count == 0


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
)
@patch("requests.get")
@patch("requests.post")
def test_telegram_invalid_and_unsafe_urls_blocked_without_api_calls(mock_post, mock_get):
    user, ws, _, _, _ = _seed_telegram_cuelinks_workspace("unsafe-urls", chat_id="555006")

    bad_urls = (
        "http://agarolifestyle.com/products/x",
        "javascript:alert(1)",
        "https://127.0.0.1/admin",
        "https://169.254.169.254/latest/meta-data/",
        "https://user:pass@agarolifestyle.com/products/x",
    )
    for bad in bad_urls:
        res = handle_telegram_v4_command("555006", bad, actor_user=user, resolve_dns=False)
        assert res["ok"] is False, f"Expected failure for {bad}"
        assert res["detail_status"] == "invalid_url", f"Unexpected status for {bad}: {res}"
        assert "Amazon link" not in res["reply"]

    assert mock_get.call_count == 0
    assert mock_post.call_count == 0
    assert Product.objects.filter(workspace=ws).count() == 0


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
)
@patch("requests.get")
@patch("requests.post")
def test_agaro_collections_and_direct_products_paths_convert_dedupe_and_resolve_channel(mock_post, mock_get):
    from apps.commerce.intake_v4 import intake_affiliate_link_v4
    from apps.commerce.models import AffiliateLink

    user, ws, _, cl_net, aff = _seed_telegram_cuelinks_workspace("agaro-paths", chat_id="555010")
    coll_url = "https://agarolifestyle.com/collections/coffee-makers/products/agaro-grand-coffee-maker"
    direct_url = "https://www.agarolifestyle.com/products/agaro-grand-coffee-maker"

    def _get_side_effect(url, params=None, **kwargs):
        if url.endswith("/channels"):
            return _MockResp(
                200,
                {"channels": [{"id": 77, "name": "AffiliatePilot Telegram", "status": "verified"}]},
            )
        if url.endswith("/campaigns"):
            q = str((params or {}).get("q", "")).strip().lower()
            if q == "agaro":
                return _MockResp(
                    200,
                    {
                        "campaigns": [
                            {
                                "id": 901,
                                "name": "AGARO",
                                "url": "https://agarolifestyle.com",
                                "access_status": "open",
                                "deeplink": True,
                            }
                        ]
                    },
                )
            return _MockResp(200, {"campaigns": []})
        return _MockResp(404, {})

    mock_get.side_effect = _get_side_effect
    mock_post.return_value = _MockResp(200, {"affiliate_url": "https://clnk.in/agaro77"})

    # Submit via intake_affiliate_link_v4 (dashboard path) with /collections/.../products/ URL
    r1 = intake_affiliate_link_v4(
        ws,
        coll_url,
        actor=user,
        source="dashboard",
        resolve_dns=False,
        notify_telegram=False,
    )
    assert r1["ok"] is True
    assert r1["network_slug"] == "cuelinks"
    assert r1["account_id"] == str(aff.id)
    assert r1["channel_id"] == 77
    assert r1["source_url"] == coll_url
    assert r1["affiliate_url"] == "https://clnk.in/agaro77"
    assert r1["affiliate_url"] != r1["source_url"]
    assert mock_post.call_args[1]["json"]["channel_id"] == 77
    assert mock_post.call_args[1]["json"]["subid"] == "293452"

    # All 7 stage labels reported in Telegram reply
    for stage_label in (
        "Merchant detection",
        "Campaign matching",
        "Affiliate URL conversion",
        "Product metadata retrieval",
        "Authorized image retrieval",
        "Catalog update",
        "Autopilot processing",
    ):
        assert stage_label in r1["reply"]
    assert "Amazon Creators API" not in r1["reply"]

    prod = Product.objects.get(id=r1["product_id"])
    assert prod.network == cl_net
    assert prod.account == aff
    assert prod.source_url == coll_url
    assert prod.affiliate_url == "https://clnk.in/agaro77"
    assert AffiliateLink.objects.filter(workspace=ws, product=prod, destination_url="https://clnk.in/agaro77").exists()

    # Submit matching /products/<handle> URL -> deduplicates against /collections/.../products/<handle>
    r2 = handle_telegram_v4_command("555010", direct_url, actor_user=user, resolve_dns=False)
    assert r2["ok"] is True
    assert r2["created_draft"] is False
    assert r2["product_id"] == r1["product_id"]
    assert Product.objects.filter(workspace=ws).count() == 1


@patch("requests.post")
def test_cuelinks_convert_link_rejects_unchanged_merchant_url(mock_post):
    cfg = CuelinksConfig(api_token="valid-key", tracking_tag="293452")
    client = CuelinksApiClient(cfg)
    raw = "https://www.agarolifestyle.com/products/agaro-grand-coffee-maker"

    # Echoing back original URL via "url" or "affiliate_url" MUST NOT be treated as monetized
    mock_post.return_value = _MockResp(200, {"url": raw})
    r1 = client.convert_link(raw)
    assert r1["ok"] is False
    assert r1["affiliate_url"] is None

    mock_post.return_value = _MockResp(200, {"affiliate_url": raw + "/"})
    r2 = client.convert_link(raw)
    assert r2["ok"] is False
    assert r2["detail_status"] == "conversion_unchanged_url"
    assert r2["affiliate_url"] is None


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
)
@patch("requests.get")
@patch("requests.post")
def test_merchant_enrichment_json_ld_robots_exact_match_and_image_rights(mock_post, mock_get):
    from apps.commerce.merchant_enrichment import enrich_merchant_product, parse_structured_product_metadata

    user, ws, _, _, _ = _seed_telegram_cuelinks_workspace("agaro-enrich", chat_id="555011")
    url = "https://www.agarolifestyle.com/products/agaro-grand-coffee-maker"

    html = """
    <html><head>
      <link rel="canonical" href="https://www.agarolifestyle.com/products/agaro-grand-coffee-maker" />
      <meta property="og:title" content="AGARO Grand Coffee Maker" />
      <meta property="og:image" content="https://cdn.agarolifestyle.com/coffee-maker.jpg" />
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "AGARO Grand Espresso Coffee Maker",
        "brand": {"@type": "Brand", "name": "AGARO"},
        "model": "33560",
        "sku": "AGARO-33560",
        "description": "15 bar pressure pump espresso maker with milk frother.",
        "image": ["https://cdn.agarolifestyle.com/coffee-maker.jpg"],
        "url": "https://www.agarolifestyle.com/products/agaro-grand-coffee-maker",
        "offers": {"@type": "Offer", "price": "8999", "priceCurrency": "INR", "availability": "https://schema.org/InStock"}
      }
      </script>
    </head><body></body></html>
    """
    parsed = parse_structured_product_metadata(html, url)
    assert parsed["ok"] is True
    assert parsed["exact_match"] is True
    assert parsed["title"] == "AGARO Grand Espresso Coffee Maker"
    assert parsed["brand"] == "AGARO"
    assert parsed["model"] == "33560"
    assert str(parsed["price"]) == "8999"
    # Publicly visible og:image / JSON-LD image MUST NOT be marked authorized!
    assert parsed["authorized_image_url"] == ""
    assert parsed["candidate_image_urls"] == ["https://cdn.agarolifestyle.com/coffee-maker.jpg"]

    # Robots.txt disallow blocks automated fetch cleanly
    def _robots_block_get(target_url, **kwargs):
        if target_url.endswith("/robots.txt"):
            return type("R", (), {"status_code": 200, "headers": {}, "text": "User-agent: *\nDisallow: /products/"})()
        raise AssertionError(f"Should not fetch disallowed URL: {target_url}")

    blocked = enrich_merchant_product(
        ws,
        url,
        merchant_label="AGARO",
        resolve_dns=False,
        http_get=_robots_block_get,
    )
    assert blocked["ok"] is False
    assert blocked["metadata_status"] == "blocked_by_robots_txt"
    assert blocked["authorized_image_url"] == ""

    # Authorized merchant feed supplies verified metadata + explicitly authorized image
    feed_hit = enrich_merchant_product(
        ws,
        url,
        merchant_label="AGARO",
        feed_items=[
            {
                "url": "https://agarolifestyle.com/collections/coffee/products/agaro-grand-coffee-maker",
                "title": "AGARO Grand Espresso Coffee Maker",
                "brand": "AGARO",
                "model": "33560",
                "price": "8999",
                "currency": "INR",
                "availability": "in_stock",
                "image_url": "https://cdn.agarolifestyle.com/authorized-33560.jpg",
                "image_authorized": True,
                "rights_source": "AGARO Authorized Feed",
            }
        ],
        resolve_dns=False,
    )
    assert feed_hit["ok"] is True
    assert feed_hit["exact_match"] is True
    assert feed_hit["authorized_image_url"] == "https://cdn.agarolifestyle.com/authorized-33560.jpg"
    assert feed_hit["image_status"] == "authorized_from_feed"


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
)
@patch("requests.get")
@patch("requests.post")
def test_reprocess_existing_agaro_product_4029e6e0_in_place_without_duplicates(mock_post, mock_get):
    import uuid
    from apps.automation.autopilot_v6 import _auto_skip_product_v6

    user, ws, _, cl_net, aff = _seed_telegram_cuelinks_workspace("agaro-recover", chat_id="555012")
    custom_net, _ = AffiliateNetwork.objects.get_or_create(slug="custom", defaults={"name": "Manual Entry"})
    agaro_url = "https://agarolifestyle.com/collections/kitchen/products/agaro-imperial-air-fryer"

    # Reproduce exact live Neon state for product 4029e6e0
    legacy_id = uuid.UUID("4029e6e0-1111-2222-3333-444455556666")
    legacy = Product.objects.create(
        id=legacy_id,
        workspace=ws,
        network=custom_net,
        account=None,
        title="Unverified product — title required",
        merchant="Agarolifestyle",
        source_url=agaro_url,
        affiliate_url=agaro_url,
        status=Product.Status.PAUSED,
        verified_at=None,
    )

    # Autopilot V6 skip message for non-Amazon product MUST NOT mention Amazon Creators API
    skip = _auto_skip_product_v6(ws, legacy, "Missing title/specs", failure_stage="product_metadata", notify_telegram=False)
    assert "Amazon Creators API" not in skip["next_action"]
    assert "AGARO" in skip["next_action"] or "Agarolifestyle" in skip["next_action"]

    def _get_side_effect(url, params=None, **kwargs):
        if url.endswith("/channels"):
            return _MockResp(200, {"channels": [{"id": 77, "name": "Main", "status": "active"}]})
        if url.endswith("/campaigns"):
            if str((params or {}).get("q", "")).strip().lower() == "agaro":
                return _MockResp(
                    200,
                    {"campaigns": [{"id": 901, "name": "AGARO", "url": "https://agarolifestyle.com", "access_status": "open", "deeplink": True}]},
                )
            return _MockResp(200, {"campaigns": []})
        return _MockResp(404, {})

    mock_get.side_effect = _get_side_effect
    mock_post.return_value = _MockResp(200, {"affiliate_url": "https://clnk.in/agaro4029"})

    # Reprocess via Telegram /reprocess 4029e6e0
    def _robots_404(url, **kwargs):
        return type("R", (), {"status_code": 404, "headers": {}, "text": ""})()

    rep = handle_telegram_v4_command(
        "555012",
        "/reprocess 4029e6e0",
        actor_user=user,
        resolve_dns=False,
        http_get=_robots_404,
    )
    assert rep["ok"] is True
    assert rep["product_id"] == str(legacy_id)
    assert rep["reprocessed_existing"] is True
    assert rep["created_draft"] is False
    assert "Amazon Creators API" not in rep["reply"]
    assert Product.objects.filter(workspace=ws).count() == 1

    legacy.refresh_from_db()
    assert legacy.network == cl_net
    assert legacy.account == aff
    assert legacy.source_url == agaro_url
    assert legacy.affiliate_url == "https://clnk.in/agaro4029"
    assert legacy.affiliate_url != legacy.source_url
    assert legacy.status == Product.Status.DRAFT
    assert ProductMedia.objects.filter(product=legacy).count() == 0


@patch("requests.get")
def test_cuelinks_v3_campaigns_q_param_pagination_and_safe_diagnostics(mock_get, caplog):
    import logging

    secret_token = "super-secret-cuelinks-token-999"
    cfg = CuelinksConfig(api_token=secret_token, tracking_tag="293452")
    client = CuelinksApiClient(cfg)

    def _paged_get(url, params=None, headers=None, **kwargs):
        assert headers and headers.get("Authorization") == f"Token {secret_token}"
        assert "search" not in (params or {})
        q = (params or {}).get("q")
        page = (params or {}).get("page", 1)
        if q == "Agaro" and page == 1:
            return _MockResp(
                200,
                {
                    "data": [{"id": 100, "name": "Other Brand", "website": "https://other.example"}],
                    "meta": {"page": 1, "per_page": 50, "total": 2, "total_pages": 2, "next_page": 2},
                },
                headers={"X-RateLimit-Remaining": "35"},
            )
        if q == "Agaro" and page == 2:
            return _MockResp(
                200,
                {
                    "data": [
                        {
                            "id": 901,
                            "name": "Agaro",
                            "website": "https://www.agarolifestyle.com/",
                            "access_status": "open",
                            "deep_link_allowed": True,
                            "payout": "Up to 5.25%",
                        }
                    ],
                    "meta": {"page": 2, "per_page": 50, "total": 2, "total_pages": 2, "next_page": None},
                },
                headers={"X-RateLimit-Remaining": "34"},
            )
        return _MockResp(200, {"data": [], "meta": {"page": 1, "total": 0, "total_pages": 1}})

    mock_get.side_effect = _paged_get
    with caplog.at_level(logging.INFO, logger="apps.commerce.connectors.cuelinks"):
        res = client.find_matching_campaign("https://agarolifestyle.com/products/agaro-air-fryer")

    assert res["ok"] is True
    assert res["campaign"]["id"] == 901
    assert res["deeplink_supported"] is True
    assert res["diagnostics"]["pages_checked"] == 2
    assert res["diagnostics"]["campaigns_checked"] == 2
    assert "Agaro" in res["diagnostics"]["matching_names"]
    joined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "status=200" in joined_logs
    assert "Agaro" in joined_logs
    assert secret_token not in joined_logs


@patch("requests.get")
def test_cuelinks_v3_channel_unverified_malformed_403_and_rate_limit_guard(mock_get):
    cfg = CuelinksConfig(api_token="live-test-key", tracking_tag="293452")
    client = CuelinksApiClient(cfg)

    # 1. Channels exist but none verified -> channel_unverified (never returns unverified channel_id)
    mock_get.return_value = _MockResp(
        200, {"channels": [{"id": 88, "name": "Pending Site", "status": "pending"}]}
    )
    ch_res = client.resolve_verified_channel()
    assert ch_res["ok"] is False
    assert ch_res["detail_status"] == "channel_unverified"
    assert ch_res["channel_id"] is None

    # 2. Malformed campaign envelope -> malformed_response
    mock_get.return_value = _MockResp(200, {"unexpected": "shape"})
    mal_res = client.get_campaigns(q="Agaro")
    assert mal_res["ok"] is False
    assert mal_res["detail_status"] == "malformed_response"

    # 3. 403 insufficient_permissions stops immediately without retrying alternate terms
    mock_get.reset_mock()
    mock_get.return_value = _MockResp(403, {"message": "Missing read:campaigns scope"})
    perm_res = client.find_matching_campaign("https://agarolifestyle.com/products/x")
    assert perm_res["ok"] is False
    assert perm_res["detail_status"] == "insufficient_permissions"
    assert mock_get.call_count == 1

    # 4. Rate limit guard stops pagination when X-RateLimit-Remaining <= 1
    mock_get.reset_mock()
    mock_get.return_value = _MockResp(
        200,
        {
            "data": [{"id": 1, "name": "Unrelated", "website": "https://other.in"}],
            "meta": {"page": 1, "per_page": 50, "total": 100, "total_pages": 2, "next_page": 2},
        },
        headers={"X-RateLimit-Remaining": "1"},
    )
    rl_res = client.find_matching_campaign("https://agarolifestyle.com/products/x")
    assert rl_res["ok"] is False
    assert rl_res["detail_status"] == "rate_limit_exceeded"
    assert rl_res["diagnostics"]["pages_checked"] == 1
    assert rl_res["diagnostics"]["rejection_reason"] == "rate_limit_guard"


@patch("requests.post")
def test_cuelinks_v3_convert_link_unwraps_data_affiliated_and_422_errors(mock_post):
    cfg = CuelinksConfig(api_token="live-test-key", tracking_tag="293452")
    client = CuelinksApiClient(cfg)
    raw = "https://www.agarolifestyle.com/products/agaro-grand-coffee-maker"

    # v3 {"data": {...}} success envelope
    mock_post.return_value = _MockResp(
        200,
        {
            "data": {
                "url": raw,
                "tracking_url": "https://links.cuelinks.com/click?c=901&u=abc",
                "campaign": {"id": 901, "name": "Agaro"},
                "payout": "5.25%",
                "affiliated": True,
            }
        },
    )
    ok_res = client.convert_link(raw)
    assert ok_res["ok"] is True
    assert ok_res["affiliate_url"] == "https://links.cuelinks.com/click?c=901&u=abc"
    assert ok_res["campaign"]["name"] == "Agaro"

    # affiliated: false rejected even with HTTP 200
    mock_post.return_value = _MockResp(200, {"data": {"url": raw, "affiliated": False}})
    unaff = client.convert_link(raw)
    assert unaff["ok"] is False
    assert unaff["detail_status"] == "no_eligible_campaign"

    # HTTP 422 mapping for channel, approval, deeplink
    mock_post.return_value = _MockResp(422, {"message": "Channel is not verified"})
    assert client.convert_link(raw)["detail_status"] == "channel_unverified"
    mock_post.return_value = _MockResp(422, {"message": "Campaign requires approval"})
    assert client.convert_link(raw)["detail_status"] == "campaign_approval_required"
    mock_post.return_value = _MockResp(422, {"message": "Deeplink not allowed for campaign"})
    assert client.convert_link(raw)["detail_status"] == "deeplink_not_supported"


@override_settings(
    STRICT_FREE_MODE=True,
    MONTHLY_PAID_API_BUDGET_INR=0,
    CUELINKS_API_KEY="live-test-key",
    CUELINKS_TRACKING_TAG="293452",
)
@patch("requests.get")
@patch("requests.post")
def test_direct_v3_convert_fallback_succeeds_only_on_no_eligible_campaign(mock_post, mock_get):
    user, ws, _, cl_net, aff = _seed_telegram_cuelinks_workspace("agaro-direct-fb", chat_id="555099")
    agaro_url = "https://agarolifestyle.com/products/agaro-elite-blender"

    def _get_side_effect(url, params=None, **kwargs):
        if url.endswith("/channels"):
            return _MockResp(200, {"channels": [{"id": 77, "name": "Main", "status": "verified"}]})
        return _MockResp(200, {"data": [], "meta": {"page": 1, "total": 0, "total_pages": 1}})

    mock_get.side_effect = _get_side_effect
    mock_post.return_value = _MockResp(
        200,
        {
            "data": {
                "tracking_url": "https://clnk.in/agaro-direct-77",
                "campaign": {"id": 901, "name": "Agaro"},
                "affiliated": True,
            }
        },
    )
    res = handle_telegram_v4_command("555099", agaro_url, actor_user=user, resolve_dns=False)
    assert res["ok"] is True
    assert res["affiliate_url"] == "https://clnk.in/agaro-direct-77"
    assert res["merchant"] == "Agaro"
    assert mock_post.call_count == 1
    assert Product.objects.get(id=res["product_id"]).network == cl_net
    assert Product.objects.get(id=res["product_id"]).account == aff



