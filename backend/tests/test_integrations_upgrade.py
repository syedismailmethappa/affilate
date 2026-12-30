"""Regression tests for Instagram Unified Login, Facebook Pages, Cloudinary, Telegram isolation, and Amazon pricing rules."""
from decimal import Decimal
import sys
import types
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

from django.core.cache import cache
from django.utils import timezone
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import WorkspaceMember
from apps.analytics.models import NotificationChannel
from apps.commerce.models import AffiliateAccount, Product, ProductPriceHistory
from apps.content.services.gemini_service import _build_product_context
from apps.media_pipeline.cloudinary_storage import get_cloudinary_config_status, test_cloudinary_connection
from apps.publishing.models import SocialAccountConnection
from apps.publishing.oauth import build_instagram_auth_url, create_oauth_state


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


def _configure_meta(settings, config_id="cfg_12345"):
    settings.INSTAGRAM_APP_ID = "1234567890"
    settings.INSTAGRAM_APP_SECRET = "super-secret-meta-key"
    settings.INSTAGRAM_CONFIG_ID = config_id
    settings.INSTAGRAM_REDIRECT_URI = "https://affilate-api-zoor.onrender.com/api/v1/publishing/oauth/instagram/callback/"
    settings.INSTAGRAM_OAUTH_SCOPES = ["instagram_basic", "instagram_content_publish", "pages_show_list"]
    settings.FRONTEND_URL = "https://affilate.syedmethappa0987.workers.dev"


def test_build_instagram_auth_url_uses_config_id_without_mixing_scopes(settings):
    _configure_meta(settings, config_id="cfg_unified_999")
    url = build_instagram_auth_url("state-abc")
    params = parse_qs(urlparse(url).query)
    assert params["config_id"] == ["cfg_unified_999"]
    assert "scope" not in params
    assert params["client_id"] == ["1234567890"]
    assert params["redirect_uri"] == [settings.INSTAGRAM_REDIRECT_URI]


def test_build_instagram_auth_url_without_config_id_excludes_instagram_business_scopes(settings):
    _configure_meta(settings, config_id="")
    settings.INSTAGRAM_OAUTH_SCOPES = [
        "instagram_basic",
        "instagram_business_basic",
        "pages_show_list",
    ]
    url = build_instagram_auth_url("state-xyz")
    params = parse_qs(urlparse(url).query)
    assert "config_id" not in params
    scopes = params["scope"][0].split(",")
    assert "instagram_business_basic" not in scopes
    assert "instagram_basic" in scopes


@pytest.mark.django_db
def test_oauth_callback_works_without_jwt_and_rejects_replay(settings, user_a, workspace_a):
    _configure_meta(settings)
    state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")
    client = APIClient()  # No JWT attached

    with (
        patch("apps.publishing.views.exchange_meta_code_for_token", return_value={"access_token": "short-tok"}),
        patch("apps.publishing.views.exchange_long_lived_token", return_value={"access_token": "long-tok"}),
        patch(
            "apps.publishing.views.verify_meta_token_and_app",
            return_value={
                "is_valid": True,
                "app_id": settings.INSTAGRAM_APP_ID,
                "user_id": "meta-u1",
                "expires_at": timezone.now() + timezone.timedelta(days=50),
                "scopes": ["instagram_basic", "instagram_content_publish", "pages_show_list", "pages_read_engagement", "pages_manage_posts"],
                "asset_permissions": [{"scope": "instagram_content_publish", "target_ids": ["ig-100"]}],
            },
        ),
        patch(
            "apps.publishing.views.discover_meta_accounts",
            return_value={
                "pages": [
                    {
                        "id": "page-1",
                        "name": "Alpha Page",
                        "category": "Tech",
                        "tasks": ["CREATE_CONTENT", "MANAGE"],
                        "access_token": "page-tok-1",
                        "can_publish": True,
                        "linked_instagram_id": "ig-100",
                    }
                ],
                "instagram_accounts": [
                    {
                        "id": "ig-100",
                        "username": "alphapicks",
                        "name": "Alpha Picks",
                        "linked_page_id": "page-1",
                        "page_access_token": "page-tok-1",
                    }
                ],
            },
        ),
    ):
        resp = client.get(
            "/api/v1/publishing/oauth/instagram/callback/",
            {"code": "auth-code-1", "state": state},
        )
    assert resp.status_code == 200
    assert resp.data["status"] == "connected"
    assert resp.data["username"] == "alphapicks"
    assert "access_token" not in str(resp.data)

    # Replaying the exact same state must fail
    replay = client.get(
        "/api/v1/publishing/oauth/instagram/callback/",
        {"code": "auth-code-1", "state": state},
    )
    assert replay.status_code == 400


@pytest.mark.django_db
def test_oauth_callback_preserves_existing_token_when_reauth_fails(settings, user_a, workspace_a):
    _configure_meta(settings)
    existing = SocialAccountConnection.objects.create(
        workspace=workspace_a,
        provider=SocialAccountConnection.Provider.INSTAGRAM,
        external_account_id="ig-100",
        username="alphapicks",
        status=SocialAccountConnection.Status.CONNECTED,
        can_publish=True,
        is_selected=True,
    )
    existing.set_access_token("working-existing-token")
    existing.save()
    original_cipher = existing.encrypted_access_token

    state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram", mode="reauthorize")
    client = APIClient()

    with (
        patch("apps.publishing.views.exchange_meta_code_for_token", return_value={"access_token": "bad-short"}),
        patch("apps.publishing.views.exchange_long_lived_token", return_value={"access_token": "bad-long"}),
        patch(
            "apps.publishing.views.verify_meta_token_and_app",
            side_effect=ValueError("Token app_id does not match INSTAGRAM_APP_ID"),
        ),
    ):
        resp = client.get(
            "/api/v1/publishing/oauth/instagram/callback/",
            {"code": "bad-code", "state": state},
        )
    assert resp.status_code == 400
    assert resp.data["existing_token_preserved"] is True
    existing.refresh_from_db()
    assert existing.encrypted_access_token == original_cipher


@pytest.mark.django_db
def test_oauth_callback_rejects_removed_admin(settings, user_a, workspace_a):
    _configure_meta(settings)
    state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")
    WorkspaceMember.objects.filter(workspace=workspace_a, user=user_a).update(role=WorkspaceMember.Role.VIEWER)
    client = APIClient()
    resp = client.get(
        "/api/v1/publishing/oauth/instagram/callback/",
        {"code": "code-1", "state": state},
    )
    assert resp.status_code == 403


@pytest.mark.django_db
def test_workspace_isolation_blocks_cross_tenant_integration_actions(user_b, workspace_a):
    ig = SocialAccountConnection.objects.create(
        workspace=workspace_a,
        provider=SocialAccountConnection.Provider.INSTAGRAM,
        external_account_id="ig-secret",
        username="private_alpha",
        status=SocialAccountConnection.Status.CONNECTED,
        can_publish=True,
    )
    ig.set_access_token("alpha-tok")
    ig.save()

    client = APIClient()
    client.force_authenticate(user=user_b)

    assert client.get(f"/api/v1/publishing/integrations/?workspace={workspace_a.id}").status_code == 403
    assert client.post("/api/v1/publishing/instagram/refresh/", {"workspace": str(workspace_a.id)}, format="json").status_code == 403
    assert client.post("/api/v1/publishing/instagram/disconnect/", {"workspace": str(workspace_a.id)}, format="json").status_code == 403
    assert client.post("/api/v1/publishing/cloudinary/test/", {"workspace": str(workspace_a.id)}, format="json").status_code == 403
    assert client.post("/api/v1/publishing/telegram/test/", {"workspace": str(workspace_a.id), "confirm": True}, format="json").status_code == 403


@pytest.mark.django_db
def test_facebook_pages_env_vars_never_report_connected(settings, user_a, workspace_a):
    _configure_meta(settings)
    client = APIClient()
    client.force_authenticate(user=user_a)
    resp = client.get(f"/api/v1/publishing/integrations/?workspace={workspace_a.id}")
    assert resp.status_code == 200
    assert resp.data["facebook"]["configured"] is True
    assert resp.data["facebook"]["authorized"] is False
    assert resp.data["facebook"]["connected"] is False
    assert resp.data["facebook"]["can_publish"] is False


def test_cloudinary_status_and_test_cleanup_without_leaking_secrets(settings):
    settings.CLOUDINARY_CLOUD_NAME = "demo-cloud"
    settings.CLOUDINARY_API_KEY = "123456"
    settings.CLOUDINARY_API_SECRET = ""
    missing_cfg = get_cloudinary_config_status()
    assert missing_cfg["configured"] is False
    assert "CLOUDINARY_API_SECRET" in missing_cfg["missing"]
    assert "123456" not in str(missing_cfg)

    settings.CLOUDINARY_API_SECRET = "super-secret-value"
    fake_uploader = MagicMock()
    fake_uploader.upload.return_value = {"public_id": "affiliatepilot/healthchecks/healthcheck_abc"}
    fake_uploader.destroy.return_value = {"result": "ok"}
    fake_cloudinary = types.ModuleType("cloudinary")
    fake_cloudinary.config = MagicMock()
    fake_cloudinary.uploader = fake_uploader

    with patch.dict(sys.modules, {"cloudinary": fake_cloudinary, "cloudinary.uploader": fake_uploader}):
        res = test_cloudinary_connection()

    assert res["ok"] is True
    assert res["cleaned_up"] is True
    assert fake_uploader.upload.call_count == 1
    assert fake_uploader.destroy.call_count == 1
    assert "super-secret-value" not in str(res)


@pytest.mark.django_db
def test_telegram_test_requires_confirmation_and_isolates_workspace(settings, user_a, workspace_a, workspace_b):
    settings.TELEGRAM_BOT_TOKEN = "bot-token-test"
    NotificationChannel.objects.create(
        workspace=workspace_a,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="-100999888",
        is_enabled=True,
    )
    client = APIClient()
    client.force_authenticate(user=user_a)

    # Missing explicit confirm must fail with 400
    no_confirm = client.post(
        "/api/v1/publishing/telegram/test/",
        {"workspace": str(workspace_a.id)},
        format="json",
    )
    assert no_confirm.status_code == 400

    with patch("apps.analytics.services.requests.post") as mock_post:
        mock_post.return_value.status_code = 200
        ok_resp = client.post(
            "/api/v1/publishing/telegram/test/",
            {"workspace": str(workspace_a.id), "confirm": True},
            format="json",
        )
        assert ok_resp.status_code == 200
        assert ok_resp.data["ok"] is True
        assert mock_post.call_count == 1
        assert "bot-token-test" not in str(ok_resp.data)

    # Workspace B cannot use Workspace A's destination
    assert NotificationChannel.objects.filter(workspace=workspace_b).count() == 0


@pytest.mark.django_db
def test_manual_amazon_price_hidden_in_storefront_and_gemini_context(workspace_a, amazon_network):
    product = Product.objects.create(
        workspace=workspace_a,
        network=amazon_network,
        title="Studio Headphones",
        merchant="Amazon India",
        category=Product.Category.ELECTRONICS,
        current_price=Decimal("2499.00"),
        original_price=Decimal("3499.00"),
        original_price_verified=True,
        source_url="https://www.amazon.in/dp/B000EXAMPLE",
        affiliate_url="https://www.amazon.in/dp/B000EXAMPLE?tag=demo-21",
        status=Product.Status.APPROVED,
        verified_at=timezone.now(),
    )
    ProductPriceHistory.objects.create(
        product=product,
        price=Decimal("2499.00"),
        source="manual_verification",
    )

    assert product.is_amazon_product is True
    assert product.is_price_authorized is False
    assert product.public_price_display == "Check price on Amazon"

    client = APIClient()
    sf = client.get(f"/api/v1/commerce/storefront/{workspace_a.slug}/")
    assert sf.status_code == 200
    sf_prod = sf.data["products"][0]
    assert sf_prod["current_price"] is None
    assert sf_prod["original_price"] is None
    assert sf_prod["price_restricted"] is True
    assert sf_prod["price_display"] == "Check price on Amazon"

    ctx = _build_product_context(product)
    assert ctx["price_restricted"] is True
    assert ctx["price_display"] == "Check price on Amazon"
    assert "current_price" not in ctx

    # When authorized via connected API account + official PA-API price source, price unlocks.
    account = AffiliateAccount.objects.create(
        workspace=workspace_a,
        network=amazon_network,
        account_label="PA-API Prod",
        status=AffiliateAccount.Status.CONNECTED,
    )
    product.account = account
    product.save(update_fields=["account"])
    ProductPriceHistory.objects.create(
        product=product,
        price=Decimal("2399.00"),
        source="pa_api",
    )
    refreshed = Product.objects.select_related("network", "account").prefetch_related("price_history").get(id=product.id)
    assert refreshed.is_price_authorized is True
