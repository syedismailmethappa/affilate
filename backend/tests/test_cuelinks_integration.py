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
