"""Regression tests for Meta Unified Login token inspection, multi-edge IG discovery,
explicit account selection, diagnostics classification, and secret-free logging.
"""
from datetime import datetime, timedelta, timezone as dt_timezone
import logging
from unittest.mock import MagicMock, patch

from django.utils import timezone
import pytest
from rest_framework.test import APIClient

from apps.core.security import decrypt_secret, encrypt_secret
from apps.publishing.models import SocialAccountConnection
from apps.publishing.oauth import (
    create_oauth_state,
    discover_meta_accounts,
    evaluate_instagram_capabilities,
    verify_meta_token_and_app,
)


def _configure_meta(settings):
    settings.INSTAGRAM_APP_ID = "1234567890"
    settings.INSTAGRAM_APP_SECRET = "super-secret-meta-key"
    settings.INSTAGRAM_CONFIG_ID = "cfg_unified_123"
    settings.INSTAGRAM_REDIRECT_URI = (
        "https://affilate-api-zoor.onrender.com/api/v1/publishing/oauth/instagram/callback/"
    )
    settings.FRONTEND_URL = "https://affilate.syedmethappa0987.workers.dev"


def _mock_response(payload, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.content = b"1"
    resp.json.return_value = payload
    return resp


@pytest.mark.django_db
def test_verify_system_user_non_expiring_token_and_reject_invalid(settings):
    _configure_meta(settings)

    # Valid non-expiring SYSTEM_USER token (expires_at == 0)
    with patch(
        "apps.publishing.oauth.requests.get",
        return_value=_mock_response(
            {
                "data": {
                    "is_valid": True,
                    "type": "SYSTEM_USER",
                    "app_id": settings.INSTAGRAM_APP_ID,
                    "user_id": "sys_001",
                    "expires_at": 0,
                    "scopes": ["instagram_basic", "instagram_content_publish"],
                    "granular_scopes": [
                        {"scope": "instagram_basic", "target_ids": ["17841400001"]},
                        {"scope": "instagram_content_publish", "target_ids": ["17841400001"]},
                    ],
                }
            }
        ),
    ):
        info = verify_meta_token_and_app("sys-token-value")
    assert info["is_valid"] is True
    assert info["token_type"] == "SYSTEM_USER"
    assert info["is_non_expiring"] is True
    assert info["expires_at"] is None
    assert info["app_id"] == settings.INSTAGRAM_APP_ID

    # Wrong app_id must be rejected
    with patch(
        "apps.publishing.oauth.requests.get",
        return_value=_mock_response(
            {
                "data": {
                    "is_valid": True,
                    "type": "SYSTEM_USER",
                    "app_id": "9999999999",
                    "expires_at": 0,
                    "scopes": ["instagram_basic"],
                }
            }
        ),
    ):
        with pytest.raises(ValueError, match="app_id"):
            verify_meta_token_and_app("wrong-app-token")

    # Non-zero past expires_at must be rejected
    past_ts = int((datetime.now(tz=dt_timezone.utc) - timedelta(hours=2)).timestamp())
    with patch(
        "apps.publishing.oauth.requests.get",
        return_value=_mock_response(
            {
                "data": {
                    "is_valid": True,
                    "type": "USER",
                    "app_id": settings.INSTAGRAM_APP_ID,
                    "expires_at": past_ts,
                    "scopes": ["instagram_basic"],
                }
            }
        ),
    ):
        with pytest.raises(ValueError, match="expired"):
            verify_meta_token_and_app("expired-user-token")


def test_system_user_empty_me_accounts_discovers_assigned_instagram_with_pagination():
    page2_url = "https://graph.facebook.com/v22.0/me/assigned_instagram_accounts?after=CURSOR_2"

    def fake_get(url, params=None, timeout=15):
        if url.endswith("/me/assigned_instagram_accounts"):
            return _mock_response(
                {
                    "data": [{"id": "17841400101", "username": "first_shop", "name": "First Shop"}],
                    "paging": {"next": page2_url},
                }
            )
        if url == page2_url:
            # paging.next already includes query params; verify caller does not double-pass params.
            assert params is None
            return _mock_response(
                {
                    "data": [{"id": "17841400102", "username": "second_shop", "name": "Second Shop"}],
                }
            )
        if url.endswith("/me/assigned_pages") or url.endswith("/me/accounts"):
            return _mock_response({"data": []})
        return _mock_response({"data": []})

    debug_info = {
        "token_type": "SYSTEM_USER",
        "scopes": ["instagram_basic", "instagram_content_publish"],
        "asset_permissions": [],
    }
    with patch("apps.publishing.oauth.requests.get", side_effect=fake_get):
        result = discover_meta_accounts("sys-token-xyz", debug_info=debug_info)

    assert len(result["pages"]) == 0
    assert [a["id"] for a in result["instagram_accounts"]] == ["17841400101", "17841400102"]
    assert result["diagnostics"]["classification"] == "ok"
    assert result["diagnostics"]["token_type"] == "SYSTEM_USER"


def test_granular_scopes_discovery_deduplicates_and_tolerates_unauthorized_target():
    def fake_get(url, params=None, timeout=15):
        if url.endswith("/me/assigned_instagram_accounts"):
            return _mock_response(
                {"data": [{"id": "17841400201", "username": "dedup_acct", "name": "Dedup Account"}]}
            )
        if url.endswith("/me/assigned_pages") or url.endswith("/me/accounts"):
            return _mock_response({"data": []})
        if url.endswith("/555001"):
            return _mock_response(
                {
                    "id": "555001",
                    "name": "Authorized Brand Page",
                    "category": "Retail",
                    "tasks": ["CREATE_CONTENT", "MANAGE"],
                    "access_token": "page-tok-555",
                    "instagram_business_account": {
                        "id": "17841400201",  # duplicate of assigned_instagram_accounts
                        "username": "dedup_acct",
                        "name": "Dedup Account",
                    },
                }
            )
        if url.endswith("/17841400202"):
            return _mock_response(
                {"id": "17841400202", "username": "granular_only", "name": "Granular IG"}
            )
        if url.endswith("/17841499999"):
            return _mock_response(
                {"error": {"code": 200, "message": "Permissions error for asset"}},
                status_code=403,
            )
        return _mock_response({"data": []})

    debug_info = {
        "token_type": "SYSTEM_USER",
        "scopes": ["instagram_basic", "instagram_content_publish", "pages_show_list"],
        "asset_permissions": [
            {"scope": "pages_show_list", "target_ids": ["555001"]},
            {"scope": "instagram_basic", "target_ids": ["17841400201", "17841400202", "17841499999"]},
        ],
    }
    with patch("apps.publishing.oauth.requests.get", side_effect=fake_get):
        result = discover_meta_accounts("sys-token-gran", debug_info=debug_info)

    ids = [a["id"] for a in result["instagram_accounts"]]
    assert ids == ["17841400201", "17841400202"]
    # Duplicate merged linked_page_id and page_access_token cleanly.
    merged = result["instagram_accounts"][0]
    assert merged["linked_page_id"] == "555001"
    assert merged["page_access_token"] == "page-tok-555"
    assert result["diagnostics"]["unauthorized_assets"] == 1


def test_discovery_diagnostic_classifications():
    # 1. missing_permissions
    with patch("apps.publishing.oauth.requests.get", return_value=_mock_response({"data": []})):
        res_missing = discover_meta_accounts(
            "tok", debug_info={"token_type": "SYSTEM_USER", "scopes": ["instagram_basic"], "asset_permissions": []}
        )
    assert res_missing["diagnostics"]["classification"] == "missing_permissions"

    # 2. empty_account_list
    with patch("apps.publishing.oauth.requests.get", return_value=_mock_response({"data": []})):
        res_empty = discover_meta_accounts(
            "tok",
            debug_info={
                "token_type": "SYSTEM_USER",
                "scopes": ["instagram_basic", "instagram_content_publish"],
                "asset_permissions": [],
            },
        )
    assert res_empty["diagnostics"]["classification"] == "empty_account_list"

    # 3. missing_asset_assignments (target_id listed but denied)
    def denied_target(url, params=None, timeout=15):
        if url.endswith("/17841488888"):
            return _mock_response({"error": {"code": 200, "message": "Denied"}}, status_code=403)
        return _mock_response({"data": []})

    with patch("apps.publishing.oauth.requests.get", side_effect=denied_target):
        res_unauth = discover_meta_accounts(
            "tok",
            debug_info={
                "token_type": "SYSTEM_USER",
                "scopes": ["instagram_basic", "instagram_content_publish"],
                "asset_permissions": [{"scope": "instagram_basic", "target_ids": ["17841488888"]}],
            },
        )
    assert res_unauth["diagnostics"]["classification"] == "missing_asset_assignments"

    # 4. api_failure
    with patch(
        "apps.publishing.oauth.requests.get",
        return_value=_mock_response({"error": {"code": 1, "message": "Temporary Meta error"}}, status_code=500),
    ):
        res_api = discover_meta_accounts(
            "tok",
            debug_info={
                "token_type": "SYSTEM_USER",
                "scopes": ["instagram_basic", "instagram_content_publish"],
                "asset_permissions": [],
            },
        )
    assert res_api["diagnostics"]["classification"] == "api_failure"


def test_evaluate_instagram_capabilities_enforces_granular_target_ids():
    caps = evaluate_instagram_capabilities(
        granted_scopes=["instagram_basic", "instagram_content_publish"],
        asset_permissions=[
            {"scope": "instagram_basic", "target_ids": ["11111"]},
            {"scope": "instagram_content_publish", "target_ids": ["11111"]},
        ],
        account_id="22222",
    )
    assert caps["can_publish"] is False
    assert any("instagram_basic" in m for m in caps["missing_permissions"])
    assert any("instagram_content_publish" in m for m in caps["missing_permissions"])


@pytest.mark.django_db
def test_multiple_accounts_require_explicit_selection_and_respect_workspace_isolation(
    settings, user_a, user_b, workspace_a, workspace_b, caplog
):
    _configure_meta(settings)
    raw_state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")
    raw_code = "SENSITIVE_OAUTH_CODE_987"
    raw_token = "SENSITIVE_META_TOKEN_654"

    client = APIClient()
    with (
        caplog.at_level(logging.INFO),
        patch(
            "apps.publishing.views.exchange_meta_code_for_token",
            return_value={"access_token": raw_token},
        ),
        patch(
            "apps.publishing.views.exchange_long_lived_token",
            return_value={"access_token": raw_token},
        ),
        patch(
            "apps.publishing.views.verify_meta_token_and_app",
            return_value={
                "is_valid": True,
                "token_type": "SYSTEM_USER",
                "app_id": settings.INSTAGRAM_APP_ID,
                "user_id": "sys_multi",
                "expires_at": None,
                "is_non_expiring": True,
                "scopes": ["instagram_basic", "instagram_content_publish"],
                "asset_permissions": [
                    {"scope": "instagram_basic", "target_ids": ["17841401", "17841402"]},
                    {"scope": "instagram_content_publish", "target_ids": ["17841401", "17841402"]},
                ],
            },
        ),
        patch(
            "apps.publishing.views.discover_meta_accounts",
            return_value={
                "pages": [],
                "instagram_accounts": [
                    {"id": "17841401", "username": "news_channel", "name": "News Channel", "discovery_sources": ["assigned_instagram_accounts"]},
                    {"id": "17841402", "username": "products_channel", "name": "Products Channel", "discovery_sources": ["assigned_instagram_accounts"]},
                ],
                "diagnostics": {"token_type": "SYSTEM_USER", "classification": "ok"},
            },
        ),
    ):
        resp = client.get(
            "/api/v1/publishing/oauth/instagram/callback/",
            {"code": raw_code, "state": raw_state},
        )

    assert resp.status_code == 200
    assert resp.data["status"] == "selection_required"
    assert resp.data["accounts_count"] == 2

    # Neither account may be auto-selected.
    rows = SocialAccountConnection.objects.filter(
        workspace=workspace_a, provider=SocialAccountConnection.Provider.INSTAGRAM
    )
    assert rows.count() == 2
    assert rows.filter(is_selected=True).count() == 0

    # Ensure secrets never appear in API payload or captured logs.
    combined_logs = " ".join(r.getMessage() for r in caplog.records)
    for secret in (raw_code, raw_state, raw_token, settings.INSTAGRAM_APP_SECRET):
        assert secret not in str(resp.data)
        assert secret not in combined_logs

    # Unauthenticated select call rejected.
    assert (
        client.post(
            "/api/v1/publishing/instagram/select/",
            {"workspace": str(workspace_a.id), "account_id": "17841402"},
            format="json",
        ).status_code
        == 401
    )

    # Cross-workspace user_b cannot select workspace_a account.
    client.force_authenticate(user=user_b)
    assert (
        client.post(
            "/api/v1/publishing/instagram/select/",
            {"workspace": str(workspace_a.id), "account_id": "17841402"},
            format="json",
        ).status_code
        == 403
    )

    # Workspace owner user_a explicitly selects the second account.
    client.force_authenticate(user=user_a)
    select_resp = client.post(
        "/api/v1/publishing/instagram/select/",
        {"workspace": str(workspace_a.id), "account_id": "17841402"},
        format="json",
    )
    assert select_resp.status_code == 200
    assert select_resp.data["selected_account"]["external_account_id"] == "17841402"
    assert select_resp.data["selected_account"]["can_publish"] is True

    assert SocialAccountConnection.objects.get(workspace=workspace_a, external_account_id="17841401").is_selected is False
    assert SocialAccountConnection.objects.get(workspace=workspace_a, external_account_id="17841402").is_selected is True


@pytest.mark.django_db
def test_classic_user_token_and_failed_reauth_preserves_existing_token(settings, user_a, workspace_a):
    _configure_meta(settings)
    client = APIClient()

    # Classic USER token via /me/accounts linked instagram_business_account
    state_ok = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")
    future_exp = timezone.now() + timedelta(days=60)
    with (
        patch("apps.publishing.views.exchange_meta_code_for_token", return_value={"access_token": "classic-tok"}),
        patch("apps.publishing.views.exchange_long_lived_token", return_value={"access_token": "classic-long-tok"}),
        patch(
            "apps.publishing.views.verify_meta_token_and_app",
            return_value={
                "is_valid": True,
                "token_type": "USER",
                "app_id": settings.INSTAGRAM_APP_ID,
                "user_id": "usr_1",
                "expires_at": future_exp,
                "is_non_expiring": False,
                "scopes": ["instagram_basic", "instagram_content_publish", "pages_show_list"],
                "asset_permissions": [],
            },
        ),
        patch(
            "apps.publishing.oauth.requests.get",
            side_effect=lambda url, params=None, timeout=15: _mock_response(
                {
                    "data": [
                        {
                            "id": "page_77",
                            "name": "Classic Brand Page",
                            "tasks": ["CREATE_CONTENT"],
                            "access_token": "page-77-tok",
                            "instagram_business_account": {"id": "17841477", "username": "classic_brand", "name": "Classic Brand"},
                        }
                    ]
                    if url.endswith("/me/accounts")
                    else []
                }
            ),
        ),
    ):
        ok_resp = client.get(
            "/api/v1/publishing/oauth/instagram/callback/",
            {"code": "classic-code", "state": state_ok},
        )
    assert ok_resp.status_code == 200
    assert ok_resp.data["status"] == "connected"
    assert ok_resp.data["account_id"] == "17841477"

    # Seed known encrypted token and verify empty discovery preserves it.
    conn = SocialAccountConnection.objects.get(workspace=workspace_a, external_account_id="17841477")
    conn.encrypted_access_token = encrypt_secret("PRESERVE_ME_TOKEN")
    conn.save(update_fields=["encrypted_access_token"])

    state_fail = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")
    with (
        patch("apps.publishing.views.exchange_meta_code_for_token", return_value={"access_token": "new-tok"}),
        patch("apps.publishing.views.exchange_long_lived_token", return_value={"access_token": "new-tok"}),
        patch(
            "apps.publishing.views.verify_meta_token_and_app",
            return_value={
                "is_valid": True,
                "token_type": "SYSTEM_USER",
                "app_id": settings.INSTAGRAM_APP_ID,
                "user_id": "sys_1",
                "expires_at": None,
                "is_non_expiring": True,
                "scopes": ["instagram_basic"],
                "asset_permissions": [],
            },
        ),
        patch(
            "apps.publishing.views.discover_meta_accounts",
            return_value={
                "pages": [],
                "instagram_accounts": [],
                "diagnostics": {"token_type": "SYSTEM_USER", "classification": "missing_permissions"},
            },
        ),
    ):
        fail_resp = client.get(
            "/api/v1/publishing/oauth/instagram/callback/",
            {"code": "fail-code", "state": state_fail},
        )

    assert fail_resp.status_code == 400
    assert fail_resp.data["existing_token_preserved"] is True
    assert fail_resp.data["diagnostics"]["classification"] == "missing_permissions"
    conn.refresh_from_db()
    assert decrypt_secret(conn.encrypted_access_token) == "PRESERVE_ME_TOKEN"
