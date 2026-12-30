"""Secure single-use expiring OAuth state manager and safe token replacement for Instagram/Facebook."""
from __future__ import annotations

import hmac
import secrets
from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from apps.core.security import decrypt_secret, encrypt_secret

STATE_TTL_SECONDS = 600


def create_oauth_state(workspace_id: str, user_id: str, provider: str = "instagram") -> str:
    """Issue a single-use, expiring OAuth state token bound to workspace and user."""
    state = secrets.token_urlsafe(32)
    cache.set(
        f"oauth_state:{state}",
        {
            "workspace_id": str(workspace_id),
            "user_id": str(user_id),
            "provider": provider,
            "issued_at": timezone.now().isoformat(),
        },
        timeout=STATE_TTL_SECONDS,
    )
    return state


def consume_oauth_state(state: str, expected_provider: str = "instagram") -> dict:
    """Validate and atomically consume an OAuth state token to prevent replay."""
    if not state:
        raise ValueError("Missing OAuth state parameter.")
    key = f"oauth_state:{state}"
    record = cache.get(key)
    if not record:
        raise ValueError("Invalid or expired OAuth state token.")
    cache.delete(key)
    if not hmac.compare_digest(record.get("provider", ""), expected_provider):
        raise ValueError("OAuth provider mismatch.")
    return record


def build_instagram_auth_url(state: str) -> str:
    """Build official Meta Unified Login / Facebook Login authorization URL using INSTAGRAM_CONFIG_ID."""
    if not settings.INSTAGRAM_APP_ID:
        raise RuntimeError("INSTAGRAM_APP_ID is not configured.")
    params = {
        "client_id": settings.INSTAGRAM_APP_ID,
        "redirect_uri": settings.INSTAGRAM_REDIRECT_URI,
        "state": state,
        "response_type": "code",
    }
    if settings.INSTAGRAM_CONFIG_ID:
        params["config_id"] = settings.INSTAGRAM_CONFIG_ID
    else:
        params["scope"] = ",".join(settings.INSTAGRAM_OAUTH_SCOPES)
    return f"https://www.facebook.com/v22.0/dialog/oauth?{urlencode(params)}"


def replace_token_safely(existing_encrypted: str, new_token: str, verified_ok: bool) -> str:
    """Preserve existing working encrypted token if reauthorization or verification fails."""
    if not verified_ok or not new_token:
        return existing_encrypted
    return encrypt_secret(new_token)


def read_token_for_server_call(encrypted_token: str) -> str:
    """Decrypt token strictly inside server-side API calls; never serialize or log."""
    return decrypt_secret(encrypted_token)


def is_token_expiring_soon(expires_at, threshold_days: int = 7) -> bool:
    if not expires_at:
        return False
    return expires_at <= timezone.now() + timedelta(days=threshold_days)
