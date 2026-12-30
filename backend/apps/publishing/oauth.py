"""Secure Meta Unified Login / Facebook Login OAuth helpers and permission verification.

Reuses existing contract functions while adding real code exchange, /debug_token app ownership
verification, linked Instagram Professional account lookup, Facebook Page discovery, and
asset-scoped permission evaluation. Never exposes raw access tokens or mixes incompatible scopes.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.security import decrypt_secret, encrypt_secret, sanitize_error_message
from .models import OAuthState

STATE_TTL_SECONDS = 600
CLEANUP_BATCH_SIZE = 200
REQUEST_TIMEOUT = 15

INSTAGRAM_PUBLISH_SCOPES = {"instagram_basic", "instagram_content_publish"}
FACEBOOK_PUBLISH_SCOPES = {"pages_show_list", "pages_read_engagement", "pages_manage_posts"}


def _graph_base() -> str:
    version = getattr(settings, "META_GRAPH_API_VERSION", "v22.0")
    return f"https://graph.facebook.com/{version}"


def hash_oauth_state(raw_state: str) -> str:
    """Return the SHA-256 hex digest of a raw OAuth state token. Raw values are never persisted."""
    return hashlib.sha256(raw_state.encode("utf-8")).hexdigest()


def cleanup_expired_oauth_states(batch_size: int = CLEANUP_BATCH_SIZE) -> int:
    """Delete expired OAuth state records in a bounded batch to avoid unbounded table scans."""
    safe_batch = max(1, min(int(batch_size), 1000))
    now = timezone.now()
    with transaction.atomic():
        expired_ids = list(
            OAuthState.objects.filter(expires_at__lte=now)
            .order_by("expires_at")
            .values_list("id", flat=True)[:safe_batch]
        )
        if not expired_ids:
            return 0
        deleted_count, _ = OAuthState.objects.filter(id__in=expired_ids).delete()
    return deleted_count


def create_oauth_state(
    workspace_id: str,
    user_id: str,
    provider: str = "instagram",
    mode: str = "connect",
) -> str:
    """Issue a persistent, single-use, expiring OAuth state token stored hashed in PostgreSQL."""
    # Opportunistic bounded cleanup so expired records do not accumulate indefinitely.
    try:
        cleanup_expired_oauth_states(batch_size=50)
    except Exception:
        # Cleanup must never block initiating a valid OAuth flow.
        pass

    raw_state = secrets.token_urlsafe(32)
    token_hash = hash_oauth_state(raw_state)
    expires_at = timezone.now() + timedelta(seconds=STATE_TTL_SECONDS)

    OAuthState.objects.create(
        token_hash=token_hash,
        workspace_id=workspace_id,
        user_id=user_id,
        provider=provider,
        mode="reauthorize" if mode == "reauthorize" else "connect",
        expires_at=expires_at,
    )
    return raw_state


def consume_oauth_state(state: str, expected_provider: str = "instagram") -> dict:
    """Atomically validate and consume a hashed OAuth state row inside a database transaction."""
    if not state or not isinstance(state, str) or not state.strip():
        raise ValueError("Missing OAuth state parameter.")

    token_hash = hash_oauth_state(state.strip())
    now = timezone.now()

    with transaction.atomic():
        # Atomic conditional UPDATE guarantees exactly one worker/request can consume the state.
        updated = OAuthState.objects.filter(
            token_hash=token_hash,
            provider=expected_provider,
            consumed_at__isnull=True,
            expires_at__gt=now,
        ).update(consumed_at=now)

        if updated != 1:
            existing = (
                OAuthState.objects.filter(token_hash=token_hash)
                .only("provider", "consumed_at", "expires_at")
                .first()
            )
            if not existing:
                raise ValueError("Invalid OAuth state token.")
            if not hmac.compare_digest(existing.provider or "", expected_provider):
                raise ValueError("OAuth provider mismatch.")
            if existing.consumed_at is not None:
                raise ValueError("OAuth state token has already been used.")
            if existing.expires_at <= now:
                raise ValueError("OAuth state token has expired.")
            raise ValueError("Invalid or expired OAuth state token.")

        record = (
            OAuthState.objects.only(
                "id",
                "workspace_id",
                "user_id",
                "provider",
                "mode",
                "created_at",
                "expires_at",
                "consumed_at",
            )
            .get(token_hash=token_hash)
        )

    if not record.workspace_id or not record.user_id:
        raise ValueError("OAuth state is missing workspace or user binding.")

    return {
        "id": str(record.id),
        "workspace_id": str(record.workspace_id),
        "user_id": str(record.user_id),
        "provider": record.provider,
        "mode": record.mode,
        "issued_at": record.created_at.isoformat() if record.created_at else now.isoformat(),
        "expires_at": record.expires_at.isoformat(),
        "consumed_at": record.consumed_at.isoformat() if record.consumed_at else now.isoformat(),
    }


def get_meta_config_status() -> dict[str, Any]:
    has_app_id = bool((settings.INSTAGRAM_APP_ID or "").strip())
    has_secret = bool((settings.INSTAGRAM_APP_SECRET or "").strip())
    has_config_id = bool((settings.INSTAGRAM_CONFIG_ID or "").strip())
    redirect_uri = (settings.INSTAGRAM_REDIRECT_URI or "").strip()
    return {
        "configured": has_app_id and has_secret and bool(redirect_uri),
        "app_id_present": has_app_id,
        "app_secret_present": has_secret,
        "config_id_present": has_config_id,
        "login_mode": "unified_config_id" if has_config_id else "facebook_login_scopes",
        "redirect_uri": redirect_uri,
    }


def build_instagram_auth_url(state: str, force_reauth: bool = False) -> str:
    """Build official Meta Unified Login URL using INSTAGRAM_CONFIG_ID when present.

    Never mixes incompatible Instagram Login and Facebook Login scopes with config_id.
    """
    if not settings.INSTAGRAM_APP_ID:
        raise RuntimeError("INSTAGRAM_APP_ID is not configured.")
    params: dict[str, str] = {
        "client_id": settings.INSTAGRAM_APP_ID,
        "redirect_uri": settings.INSTAGRAM_REDIRECT_URI,
        "state": state,
        "response_type": "code",
    }
    if settings.INSTAGRAM_CONFIG_ID:
        # Meta Unified Login manages permissions inside the configuration_id.
        params["config_id"] = settings.INSTAGRAM_CONFIG_ID
    else:
        # Only use Facebook Login scopes (never mix instagram_business_* standalone scopes).
        safe_scopes = [
            s.strip()
            for s in settings.INSTAGRAM_OAUTH_SCOPES
            if s.strip() and not s.strip().startswith("instagram_business_")
        ]
        params["scope"] = ",".join(safe_scopes)
    if force_reauth:
        params["auth_type"] = "rerequest"
    version = getattr(settings, "META_GRAPH_API_VERSION", "v22.0")
    return f"https://www.facebook.com/{version}/dialog/oauth?{urlencode(params)}"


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


def exchange_meta_code_for_token(code: str) -> dict[str, Any]:
    """Exchange OAuth authorization code for a short-lived Meta user token server-side."""
    if not settings.INSTAGRAM_APP_ID or not settings.INSTAGRAM_APP_SECRET:
        raise RuntimeError("Meta app credentials (INSTAGRAM_APP_ID / INSTAGRAM_APP_SECRET) are missing.")
    resp = requests.get(
        f"{_graph_base()}/oauth/access_token",
        params={
            "client_id": settings.INSTAGRAM_APP_ID,
            "client_secret": settings.INSTAGRAM_APP_SECRET,
            "redirect_uri": settings.INSTAGRAM_REDIRECT_URI,
            "code": code,
        },
        timeout=REQUEST_TIMEOUT,
    )
    payload = resp.json() if resp.content else {}
    if resp.status_code != 200 or "access_token" not in payload:
        err = payload.get("error", {}).get("message", f"HTTP {resp.status_code}")
        raise ValueError(sanitize_error_message(f"Meta token exchange failed: {err}"))
    return payload


def exchange_long_lived_token(short_token: str) -> dict[str, Any]:
    """Upgrade a short-lived user token to a long-lived token (if supported by Meta)."""
    resp = requests.get(
        f"{_graph_base()}/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": settings.INSTAGRAM_APP_ID,
            "client_secret": settings.INSTAGRAM_APP_SECRET,
            "fb_exchange_token": short_token,
        },
        timeout=REQUEST_TIMEOUT,
    )
    payload = resp.json() if resp.content else {}
    if resp.status_code == 200 and payload.get("access_token"):
        return payload
    # Keep short-lived token fallback with explicit error avoided; caller verifies via /debug_token.
    return {"access_token": short_token, "expires_in": None}


def verify_meta_token_and_app(access_token: str) -> dict[str, Any]:
    """Verify Meta token validity, expiration, app ownership, and granted scopes via /debug_token."""
    if not settings.INSTAGRAM_APP_ID or not settings.INSTAGRAM_APP_SECRET:
        raise RuntimeError("Meta app credentials are not configured.")
    app_access_token = f"{settings.INSTAGRAM_APP_ID}|{settings.INSTAGRAM_APP_SECRET}"
    resp = requests.get(
        f"{_graph_base()}/debug_token",
        params={"input_token": access_token, "access_token": app_access_token},
        timeout=REQUEST_TIMEOUT,
    )
    payload = resp.json() if resp.content else {}
    data = payload.get("data", {})
    if resp.status_code != 200 or not data.get("is_valid"):
        err = data.get("error", {}).get("message") or payload.get("error", {}).get("message") or "Invalid token"
        raise ValueError(sanitize_error_message(f"Meta token verification failed: {err}"))

    token_app_id = str(data.get("app_id", ""))
    if not hmac.compare_digest(token_app_id, str(settings.INSTAGRAM_APP_ID)):
        raise ValueError("Token app_id does not match INSTAGRAM_APP_ID (app ownership verification failed).")

    expires_ts = data.get("expires_at")
    expires_at = None
    if expires_ts and int(expires_ts) > 0:
        expires_at = datetime.fromtimestamp(int(expires_ts), tz=dt_timezone.utc)

    granular = data.get("granular_scopes", []) or []
    asset_permissions: list[dict[str, Any]] = [
        {"scope": item.get("scope", ""), "target_ids": item.get("target_ids", [])}
        for item in granular
        if isinstance(item, dict)
    ]

    return {
        "is_valid": True,
        "app_id": token_app_id,
        "user_id": str(data.get("user_id", "")),
        "expires_at": expires_at,
        "scopes": list(data.get("scopes", []) or []),
        "asset_permissions": asset_permissions,
    }


def discover_meta_accounts(user_token: str) -> dict[str, Any]:
    """Discover Facebook Pages and linked Instagram Professional accounts from an authorized user token."""
    resp = requests.get(
        f"{_graph_base()}/me/accounts",
        params={
            "fields": "id,name,category,tasks,access_token,instagram_business_account{id,username,name}",
            "access_token": user_token,
        },
        timeout=REQUEST_TIMEOUT,
    )
    payload = resp.json() if resp.content else {}
    if resp.status_code != 200:
        err = payload.get("error", {}).get("message", f"HTTP {resp.status_code}")
        raise ValueError(sanitize_error_message(f"Unable to fetch Meta accounts: {err}"))

    pages: list[dict[str, Any]] = []
    ig_accounts: list[dict[str, Any]] = []
    for item in payload.get("data", []) or []:
        tasks = list(item.get("tasks", []) or [])
        required_tasks = getattr(settings, "FACEBOOK_PAGE_REQUIRED_TASKS", ("CREATE_CONTENT", "MANAGE"))
        can_publish_page = any(t in tasks for t in required_tasks)
        ig = item.get("instagram_business_account") or {}
        pages.append(
            {
                "id": str(item.get("id", "")),
                "name": item.get("name", ""),
                "category": item.get("category", ""),
                "tasks": tasks,
                "access_token": item.get("access_token", ""),
                "can_publish": can_publish_page,
                "linked_instagram_id": str(ig.get("id", "")) if ig else "",
                "linked_instagram_username": ig.get("username", "") if ig else "",
            }
        )
        if ig and ig.get("id"):
            ig_accounts.append(
                {
                    "id": str(ig.get("id", "")),
                    "username": ig.get("username", ""),
                    "name": ig.get("name", ""),
                    "linked_page_id": str(item.get("id", "")),
                    "linked_page_name": item.get("name", ""),
                    "page_access_token": item.get("access_token", ""),
                    "page_tasks": tasks,
                }
            )
    return {"pages": pages, "instagram_accounts": ig_accounts}


def evaluate_instagram_capabilities(
    granted_scopes: list[str],
    asset_permissions: list[dict[str, Any]],
    account_id: str,
) -> dict[str, Any]:
    """Check whether Instagram account has both OAuth scopes and asset-scoped publishing access."""
    scope_set = set(granted_scopes or [])
    missing = sorted(INSTAGRAM_PUBLISH_SCOPES - scope_set)
    # Verify granular target_ids if Meta returned asset-scoped restrictions
    for entry in asset_permissions or []:
        if entry.get("scope") == "instagram_content_publish":
            targets = entry.get("target_ids") or []
            if targets and account_id and account_id not in [str(t) for t in targets]:
                missing.append("instagram_content_publish (account not in target_ids)")
    return {"can_publish": len(missing) == 0, "missing_permissions": missing}


def evaluate_facebook_page_capabilities(
    granted_scopes: list[str],
    page_tasks: list[str],
    page_id: str,
    asset_permissions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Check both OAuth scopes and Page-level tasks (CREATE_CONTENT / MANAGE)."""
    scope_set = set(granted_scopes or [])
    missing = sorted(FACEBOOK_PUBLISH_SCOPES - scope_set)
    required_tasks = set(getattr(settings, "FACEBOOK_PAGE_REQUIRED_TASKS", ("CREATE_CONTENT", "MANAGE")))
    task_set = set(page_tasks or [])
    if not (task_set & required_tasks):
        missing.append("page_task:CREATE_CONTENT_or_MANAGE")
    for entry in asset_permissions or []:
        if entry.get("scope") == "pages_manage_posts":
            targets = entry.get("target_ids") or []
            if targets and page_id and page_id not in [str(t) for t in targets]:
                missing.append("pages_manage_posts (page not in target_ids)")
    return {"can_publish": len(missing) == 0, "missing_permissions": missing}
