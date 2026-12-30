"""Regression tests for PostgreSQL-backed OAuthState persistence, hashing, expiry, concurrency, and security."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.db import close_old_connections, connection
from django.utils import timezone
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import WorkspaceMember
from apps.core.security import sanitize_error_message
from apps.publishing.models import OAuthState, SocialAccountConnection
from apps.publishing.oauth import (
    STATE_TTL_SECONDS,
    cleanup_expired_oauth_states,
    consume_oauth_state,
    create_oauth_state,
    hash_oauth_state,
)


def _configure_meta(settings):
    settings.INSTAGRAM_APP_ID = "1234567890"
    settings.INSTAGRAM_APP_SECRET = "super-secret-meta-key"
    settings.INSTAGRAM_CONFIG_ID = "cfg_unified_123"
    settings.INSTAGRAM_REDIRECT_URI = "https://affilate-api-zoor.onrender.com/api/v1/publishing/oauth/instagram/callback/"
    settings.FRONTEND_URL = "https://affilate.syedmethappa0987.workers.dev"


@pytest.mark.django_db
def test_state_stored_hashed_and_survives_cache_clear(workspace_a, user_a):
    raw_state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram", mode="connect")
    expected_hash = hash_oauth_state(raw_state)

    row = OAuthState.objects.get(token_hash=expected_hash)
    assert row.token_hash != raw_state
    assert len(row.token_hash) == 64
    assert str(row.workspace_id) == str(workspace_a.id)
    assert str(row.user_id) == str(user_a.id)
    assert row.consumed_at is None
    ttl_diff = (row.expires_at - timezone.now()).total_seconds()
    assert 580 <= ttl_diff <= STATE_TTL_SECONDS + 2

    # Simulate another Gunicorn worker or restart where process-local cache is empty.
    cache.clear()
    record = consume_oauth_state(raw_state, expected_provider="instagram")
    assert record["workspace_id"] == str(workspace_a.id)
    assert record["user_id"] == str(user_a.id)

    row.refresh_from_db()
    assert row.consumed_at is not None


@pytest.mark.django_db
def test_expired_state_is_rejected_and_not_consumed(workspace_a, user_a):
    raw_state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")
    row = OAuthState.objects.get(token_hash=hash_oauth_state(raw_state))
    row.expires_at = timezone.now() - timedelta(seconds=1)
    row.save(update_fields=["expires_at"])

    with pytest.raises(ValueError, match="expired"):
        consume_oauth_state(raw_state, expected_provider="instagram")

    row.refresh_from_db()
    assert row.consumed_at is None


@pytest.mark.django_db
def test_invalid_missing_and_wrong_provider_states(workspace_a, user_a):
    with pytest.raises(ValueError, match="Missing"):
        consume_oauth_state("", expected_provider="instagram")
    with pytest.raises(ValueError, match="Missing"):
        consume_oauth_state("   ", expected_provider="instagram")
    with pytest.raises(ValueError, match="Invalid"):
        consume_oauth_state("nonexistent-state-token-value", expected_provider="instagram")

    raw_state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")
    with pytest.raises(ValueError, match="provider mismatch"):
        consume_oauth_state(raw_state, expected_provider="facebook_page")

    # Wrong-provider attempt must NOT consume the legitimate Instagram state.
    record = consume_oauth_state(raw_state, expected_provider="instagram")
    assert record["provider"] == "instagram"


@pytest.mark.django_db
def test_replayed_state_rejected(workspace_a, user_a):
    raw_state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")
    consume_oauth_state(raw_state, expected_provider="instagram")

    with pytest.raises(ValueError, match="already been used"):
        consume_oauth_state(raw_state, expected_provider="instagram")


@pytest.mark.django_db(transaction=True)
def test_concurrent_state_consumption_allows_exactly_one_winner(workspace_a, user_a):
    raw_state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")

    def attempt(_idx: int) -> bool:
        close_old_connections()
        try:
            consume_oauth_state(raw_state, expected_provider="instagram")
            return True
        except Exception:
            return False
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(attempt, range(4)))

    assert results.count(True) == 1
    assert results.count(False) == 3


@pytest.mark.django_db
def test_callback_enforces_workspace_isolation_and_revoked_membership(settings, user_a, user_b, workspace_a, workspace_b):
    _configure_meta(settings)
    client = APIClient()

    # State bound to workspace_a by user_a cannot connect workspace_b when user_a membership is revoked.
    revoked_state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")
    WorkspaceMember.objects.filter(workspace=workspace_a, user=user_a).update(is_active=False)
    revoked_resp = client.get(
        "/api/v1/publishing/oauth/instagram/callback/",
        {"code": "code-123", "state": revoked_state},
    )
    assert revoked_resp.status_code == 403

    # Deactivated initiating user is also rejected even if membership row is active.
    WorkspaceMember.objects.filter(workspace=workspace_a, user=user_a).update(is_active=True)
    user_a.is_active = False
    user_a.save(update_fields=["is_active"])
    deactivated_state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")
    deactivated_resp = client.get(
        "/api/v1/publishing/oauth/instagram/callback/",
        {"code": "code-456", "state": deactivated_state},
    )
    assert deactivated_resp.status_code == 403

    # Restore user_a and confirm state strictly resolves workspace_a (never workspace_b).
    user_a.is_active = True
    user_a.save(update_fields=["is_active"])
    valid_state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")
    settings.INSTAGRAM_APP_SECRET = ""
    ok_resp = client.get(
        "/api/v1/publishing/oauth/instagram/callback/",
        {"code": "code-789", "state": valid_state},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.data["workspace_id"] == str(workspace_a.id)
    assert ok_resp.data["workspace_id"] != str(workspace_b.id)
    assert SocialAccountConnection.objects.filter(workspace=workspace_b).count() == 0


@pytest.mark.django_db
def test_protected_endpoints_still_require_jwt(workspace_a):
    client = APIClient()
    assert client.post("/api/v1/publishing/oauth/instagram/start/", {"workspace": str(workspace_a.id)}, format="json").status_code == 401
    assert client.get(f"/api/v1/publishing/integrations/?workspace={workspace_a.id}").status_code == 401
    assert client.post("/api/v1/publishing/instagram/refresh/", {"workspace": str(workspace_a.id)}, format="json").status_code == 401
    assert client.post("/api/v1/publishing/instagram/disconnect/", {"workspace": str(workspace_a.id)}, format="json").status_code == 401
    assert client.post("/api/v1/publishing/facebook/pages/discover/", {"workspace": str(workspace_a.id)}, format="json").status_code == 401
    assert client.post("/api/v1/publishing/cloudinary/test/", {"workspace": str(workspace_a.id)}, format="json").status_code == 401
    assert client.post("/api/v1/publishing/telegram/test/", {"workspace": str(workspace_a.id), "confirm": True}, format="json").status_code == 401


@pytest.mark.django_db
def test_bounded_expired_state_cleanup(workspace_a, user_a):
    past = timezone.now() - timedelta(minutes=20)
    future = timezone.now() + timedelta(minutes=10)

    for i in range(5):
        OAuthState.objects.create(
            token_hash=hash_oauth_state(f"expired-token-{i}"),
            workspace=workspace_a,
            user=user_a,
            provider="instagram",
            expires_at=past - timedelta(seconds=i),
        )
    active = OAuthState.objects.create(
        token_hash=hash_oauth_state("still-valid-token"),
        workspace=workspace_a,
        user=user_a,
        provider="instagram",
        expires_at=future,
    )

    deleted = cleanup_expired_oauth_states(batch_size=3)
    assert deleted == 3
    assert OAuthState.objects.filter(id=active.id).exists()
    assert OAuthState.objects.filter(expires_at__lte=timezone.now()).count() == 2

    deleted_rest = cleanup_expired_oauth_states(batch_size=10)
    assert deleted_rest == 2
    assert OAuthState.objects.filter(id=active.id).exists()


def test_sanitize_error_message_redacts_oauth_secrets():
    raw = "Callback failed code=AUTH_CODE_123&state=RAW_STATE_999&access_token=TOK_ABC&fb_exchange_token=EXCH_XYZ&secret=APP_SECRET"
    cleaned = sanitize_error_message(raw)
    assert "AUTH_CODE_123" not in cleaned
    assert "RAW_STATE_999" not in cleaned
    assert "TOK_ABC" not in cleaned
    assert "EXCH_XYZ" not in cleaned
    assert "APP_SECRET" not in cleaned
    assert "[REDACTED]" in cleaned
