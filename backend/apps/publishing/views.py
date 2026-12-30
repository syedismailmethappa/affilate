from django.conf import settings
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import AuditLog, Workspace
from apps.core.permissions import IsWorkspaceMember
from .oauth import build_instagram_auth_url, consume_oauth_state, create_oauth_state


class InstagramOAuthStartView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def post(self, request):
        workspace_id = request.data.get("workspace")
        if not workspace_id:
            return Response({"detail": "workspace is required."}, status=status.HTTP_400_BAD_REQUEST)
        state = create_oauth_state(workspace_id, str(request.user.id), provider="instagram")
        try:
            url = build_instagram_auth_url(state)
        except RuntimeError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({"authorization_url": url, "state_expires_in": 600})


class InstagramOAuthCallbackView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        state = request.query_params.get("state", "")
        code = request.query_params.get("code", "")
        if not code:
            return Response({"detail": "Authorization code missing."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            record = consume_oauth_state(state, expected_provider="instagram")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        workspace = Workspace.objects.filter(id=record["workspace_id"]).first()
        if workspace:
            AuditLog.objects.create(
                workspace=workspace,
                action="oauth.instagram.callback_validated",
                resource_type="Workspace",
                resource_id=str(workspace.id),
                summary="Single-use OAuth state verified; ready for server-side token exchange.",
            )
        return Response(
            {
                "status": "state_verified",
                "workspace_id": record["workspace_id"],
                "message": "OAuth callback verified. Exchange code server-side using INSTAGRAM_APP_SECRET.",
            }
        )


class PublishingSafeguardsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response(
            {
                "dry_run": settings.DRY_RUN,
                "allow_live_publishing": settings.ALLOW_LIVE_PUBLISHING,
                "enable_scheduled_live_publishing": settings.ENABLE_SCHEDULED_LIVE_PUBLISHING,
                "automation_enabled": settings.AUTOMATION_ENABLED,
                "instagram_configured": bool(settings.INSTAGRAM_APP_ID and settings.INSTAGRAM_APP_SECRET),
                "instagram_config_id_present": bool(settings.INSTAGRAM_CONFIG_ID),
                "cloudinary_configured": bool(settings.CLOUDINARY_CLOUD_NAME and settings.CLOUDINARY_API_KEY),
                "telegram_configured": bool(settings.TELEGRAM_BOT_TOKEN),
            }
        )
