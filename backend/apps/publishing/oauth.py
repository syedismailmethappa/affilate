"""Secure Meta Unified Login / Facebook Login OAuth helpers and permission verification.

Reuses existing contract functions while adding real code exchange, /debug_token app ownership
verification, linked Instagram Professional account lookup, Facebook Page discovery, and
asset-scoped permission evaluation. Never exposes raw access tokens or mixes incompatible scopes.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any
from urllib.parse import urlencode, urlparse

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


logger = logging.getLogger("apps.publishing.oauth")

MAX_PAGINATION_PAGES = 10
INSTAGRAM_DISCOVERY_SCOPES = {
    "instagram_basic",
    "instagram_content_publish",
    "instagram_manage_insights",
    "instagram_manage_comments",
}
PAGE_DISCOVERY_SCOPES = {
    "pages_show_list",
    "pages_read_engagement",
    "pages_manage_posts",
}


def _is_safe_graph_next_url(raw_url: str) -> bool:
    """Allow pagination only against official Meta Graph API HTTPS endpoints."""
    try:
        parsed = urlparse(raw_url)
        return (
            parsed.scheme == "https"
            and (parsed.hostname or "").lower() == "graph.facebook.com"
        )
    except Exception:
        return False


def _extract_graph_error(resp, payload: dict[str, Any]) -> tuple[int | None, str]:
    err_obj = payload.get("error", {}) if isinstance(payload, dict) else {}
    err_code = err_obj.get("code")
    err_msg = err_obj.get("message") or f"HTTP {resp.status_code}"
    return err_code, sanitize_error_message(str(err_msg))


def _fetch_graph_paginated(
    endpoint_url: str,
    params: dict[str, Any],
    max_pages: int = MAX_PAGINATION_PAGES,
) -> dict[str, Any]:
    """Fetch a Meta Graph edge with safe bounded pagination and recoverable error reporting."""
    items: list[dict[str, Any]] = []
    next_url: str | None = endpoint_url
    next_params: dict[str, Any] | None = params
    pages_fetched = 0

    while next_url and pages_fetched < max_pages:
        try:
            resp = requests.get(next_url, params=next_params, timeout=REQUEST_TIMEOUT)
            payload = resp.json() if resp.content else {}
        except Exception as exc:
            return {
                "ok": False,
                "items": items,
                "status": "error",
                "error_code": None,
                "detail": sanitize_error_message(f"Graph request failed: {exc}"),
            }

        if resp.status_code != 200 or (isinstance(payload, dict) and payload.get("error")):
            err_code, err_msg = _extract_graph_error(resp, payload)
            # Codes 10 / 200-299 represent permission/OAuth denials on Meta Graph API.
            err_status = (
                "permission_missing"
                if err_code in (10, 200, 294) or resp.status_code == 403
                else "error"
            )
            return {
                "ok": False,
                "items": items,
                "status": err_status,
                "error_code": err_code,
                "detail": err_msg,
            }

        page_data = payload.get("data", []) if isinstance(payload, dict) else []
        if isinstance(page_data, list):
            items.extend(entry for entry in page_data if isinstance(entry, dict))

        pages_fetched += 1
        paging = payload.get("paging", {}) if isinstance(payload, dict) else {}
        candidate_next = paging.get("next") if isinstance(paging, dict) else None
        if candidate_next and _is_safe_graph_next_url(candidate_next):
            next_url = candidate_next
            next_params = None  # Meta's paging.next URL already includes query params.
        else:
            next_url = None

    return {
        "ok": True,
        "items": items,
        "status": "ok" if items else "empty",
        "error_code": None,
        "detail": "",
    }


def _fetch_graph_node(node_id: str, fields: str, access_token: str) -> dict[str, Any]:
    """Fetch a single Meta Graph node by authorized target_id without exposing tokens."""
    clean_id = str(node_id).strip()
    if not clean_id or not clean_id.replace("_", "").isalnum():
        return {"ok": False, "data": None, "status": "error", "error_code": None, "detail": "Invalid asset ID."}
    try:
        resp = requests.get(
            f"{_graph_base()}/{clean_id}",
            params={"fields": fields, "access_token": access_token},
            timeout=REQUEST_TIMEOUT,
        )
        payload = resp.json() if resp.content else {}
    except Exception as exc:
        return {
            "ok": False,
            "data": None,
            "status": "error",
            "error_code": None,
            "detail": sanitize_error_message(str(exc)),
        }
    if resp.status_code != 200 or (isinstance(payload, dict) and payload.get("error")):
        err_code, err_msg = _extract_graph_error(resp, payload)
        err_status = "unauthorized" if err_code in (10, 100, 200) or resp.status_code in (400, 403) else "error"
        return {"ok": False, "data": None, "status": err_status, "error_code": err_code, "detail": err_msg}
    return {"ok": True, "data": payload, "status": "ok", "error_code": None, "detail": ""}


def _extract_granular_target_ids(
    asset_permissions: list[dict[str, Any]] | None,
    scope_names: set[str],
) -> list[str]:
    seen: list[str] = []
    for entry in asset_permissions or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("scope") in scope_names:
            for tid in entry.get("target_ids") or []:
                s = str(tid).strip()
                if s and s not in seen:
                    seen.append(s)
    return seen


def verify_meta_token_and_app(access_token: str) -> dict[str, Any]:
    """Verify Meta USER or SYSTEM_USER token validity, app ownership, expiry, scopes, and granular assets."""
    if not settings.INSTAGRAM_APP_ID or not settings.INSTAGRAM_APP_SECRET:
        raise RuntimeError("Meta app credentials are not configured.")
    app_access_token = f"{settings.INSTAGRAM_APP_ID}|{settings.INSTAGRAM_APP_SECRET}"
    resp = requests.get(
        f"{_graph_base()}/debug_token",
        params={"input_token": access_token, "access_token": app_access_token},
        timeout=REQUEST_TIMEOUT,
    )
    payload = resp.json() if resp.content else {}
    data = payload.get("data", {}) if isinstance(payload, dict) else {}
    if resp.status_code != 200 or not data.get("is_valid"):
        err = data.get("error", {}).get("message") or payload.get("error", {}).get("message") or "Invalid token"
        logger.warning(
            "oauth.debug_token.invalid status=%s detail=%s",
            resp.status_code,
            sanitize_error_message(str(err)),
        )
        raise ValueError(sanitize_error_message(f"Meta token verification failed: {err}"))

    token_app_id = str(data.get("app_id", ""))
    if not hmac.compare_digest(token_app_id, str(settings.INSTAGRAM_APP_ID)):
        logger.warning("oauth.debug_token.app_mismatch expected_matches=false")
        raise ValueError("Token app_id does not match INSTAGRAM_APP_ID (app ownership verification failed).")

    raw_type = str(data.get("type") or "").strip().upper()
    token_type = raw_type if raw_type in ("USER", "SYSTEM_USER", "PAGE", "APP") else (raw_type or "UNKNOWN")

    expires_ts = data.get("expires_at")
    expires_at = None
    is_non_expiring = False
    if expires_ts is None or int(expires_ts) == 0:
        # System User tokens legitimately carry expires_at=0 (non-expiring).
        is_non_expiring = True
    else:
        expires_at = datetime.fromtimestamp(int(expires_ts), tz=dt_timezone.utc)
        if expires_at <= timezone.now():
            logger.warning("oauth.debug_token.expired token_type=%s", token_type)
            raise ValueError("Meta access token has expired. Please reauthorize.")

    scopes = [str(s) for s in (data.get("scopes", []) or []) if s]
    granular = data.get("granular_scopes", []) or []
    asset_permissions: list[dict[str, Any]] = [
        {
            "scope": str(item.get("scope", "")),
            "target_ids": [str(t) for t in (item.get("target_ids", []) or []) if t],
        }
        for item in granular
        if isinstance(item, dict)
    ]

    logger.info(
        "oauth.debug_token.verified token_type=%s app_match=true non_expiring=%s scope_count=%d granular_scope_count=%d",
        token_type,
        is_non_expiring,
        len(scopes),
        len(asset_permissions),
    )

    return {
        "is_valid": True,
        "token_type": token_type,
        "app_id": token_app_id,
        "user_id": str(data.get("user_id", "")),
        "expires_at": expires_at,
        "is_non_expiring": is_non_expiring,
        "scopes": scopes,
        "asset_permissions": asset_permissions,
    }


def _merge_page(
    pages_by_id: dict[str, dict[str, Any]],
    item: dict[str, Any],
    source: str,
) -> dict[str, Any] | None:
    page_id = str(item.get("id", "")).strip()
    if not page_id:
        return None
    tasks = [str(t) for t in (item.get("tasks", []) or []) if t]
    required_tasks = getattr(settings, "FACEBOOK_PAGE_REQUIRED_TASKS", ("CREATE_CONTENT", "MANAGE"))
    ig = item.get("instagram_business_account") or {}
    ig_id = str(ig.get("id", "")).strip() if isinstance(ig, dict) else ""

    existing = pages_by_id.get(page_id)
    if existing:
        if source not in existing["discovery_sources"]:
            existing["discovery_sources"].append(source)
        existing["name"] = existing["name"] or item.get("name", "")
        existing["category"] = existing["category"] or item.get("category", "")
        if tasks:
            existing["tasks"] = sorted(set(existing["tasks"]) | set(tasks))
            existing["can_publish"] = any(t in existing["tasks"] for t in required_tasks)
        if item.get("access_token") and not existing["access_token"]:
            existing["access_token"] = item.get("access_token", "")
        if ig_id and not existing["linked_instagram_id"]:
            existing["linked_instagram_id"] = ig_id
            existing["linked_instagram_username"] = ig.get("username", "") if isinstance(ig, dict) else ""
        return existing

    entry = {
        "id": page_id,
        "name": item.get("name", ""),
        "category": item.get("category", ""),
        "tasks": tasks,
        "access_token": item.get("access_token", ""),
        "can_publish": any(t in tasks for t in required_tasks),
        "linked_instagram_id": ig_id,
        "linked_instagram_username": ig.get("username", "") if isinstance(ig, dict) else "",
        "discovery_sources": [source],
    }
    pages_by_id[page_id] = entry
    return entry


def _merge_ig_account(
    ig_by_id: dict[str, dict[str, Any]],
    item: dict[str, Any],
    source: str,
    *,
    linked_page_id: str = "",
    linked_page_name: str = "",
    page_access_token: str = "",
    page_tasks: list[str] | None = None,
) -> dict[str, Any] | None:
    ig_id = str(item.get("id", "")).strip()
    if not ig_id:
        return None
    existing = ig_by_id.get(ig_id)
    if existing:
        if source not in existing["discovery_sources"]:
            existing["discovery_sources"].append(source)
        existing["username"] = existing["username"] or item.get("username", "")
        existing["name"] = existing["name"] or item.get("name", "")
        existing["linked_page_id"] = existing["linked_page_id"] or linked_page_id
        existing["linked_page_name"] = existing["linked_page_name"] or linked_page_name
        if page_access_token and not existing["page_access_token"]:
            existing["page_access_token"] = page_access_token
        if page_tasks and not existing["page_tasks"]:
            existing["page_tasks"] = list(page_tasks)
        return existing

    entry = {
        "id": ig_id,
        "username": item.get("username", ""),
        "name": item.get("name", ""),
        "linked_page_id": linked_page_id,
        "linked_page_name": linked_page_name,
        "page_access_token": page_access_token,
        "page_tasks": list(page_tasks or []),
        "discovery_sources": [source],
    }
    ig_by_id[ig_id] = entry
    return entry


def discover_meta_accounts(
    user_token: str,
    debug_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Discover authorized Facebook Pages and Instagram Professional accounts across USER and SYSTEM_USER tokens.

    Uses official Meta edges in order:
    - /me/assigned_instagram_accounts (System User / Unified Login assigned assets)
    - /me/assigned_pages (System User / Unified Login assigned Pages)
    - /me/accounts (classic Facebook Login / User tokens)
    - granular_scopes target_ids node lookups for remaining authorized IDs
    - linked instagram_business_account from all authorized Facebook Pages
    Deduplicates results, handles pagination safely, and collects sanitized diagnostics.
    """
    token_type = (debug_info or {}).get("token_type", "UNKNOWN")
    scopes = list((debug_info or {}).get("scopes", []) or [])
    asset_permissions = list((debug_info or {}).get("asset_permissions", []) or [])
    page_fields = "id,name,category,tasks,access_token,instagram_business_account{id,username,name}"
    ig_fields = "id,username,name"

    pages_by_id: dict[str, dict[str, Any]] = {}
    ig_by_id: dict[str, dict[str, Any]] = {}
    sources_diag: dict[str, dict[str, Any]] = {}
    unauthorized_assets = 0

    def _ingest_pages_result(source_key: str, res: dict[str, Any]) -> None:
        sources_diag[source_key] = {
            "status": res["status"],
            "count": len(res["items"]),
            "error_code": res["error_code"],
            "detail": res["detail"],
        }
        for item in res["items"]:
            page = _merge_page(pages_by_id, item, source_key)
            ig = item.get("instagram_business_account")
            if page and isinstance(ig, dict) and ig.get("id"):
                _merge_ig_account(
                    ig_by_id,
                    ig,
                    f"{source_key}:linked_ig",
                    linked_page_id=page["id"],
                    linked_page_name=page["name"],
                    page_access_token=page["access_token"],
                    page_tasks=page["tasks"],
                )

    # 1. /me/assigned_instagram_accounts (preferred for SYSTEM_USER / Unified Login)
    assigned_ig_res = _fetch_graph_paginated(
        f"{_graph_base()}/me/assigned_instagram_accounts",
        {"fields": ig_fields, "access_token": user_token},
    )
    sources_diag["assigned_instagram_accounts"] = {
        "status": assigned_ig_res["status"],
        "count": len(assigned_ig_res["items"]),
        "error_code": assigned_ig_res["error_code"],
        "detail": assigned_ig_res["detail"],
    }
    for item in assigned_ig_res["items"]:
        _merge_ig_account(ig_by_id, item, "assigned_instagram_accounts")

    # 2. /me/assigned_pages (SYSTEM_USER assigned Pages + linked IG accounts)
    assigned_pages_res = _fetch_graph_paginated(
        f"{_graph_base()}/me/assigned_pages",
        {"fields": page_fields, "access_token": user_token},
    )
    _ingest_pages_result("assigned_pages", assigned_pages_res)

    # 3. /me/accounts (classic Facebook Login / USER tokens)
    accounts_res = _fetch_graph_paginated(
        f"{_graph_base()}/me/accounts",
        {"fields": page_fields, "access_token": user_token},
    )
    _ingest_pages_result("me_accounts", accounts_res)

    # 4. Authorized target_ids returned in granular_scopes
    granular_page_ids = _extract_granular_target_ids(asset_permissions, PAGE_DISCOVERY_SCOPES)
    granular_page_fetched = 0
    for pid in granular_page_ids:
        if pid in pages_by_id:
            continue
        node_res = _fetch_graph_node(pid, page_fields, user_token)
        if node_res["ok"] and isinstance(node_res["data"], dict):
            granular_page_fetched += 1
            page = _merge_page(pages_by_id, node_res["data"], "granular_scopes:page")
            ig = node_res["data"].get("instagram_business_account")
            if page and isinstance(ig, dict) and ig.get("id"):
                _merge_ig_account(
                    ig_by_id,
                    ig,
                    "granular_scopes:page_linked_ig",
                    linked_page_id=page["id"],
                    linked_page_name=page["name"],
                    page_access_token=page["access_token"],
                    page_tasks=page["tasks"],
                )
        else:
            unauthorized_assets += 1
    sources_diag["granular_page_targets"] = {
        "status": "ok" if granular_page_fetched > 0 else ("empty" if not granular_page_ids else "error"),
        "count": granular_page_fetched,
        "targets_listed": len(granular_page_ids),
    }

    granular_ig_ids = _extract_granular_target_ids(asset_permissions, INSTAGRAM_DISCOVERY_SCOPES)
    granular_ig_fetched = 0
    for ig_id in granular_ig_ids:
        if ig_id in ig_by_id and ig_by_id[ig_id].get("username"):
            continue
        node_res = _fetch_graph_node(ig_id, ig_fields, user_token)
        if node_res["ok"] and isinstance(node_res["data"], dict):
            granular_ig_fetched += 1
            _merge_ig_account(ig_by_id, node_res["data"], "granular_scopes:instagram")
        else:
            unauthorized_assets += 1
    sources_diag["granular_ig_targets"] = {
        "status": "ok" if granular_ig_fetched > 0 else ("empty" if not granular_ig_ids else "error"),
        "count": granular_ig_fetched,
        "targets_listed": len(granular_ig_ids),
    }

    pages = list(pages_by_id.values())
    ig_accounts = list(ig_by_id.values())

    # Determine accurate failure classification when zero Instagram accounts are returned.
    if ig_accounts:
        classification = "ok"
    elif debug_info is not None and not INSTAGRAM_PUBLISH_SCOPES.issubset(set(scopes)):
        classification = "missing_permissions"
    elif (
        not granular_ig_ids
        and not granular_page_ids
        and assigned_ig_res["status"] in ("empty", "permission_missing", "error")
        and assigned_pages_res["status"] in ("empty", "permission_missing", "error")
        and accounts_res["status"] in ("empty", "permission_missing", "error")
    ):
        any_error = any(
            r["status"] == "error"
            for r in (assigned_ig_res, assigned_pages_res, accounts_res)
        )
        all_empty = all(
            r["status"] == "empty"
            for r in (assigned_ig_res, assigned_pages_res, accounts_res)
        )
        if all_empty:
            classification = "empty_account_list"
        elif any_error and not pages:
            classification = "api_failure"
        else:
            classification = "missing_asset_assignments"
    elif unauthorized_assets > 0:
        classification = "missing_asset_assignments"
    else:
        classification = "empty_account_list"

    diagnostics = {
        "token_type": token_type,
        "classification": classification,
        "pages_discovered": len(pages),
        "instagram_discovered": len(ig_accounts),
        "granular_ig_targets": len(granular_ig_ids),
        "granular_page_targets": len(granular_page_ids),
        "unauthorized_assets": unauthorized_assets,
        "sources": sources_diag,
    }
    logger.info(
        "oauth.discovery.complete token_type=%s classification=%s pages=%d instagram=%d granular_ig=%d granular_pages=%d unauthorized=%d",
        token_type,
        classification,
        len(pages),
        len(ig_accounts),
        len(granular_ig_ids),
        len(granular_page_ids),
        unauthorized_assets,
    )

    return {
        "pages": pages,
        "instagram_accounts": ig_accounts,
        "diagnostics": diagnostics,
    }


def evaluate_instagram_capabilities(
    granted_scopes: list[str],
    asset_permissions: list[dict[str, Any]],
    account_id: str,
) -> dict[str, Any]:
    """Check whether Instagram account has both OAuth scopes and asset-scoped publishing access."""
    scope_set = set(granted_scopes or [])
    missing = sorted(INSTAGRAM_PUBLISH_SCOPES - scope_set)
    # Verify granular target_ids for both instagram_basic and instagram_content_publish
    for req_scope in ("instagram_basic", "instagram_content_publish"):
        for entry in asset_permissions or []:
            if not isinstance(entry, dict):
                continue
            if entry.get("scope") == req_scope:
                targets = [str(t) for t in (entry.get("target_ids") or []) if t]
                if targets and account_id and str(account_id) not in targets:
                    msg = f"{req_scope} (account not in target_ids)"
                    if msg not in missing:
                        missing.append(msg)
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
        if not isinstance(entry, dict):
            continue
        if entry.get("scope") == "pages_manage_posts":
            targets = [str(t) for t in (entry.get("target_ids") or []) if t]
            if targets and page_id and str(page_id) not in targets:
                missing.append("pages_manage_posts (page not in target_ids)")
    return {"can_publish": len(missing) == 0, "missing_permissions": missing}
