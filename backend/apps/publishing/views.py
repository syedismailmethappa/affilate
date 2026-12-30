from html import escape
import logging
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpResponseRedirect
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import AuditLog, Workspace, WorkspaceMember
from apps.analytics.services import get_telegram_workspace_status, send_workspace_telegram_test
from apps.core.permissions import ROLE_RANK, IsWorkspaceMember, get_workspace_role
from apps.core.security import sanitize_error_message
from apps.media_pipeline.cloudinary_storage import (
    get_cloudinary_config_status,
    test_cloudinary_connection,
)
from .models import SocialAccountConnection
from .oauth import (
    STATE_TTL_SECONDS,
    build_instagram_auth_url,
    consume_oauth_state,
    create_oauth_state,
    discover_meta_accounts,
    evaluate_facebook_page_capabilities,
    evaluate_instagram_capabilities,
    exchange_long_lived_token,
    exchange_meta_code_for_token,
    get_meta_config_status,
    read_token_for_server_call,
    replace_token_safely,
    verify_meta_token_and_app,
)

logger = logging.getLogger("apps.publishing.views")


def _resolve_workspace_for_user(request, workspace_id: str | None, min_role: str = "viewer"):
    if not workspace_id:
        return None, Response({"detail": "workspace is required."}, status=status.HTTP_400_BAD_REQUEST)
    role = get_workspace_role(request.user, workspace_id)
    if not role:
        return None, Response({"detail": "Workspace not found or access denied."}, status=status.HTTP_403_FORBIDDEN)
    if ROLE_RANK.get(role, 0) < ROLE_RANK.get(min_role, 1):
        return None, Response({"detail": f"Requires {min_role} permission in this workspace."}, status=status.HTTP_403_FORBIDDEN)
    ws = Workspace.objects.filter(id=workspace_id).first()
    if not ws:
        return None, Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
    return ws, None


def _serialize_connection(conn: SocialAccountConnection | None) -> dict | None:
    """Serialize safe non-secret fields only. Never emits tokens."""
    if not conn:
        return None
    return {
        "id": str(conn.id),
        "provider": conn.provider,
        "external_account_id": conn.external_account_id,
        "account_name": conn.account_name,
        "username": conn.username,
        "linked_page_id": conn.linked_page_id,
        "category": conn.category,
        "status": SocialAccountConnection.Status.TOKEN_EXPIRED if conn.is_token_expired else conn.status,
        "can_publish": False if conn.is_token_expired else conn.can_publish,
        "is_selected": conn.is_selected,
        "has_token": bool(conn.encrypted_access_token),
        "token_expires_at": conn.token_expires_at.isoformat() if conn.token_expires_at else None,
        "granted_scopes": conn.granted_scopes,
        "missing_permissions": conn.missing_permissions,
        "asset_permissions": conn.asset_permissions,
        "last_verified_at": conn.last_verified_at.isoformat() if conn.last_verified_at else None,
        "last_error": conn.last_error,
    }


def _callback_redirect_or_json(request, payload: dict, http_status: int = 200):
    """Return JSON for API clients/tests, or redirect browser cleanly to frontend without tokens."""
    accept = request.headers.get("Accept", "")
    if "text/html" in accept and settings.FRONTEND_URL:
        frontend = settings.FRONTEND_URL.rstrip("/")
        qs = urlencode(
            {
                "oauth_provider": "instagram",
                "oauth_status": payload.get("status", "error"),
                "oauth_message": str(payload.get("detail") or payload.get("message") or "")[:180],
            }
        )
        return HttpResponseRedirect(f"{frontend}/?{qs}")
    return Response(payload, status=http_status)


class InstagramOAuthStartView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def post(self, request):
        workspace_id = request.data.get("workspace")
        ws, err = _resolve_workspace_for_user(request, workspace_id, min_role="admin")
        if err:
            return err
        mode = "reauthorize" if request.data.get("mode") == "reauthorize" else "connect"
        state = create_oauth_state(str(ws.id), str(request.user.id), provider="instagram", mode=mode)
        try:
            url = build_instagram_auth_url(state, force_reauth=(mode == "reauthorize"))
        except RuntimeError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(
            {
                "authorization_url": url,
                "state_expires_in": STATE_TTL_SECONDS,
                "mode": mode,
                "login_mode": get_meta_config_status()["login_mode"],
            }
        )


class InstagramOAuthCallbackView(APIView):
    """Meta browser redirect endpoint (no JWT required). Enforces single-use expiring state bound to user + workspace."""

    permission_classes = [permissions.AllowAny]

    def get(self, request):
        provider_error = request.query_params.get("error_description") or request.query_params.get("error")
        state = request.query_params.get("state", "")
        code = request.query_params.get("code", "")

        if provider_error:
            # Consume state if provided so cancelled attempts cannot be replayed.
            if state:
                try:
                    consume_oauth_state(state, expected_provider="instagram")
                except ValueError:
                    pass
            return _callback_redirect_or_json(
                request,
                {"status": "cancelled", "detail": sanitize_error_message(f"Meta authorization cancelled: {provider_error}")},
                http_status=status.HTTP_400_BAD_REQUEST,
            )

        if not code:
            return _callback_redirect_or_json(
                request,
                {"status": "error", "detail": "Authorization code missing."},
                http_status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            record = consume_oauth_state(state, expected_provider="instagram")
        except ValueError as exc:
            return _callback_redirect_or_json(
                request,
                {"status": "error", "detail": str(exc)},
                http_status=status.HTTP_400_BAD_REQUEST,
            )

        workspace = Workspace.objects.filter(id=record["workspace_id"]).first()
        if not workspace:
            return _callback_redirect_or_json(
                request,
                {"status": "error", "detail": "Workspace referenced by OAuth state no longer exists."},
                http_status=status.HTTP_404_NOT_FOUND,
            )

        # Ensure the initiating user account is still active and holds admin/owner authority.
        membership = (
            WorkspaceMember.objects.select_related("user")
            .filter(workspace=workspace, user_id=record["user_id"], is_active=True)
            .first()
        )
        if (
            not membership
            or not membership.user.is_active
            or ROLE_RANK.get(membership.role, 0) < ROLE_RANK["admin"]
        ):
            return _callback_redirect_or_json(
                request,
                {"status": "error", "detail": "Initiating user no longer has permission to connect this workspace."},
                http_status=status.HTTP_403_FORBIDDEN,
            )

        # Preserve any existing working encrypted connection if token exchange or verification fails.
        existing_ig = SocialAccountConnection.objects.filter(
            workspace=workspace, provider=SocialAccountConnection.Provider.INSTAGRAM
        ).first()

        if not (settings.INSTAGRAM_APP_ID and settings.INSTAGRAM_APP_SECRET):
            AuditLog.objects.create(
                workspace=workspace,
                actor_id=record["user_id"],
                action="oauth.instagram.callback_validated",
                resource_type="Workspace",
                resource_id=str(workspace.id),
                summary="Single-use OAuth state verified; Meta app secret not configured for token exchange.",
            )
            return _callback_redirect_or_json(
                request,
                {
                    "status": "state_verified",
                    "workspace_id": str(workspace.id),
                    "message": "OAuth callback verified. Configure INSTAGRAM_APP_ID and INSTAGRAM_APP_SECRET to complete token exchange.",
                },
                http_status=status.HTTP_200_OK,
            )

        try:
            short_data = exchange_meta_code_for_token(code)
            long_data = exchange_long_lived_token(short_data["access_token"])
            user_token = long_data["access_token"]
            debug = verify_meta_token_and_app(user_token)
            logger.info(
                "oauth.callback.token_inspected ws=%s token_type=%s non_expiring=%s scopes=%d granular=%d",
                workspace.id,
                debug.get("token_type", "UNKNOWN"),
                debug.get("is_non_expiring", False),
                len(debug.get("scopes", [])),
                len(debug.get("asset_permissions", [])),
            )
            discovered = discover_meta_accounts(user_token, debug_info=debug)
        except Exception as exc:
            sanitized = sanitize_error_message(str(exc))
            if existing_ig:
                existing_ig.last_error = sanitized
                existing_ig.save(update_fields=["last_error", "updated_at"])
            AuditLog.objects.create(
                workspace=workspace,
                actor_id=record["user_id"],
                action="oauth.instagram.reauth_failed_preserved",
                resource_type="SocialAccountConnection",
                resource_id=str(existing_ig.id) if existing_ig else "",
                summary=sanitized,
            )
            return _callback_redirect_or_json(
                request,
                {
                    "status": "error",
                    "detail": sanitized,
                    "existing_token_preserved": bool(existing_ig and existing_ig.encrypted_access_token),
                },
                http_status=status.HTTP_400_BAD_REQUEST,
            )

        now = timezone.now()
        # Persist discovered Facebook Pages safely (not auto-selected unless previously selected).
        for page in discovered["pages"]:
            existing_page = SocialAccountConnection.objects.filter(
                workspace=workspace,
                provider=SocialAccountConnection.Provider.FACEBOOK_PAGE,
                external_account_id=page["id"],
            ).first()
            page_caps = evaluate_facebook_page_capabilities(
                debug["scopes"], page["tasks"], page["id"], debug["asset_permissions"]
            )
            page_token = page.get("access_token") or user_token
            if existing_page:
                existing_page.encrypted_access_token = replace_token_safely(
                    existing_page.encrypted_access_token, page_token, True
                )
                existing_page.encrypted_user_token = replace_token_safely(
                    existing_page.encrypted_user_token, user_token, True
                )
                existing_page.account_name = page["name"]
                existing_page.category = page["category"]
                existing_page.granted_scopes = debug["scopes"]
                existing_page.missing_permissions = page_caps["missing_permissions"]
                existing_page.asset_permissions = page["tasks"]
                existing_page.can_publish = page_caps["can_publish"]
                existing_page.token_expires_at = debug["expires_at"]
                existing_page.token_app_id = debug["app_id"]
                existing_page.last_verified_at = now
                existing_page.last_error = ""
                existing_page.status = (
                    SocialAccountConnection.Status.CONNECTED
                    if (existing_page.is_selected and page_caps["can_publish"])
                    else SocialAccountConnection.Status.PERMISSION_MISSING
                    if existing_page.is_selected and not page_caps["can_publish"]
                    else SocialAccountConnection.Status.AUTHORIZATION_REQUIRED
                )
                existing_page.save()
            else:
                conn = SocialAccountConnection(
                    workspace=workspace,
                    provider=SocialAccountConnection.Provider.FACEBOOK_PAGE,
                    external_account_id=page["id"],
                    account_name=page["name"],
                    category=page["category"],
                    granted_scopes=debug["scopes"],
                    missing_permissions=page_caps["missing_permissions"],
                    asset_permissions=page["tasks"],
                    can_publish=page_caps["can_publish"],
                    is_selected=False,
                    token_expires_at=debug["expires_at"],
                    token_app_id=debug["app_id"],
                    last_verified_at=now,
                    status=SocialAccountConnection.Status.AUTHORIZATION_REQUIRED,
                    metadata={"linked_instagram_id": page.get("linked_instagram_id", "")},
                )
                conn.set_access_token(page_token)
                conn.set_user_token(user_token)
                conn.save()

        ig_list = discovered["instagram_accounts"]
        diagnostics = discovered.get("diagnostics", {})
        if not ig_list:
            classification = diagnostics.get("classification", "empty_account_list")
            detail_map = {
                "missing_permissions": (
                    "Meta token is missing required Instagram permissions (instagram_basic and/or instagram_content_publish)."
                ),
                "missing_asset_assignments": (
                    "Meta token was verified, but no Instagram asset is assigned to this user/system user. "
                    "Assign the Instagram Professional account in Meta Business Settings and reauthorize."
                ),
                "api_failure": (
                    "Meta Graph API failed while discovering Instagram accounts. Retry or inspect integration diagnostics."
                ),
                "empty_account_list": (
                    "No linked or assigned Instagram Professional account was returned by Meta for this token."
                ),
            }
            logger.warning(
                "oauth.callback.no_instagram_accounts ws=%s token_type=%s classification=%s pages=%d unauthorized=%d",
                workspace.id,
                diagnostics.get("token_type", "UNKNOWN"),
                classification,
                len(discovered["pages"]),
                diagnostics.get("unauthorized_assets", 0),
            )
            # Preserve prior IG connection if one existed.
            return _callback_redirect_or_json(
                request,
                {
                    "status": "error",
                    "classification": classification,
                    "detail": detail_map.get(classification, detail_map["empty_account_list"]),
                    "existing_token_preserved": bool(existing_ig and existing_ig.encrypted_access_token),
                    "pages_discovered": len(discovered["pages"]),
                    "diagnostics": diagnostics,
                },
                http_status=status.HTTP_400_BAD_REQUEST,
            )

        # Preserve previously selected account if it is still among the discovered authorized accounts.
        previously_selected_ig = (
            SocialAccountConnection.objects.filter(
                workspace=workspace,
                provider=SocialAccountConnection.Provider.INSTAGRAM,
                is_selected=True,
            )
            .exclude(status=SocialAccountConnection.Status.DISCONNECTED)
            .first()
        )
        previously_selected_id = previously_selected_ig.external_account_id if previously_selected_ig else ""
        discovered_ids = {item["id"] for item in ig_list}

        auto_select_id = ""
        if len(ig_list) == 1:
            if not previously_selected_id or previously_selected_id == ig_list[0]["id"]:
                auto_select_id = ig_list[0]["id"]
        elif previously_selected_id and previously_selected_id in discovered_ids:
            auto_select_id = previously_selected_id

        persisted_ig_conns: list[SocialAccountConnection] = []
        for item in ig_list:
            ig_caps = evaluate_instagram_capabilities(
                debug["scopes"], debug["asset_permissions"], item["id"]
            )
            is_selected = bool(auto_select_id and item["id"] == auto_select_id)
            if not is_selected:
                ig_status = SocialAccountConnection.Status.AUTHORIZATION_REQUIRED
            elif ig_caps["can_publish"]:
                ig_status = SocialAccountConnection.Status.CONNECTED
            else:
                ig_status = SocialAccountConnection.Status.PERMISSION_MISSING

            ig_token = item.get("page_access_token") or user_token
            ig_conn, _ = SocialAccountConnection.objects.get_or_create(
                workspace=workspace,
                provider=SocialAccountConnection.Provider.INSTAGRAM,
                external_account_id=item["id"],
                defaults={"account_name": item.get("name", ""), "username": item.get("username", "")},
            )
            ig_conn.encrypted_access_token = replace_token_safely(
                ig_conn.encrypted_access_token, ig_token, True
            )
            ig_conn.encrypted_user_token = replace_token_safely(
                ig_conn.encrypted_user_token, user_token, True
            )
            ig_conn.account_name = item.get("name", "")
            ig_conn.username = item.get("username", "")
            ig_conn.linked_page_id = item.get("linked_page_id", "")
            ig_conn.granted_scopes = debug["scopes"]
            ig_conn.missing_permissions = ig_caps["missing_permissions"]
            ig_conn.asset_permissions = debug["asset_permissions"]
            ig_conn.can_publish = ig_caps["can_publish"]
            ig_conn.is_selected = is_selected
            ig_conn.token_expires_at = debug["expires_at"]
            ig_conn.token_app_id = debug["app_id"]
            ig_conn.status = ig_status
            ig_conn.last_verified_at = now
            ig_conn.last_error = ""
            ig_conn.metadata = {
                **(ig_conn.metadata or {}),
                "token_type": debug.get("token_type", "UNKNOWN"),
                "is_non_expiring": debug.get("is_non_expiring", False),
                "discovery_sources": item.get("discovery_sources", []),
            }
            ig_conn.save()
            persisted_ig_conns.append(ig_conn)
            logger.info(
                "oauth.callback.instagram_persisted ws=%s account_id=%s selected=%s can_publish=%s missing=%d",
                workspace.id,
                ig_conn.external_account_id,
                is_selected,
                ig_conn.can_publish,
                len(ig_caps["missing_permissions"]),
            )

        selected_conn = next((c for c in persisted_ig_conns if c.is_selected), None)
        if not selected_conn:
            # Multiple authorized accounts discovered with no prior selection: require explicit user choice.
            AuditLog.objects.create(
                workspace=workspace,
                actor_id=record["user_id"],
                action="oauth.instagram.selection_required",
                resource_type="Workspace",
                resource_id=str(workspace.id),
                summary=f"Discovered {len(persisted_ig_conns)} Instagram accounts; awaiting explicit owner selection.",
            )
            return _callback_redirect_or_json(
                request,
                {
                    "status": "selection_required",
                    "workspace_id": str(workspace.id),
                    "accounts_count": len(persisted_ig_conns),
                    "accounts": [
                        {
                            "id": c.external_account_id,
                            "username": c.username,
                            "account_name": c.account_name,
                            "can_publish": c.can_publish,
                            "missing_permissions": c.missing_permissions,
                        }
                        for c in persisted_ig_conns
                    ],
                    "diagnostics": diagnostics,
                    "message": (
                        f"Discovered {len(persisted_ig_conns)} authorized Instagram accounts. "
                        "Select your intended account in Integrations to complete connection."
                    ),
                },
                http_status=status.HTTP_200_OK,
            )

        AuditLog.objects.create(
            workspace=workspace,
            actor_id=record["user_id"],
            action="oauth.instagram.connected",
            resource_type="SocialAccountConnection",
            resource_id=str(selected_conn.id),
            summary=f"Instagram account @{escape(selected_conn.username)} verified (can_publish={selected_conn.can_publish}).",
        )
        return _callback_redirect_or_json(
            request,
            {
                "status": "connected" if selected_conn.can_publish else "permission_missing",
                "workspace_id": str(workspace.id),
                "username": selected_conn.username,
                "account_id": selected_conn.external_account_id,
                "can_publish": selected_conn.can_publish,
                "accounts_count": len(persisted_ig_conns),
                "diagnostics": diagnostics,
                "message": "Instagram account verified. Live publishing remains gated by DRY_RUN safeguards.",
            },
            http_status=status.HTTP_200_OK,
        )


class IntegrationsStatusView(APIView):
    """Unified, live, workspace-scoped integration readiness status for Instagram, Facebook, Cloudinary, and Telegram."""

    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get(self, request):
        workspace_id = request.query_params.get("workspace")
        ws, err = _resolve_workspace_for_user(request, workspace_id, min_role="viewer")
        if err:
            return err

        meta_cfg = get_meta_config_status()
        ig_accounts = list(
            SocialAccountConnection.objects.filter(
                workspace=ws, provider=SocialAccountConnection.Provider.INSTAGRAM
            )
            .exclude(status=SocialAccountConnection.Status.DISCONNECTED)
            .order_by("-is_selected", "-last_verified_at")
        )
        selected_ig = next((c for c in ig_accounts if c.is_selected), None)
        ig_meta = (selected_ig or (ig_accounts[0] if ig_accounts else None))
        ig_metadata = (ig_meta.metadata or {}) if ig_meta else {}
        fb_pages = SocialAccountConnection.objects.filter(
            workspace=ws, provider=SocialAccountConnection.Provider.FACEBOOK_PAGE
        ).order_by("-is_selected", "account_name")
        selected_fb = next((p for p in fb_pages if p.is_selected and p.status != SocialAccountConnection.Status.DISCONNECTED), None)

        cloudinary_cfg = get_cloudinary_config_status()
        telegram_status = get_telegram_workspace_status(ws)

        return Response(
            {
                "workspace_id": str(ws.id),
                "workspace_name": ws.name,
                "checked_at": timezone.now().isoformat(),
                "safeguards": {
                    "dry_run": settings.DRY_RUN,
                    "allow_live_publishing": settings.ALLOW_LIVE_PUBLISHING,
                    "enable_scheduled_live_publishing": settings.ENABLE_SCHEDULED_LIVE_PUBLISHING,
                    "automation_enabled": settings.AUTOMATION_ENABLED,
                    "workspace_global_pause": ws.global_pause,
                },
                "instagram": {
                    "configured": meta_cfg["configured"],
                    "config_id_present": meta_cfg["config_id_present"],
                    "login_mode": meta_cfg["login_mode"],
                    "redirect_uri": meta_cfg["redirect_uri"],
                    "authorized": any(bool(c.encrypted_access_token) for c in ig_accounts),
                    "connected": bool(
                        selected_ig
                        and selected_ig.status == SocialAccountConnection.Status.CONNECTED
                        and not selected_ig.is_token_expired
                    ),
                    "can_publish": bool(selected_ig and selected_ig.can_publish and not selected_ig.is_token_expired),
                    "selection_required": bool(not selected_ig and len(ig_accounts) > 0),
                    "token_type": ig_metadata.get("token_type", ""),
                    "is_non_expiring": bool(ig_metadata.get("is_non_expiring", False)),
                    "account": _serialize_connection(selected_ig),
                    "accounts": [_serialize_connection(c) for c in ig_accounts],
                },
                "facebook": {
                    "configured": meta_cfg["configured"],
                    "authorized": any(bool(p.encrypted_access_token) for p in fb_pages),
                    "connected": bool(
                        selected_fb
                        and selected_fb.status == SocialAccountConnection.Status.CONNECTED
                        and not selected_fb.is_token_expired
                    ),
                    "can_publish": bool(selected_fb and selected_fb.can_publish and not selected_fb.is_token_expired),
                    "selected_page": _serialize_connection(selected_fb),
                    "pages": [_serialize_connection(p) for p in fb_pages],
                },
                "cloudinary": cloudinary_cfg,
                "telegram": telegram_status,
            }
        )


class InstagramAccountSelectView(APIView):
    """Explicitly select one authorized Instagram Professional account for this workspace."""

    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def post(self, request):
        ws, err = _resolve_workspace_for_user(request, request.data.get("workspace"), min_role="admin")
        if err:
            return err
        account_id = str(request.data.get("account_id", "")).strip()
        if not account_id:
            return Response({"detail": "account_id is required."}, status=status.HTTP_400_BAD_REQUEST)
        target = (
            SocialAccountConnection.objects.filter(
                workspace=ws,
                provider=SocialAccountConnection.Provider.INSTAGRAM,
                external_account_id=account_id,
            )
            .exclude(status=SocialAccountConnection.Status.DISCONNECTED)
            .first()
        )
        if not target or not target.encrypted_access_token:
            return Response(
                {"detail": "Authorized Instagram account not found in this workspace."},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Re-evaluate asset-level permissions before marking connected.
        caps = evaluate_instagram_capabilities(
            target.granted_scopes or [],
            target.asset_permissions if isinstance(target.asset_permissions, list) else [],
            target.external_account_id,
        )
        SocialAccountConnection.objects.filter(
            workspace=ws, provider=SocialAccountConnection.Provider.INSTAGRAM
        ).exclude(id=target.id).update(is_selected=False)

        target.is_selected = True
        target.missing_permissions = caps["missing_permissions"]
        target.can_publish = caps["can_publish"] and not target.is_token_expired
        target.status = (
            SocialAccountConnection.Status.TOKEN_EXPIRED
            if target.is_token_expired
            else SocialAccountConnection.Status.CONNECTED
            if caps["can_publish"]
            else SocialAccountConnection.Status.PERMISSION_MISSING
        )
        target.last_verified_at = timezone.now()
        target.save(
            update_fields=[
                "is_selected",
                "missing_permissions",
                "can_publish",
                "status",
                "last_verified_at",
                "updated_at",
            ]
        )
        AuditLog.objects.create(
            workspace=ws,
            actor=request.user,
            action="oauth.instagram.selected",
            resource_type="SocialAccountConnection",
            resource_id=str(target.id),
            summary=f"Selected Instagram account @{escape(target.username)} (can_publish={target.can_publish}).",
        )
        return Response({"selected_account": _serialize_connection(target)})


class InstagramRefreshView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def post(self, request):
        ws, err = _resolve_workspace_for_user(request, request.data.get("workspace"), min_role="admin")
        if err:
            return err
        conn = (
            SocialAccountConnection.objects.filter(
                workspace=ws, provider=SocialAccountConnection.Provider.INSTAGRAM
            )
            .exclude(status=SocialAccountConnection.Status.DISCONNECTED)
            .order_by("-is_selected", "-last_verified_at")
            .first()
        )
        if not conn or not conn.encrypted_access_token:
            return Response({"detail": "No connected Instagram account to refresh."}, status=status.HTTP_404_NOT_FOUND)
        try:
            token = read_token_for_server_call(conn.encrypted_user_token or conn.encrypted_access_token)
            debug = verify_meta_token_and_app(token)
            caps = evaluate_instagram_capabilities(
                debug["scopes"], debug["asset_permissions"], conn.external_account_id
            )
            conn.granted_scopes = debug["scopes"]
            conn.missing_permissions = caps["missing_permissions"]
            conn.asset_permissions = debug["asset_permissions"]
            conn.can_publish = caps["can_publish"]
            conn.token_expires_at = debug["expires_at"]
            conn.token_app_id = debug["app_id"]
            conn.status = (
                SocialAccountConnection.Status.CONNECTED
                if caps["can_publish"]
                else SocialAccountConnection.Status.PERMISSION_MISSING
            )
            conn.metadata = {
                **(conn.metadata or {}),
                "token_type": debug.get("token_type", "UNKNOWN"),
                "is_non_expiring": debug.get("is_non_expiring", False),
            }
            conn.last_verified_at = timezone.now()
            conn.last_error = ""
            conn.save()
        except Exception as exc:
            conn.last_error = sanitize_error_message(str(exc))
            conn.save(update_fields=["last_error", "updated_at"])
            return Response(
                {"detail": conn.last_error, "existing_token_preserved": True},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({"account": _serialize_connection(conn)})


class InstagramDisconnectView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def post(self, request):
        ws, err = _resolve_workspace_for_user(request, request.data.get("workspace"), min_role="admin")
        if err:
            return err
        updated = SocialAccountConnection.objects.filter(
            workspace=ws, provider=SocialAccountConnection.Provider.INSTAGRAM
        ).update(
            encrypted_access_token="",
            encrypted_user_token="",
            can_publish=False,
            is_selected=False,
            status=SocialAccountConnection.Status.DISCONNECTED,
            last_error="",
        )
        if not updated:
            return Response({"detail": "No Instagram connection found."}, status=status.HTTP_404_NOT_FOUND)
        AuditLog.objects.create(
            workspace=ws,
            actor=request.user,
            action="oauth.instagram.disconnected",
            resource_type="Workspace",
            resource_id=str(ws.id),
            summary="Disconnected Instagram account and cleared encrypted tokens.",
        )
        return Response({"disconnected": True})


class FacebookPagesDiscoverView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def post(self, request):
        ws, err = _resolve_workspace_for_user(request, request.data.get("workspace"), min_role="admin")
        if err:
            return err
        source_conn = SocialAccountConnection.objects.filter(
            workspace=ws,
            encrypted_user_token__gt="",
        ).first()
        if not source_conn:
            return Response(
                {"detail": "Authorize with Meta Unified Login first to discover Facebook Pages."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            user_token = read_token_for_server_call(source_conn.encrypted_user_token)
            debug = verify_meta_token_and_app(user_token)
            discovered = discover_meta_accounts(user_token, debug_info=debug)
        except Exception as exc:
            return Response(
                {"detail": sanitize_error_message(str(exc))},
                status=status.HTTP_400_BAD_REQUEST,
            )

        now = timezone.now()
        results = []
        for page in discovered["pages"]:
            caps = evaluate_facebook_page_capabilities(
                debug["scopes"], page["tasks"], page["id"], debug["asset_permissions"]
            )
            conn, _ = SocialAccountConnection.objects.get_or_create(
                workspace=ws,
                provider=SocialAccountConnection.Provider.FACEBOOK_PAGE,
                external_account_id=page["id"],
            )
            conn.encrypted_access_token = replace_token_safely(
                conn.encrypted_access_token, page.get("access_token") or user_token, True
            )
            conn.encrypted_user_token = replace_token_safely(
                conn.encrypted_user_token, user_token, True
            )
            conn.account_name = page["name"]
            conn.category = page["category"]
            conn.granted_scopes = debug["scopes"]
            conn.missing_permissions = caps["missing_permissions"]
            conn.asset_permissions = page["tasks"]
            conn.can_publish = caps["can_publish"]
            conn.token_expires_at = debug["expires_at"]
            conn.token_app_id = debug["app_id"]
            conn.last_verified_at = now
            conn.last_error = ""
            if not conn.is_selected:
                conn.status = SocialAccountConnection.Status.AUTHORIZATION_REQUIRED
            else:
                conn.status = (
                    SocialAccountConnection.Status.CONNECTED
                    if caps["can_publish"]
                    else SocialAccountConnection.Status.PERMISSION_MISSING
                )
            conn.save()
            results.append(_serialize_connection(conn))
        return Response({"pages": results, "count": len(results)})


class FacebookPageSelectView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def post(self, request):
        ws, err = _resolve_workspace_for_user(request, request.data.get("workspace"), min_role="admin")
        if err:
            return err
        page_id = str(request.data.get("page_id", "")).strip()
        if not page_id:
            return Response({"detail": "page_id is required."}, status=status.HTTP_400_BAD_REQUEST)
        target = SocialAccountConnection.objects.filter(
            workspace=ws,
            provider=SocialAccountConnection.Provider.FACEBOOK_PAGE,
            external_account_id=page_id,
        ).first()
        if not target or not target.encrypted_access_token:
            return Response(
                {"detail": "Facebook Page not found in this workspace. Run Discover Pages first."},
                status=status.HTTP_404_NOT_FOUND,
            )
        SocialAccountConnection.objects.filter(
            workspace=ws, provider=SocialAccountConnection.Provider.FACEBOOK_PAGE
        ).exclude(id=target.id).update(is_selected=False)
        target.is_selected = True
        target.status = (
            SocialAccountConnection.Status.CONNECTED
            if (target.can_publish and not target.is_token_expired)
            else SocialAccountConnection.Status.TOKEN_EXPIRED
            if target.is_token_expired
            else SocialAccountConnection.Status.PERMISSION_MISSING
        )
        target.last_verified_at = timezone.now()
        target.save(update_fields=["is_selected", "status", "last_verified_at", "updated_at"])
        return Response({"selected_page": _serialize_connection(target)})


class FacebookPageDisconnectView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def post(self, request):
        ws, err = _resolve_workspace_for_user(request, request.data.get("workspace"), min_role="admin")
        if err:
            return err
        SocialAccountConnection.objects.filter(
            workspace=ws, provider=SocialAccountConnection.Provider.FACEBOOK_PAGE
        ).update(
            encrypted_access_token="",
            can_publish=False,
            is_selected=False,
            status=SocialAccountConnection.Status.DISCONNECTED,
        )
        return Response({"disconnected": True})


class CloudinaryTestView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def post(self, request):
        _, err = _resolve_workspace_for_user(request, request.data.get("workspace"), min_role="admin")
        if err:
            return err
        result = test_cloudinary_connection()
        code = status.HTTP_200_OK if result["ok"] else status.HTTP_400_BAD_REQUEST
        return Response(result, status=code)


class TelegramTestMessageView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def post(self, request):
        ws, err = _resolve_workspace_for_user(request, request.data.get("workspace"), min_role="admin")
        if err:
            return err
        if request.data.get("confirm") is not True:
            return Response(
                {"detail": "Explicit confirmation (confirm: true) is required before sending a Telegram test message."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        result = send_workspace_telegram_test(ws)
        code = status.HTTP_200_OK if result["ok"] else status.HTTP_400_BAD_REQUEST
        return Response(result, status=code)


class PublishingSafeguardsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        cloudinary_cfg = get_cloudinary_config_status()
        meta_cfg = get_meta_config_status()
        return Response(
            {
                "dry_run": settings.DRY_RUN,
                "allow_live_publishing": settings.ALLOW_LIVE_PUBLISHING,
                "enable_scheduled_live_publishing": settings.ENABLE_SCHEDULED_LIVE_PUBLISHING,
                "automation_enabled": settings.AUTOMATION_ENABLED,
                "instagram_configured": meta_cfg["configured"],
                "instagram_config_id_present": meta_cfg["config_id_present"],
                "cloudinary_configured": cloudinary_cfg["configured"],
                "telegram_configured": bool((settings.TELEGRAM_BOT_TOKEN or "").strip()),
            }
        )
