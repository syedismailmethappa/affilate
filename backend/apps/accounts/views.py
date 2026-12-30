from django.conf import settings
from rest_framework import generics, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.automation.queue import get_workspace_publishing_safeguards
from apps.core.permissions import ROLE_RANK, IsWorkspaceMember, get_workspace_role
from .models import AuditLog, BrandKit, Workspace, WorkspaceMember
from .serializers import (
    BrandKitSerializer,
    PublishingControlsSerializer,
    RegisterSerializer,
    UserSerializer,
    WorkspaceMemberSerializer,
    WorkspaceSerializer,
)

PROTECTED_CONTROL_FIELDS = ("preview_mode", "automation_enabled", "global_pause")
PROTECTED_ADMIN_FIELDS = PROTECTED_CONTROL_FIELDS + (
    "max_images_per_day",
    "max_reels_per_day",
    "prep_lead_minutes",
    "block_render_without_media_rights",
)


def _server_live_blockers() -> list[str]:
    blockers: list[str] = []
    if bool(getattr(settings, "DRY_RUN", True)):
        blockers.append("Server DRY_RUN is enabled.")
    if not bool(getattr(settings, "ALLOW_LIVE_PUBLISHING", False)):
        blockers.append("Server ALLOW_LIVE_PUBLISHING is disabled.")
    if not bool(getattr(settings, "ENABLE_SCHEDULED_LIVE_PUBLISHING", False)):
        blockers.append("Server ENABLE_SCHEDULED_LIVE_PUBLISHING is disabled.")
    if not bool(getattr(settings, "AUTOMATION_ENABLED", False)):
        blockers.append("Server AUTOMATION_ENABLED is disabled.")
    return blockers


def _apply_publishing_controls(
    workspace: Workspace,
    actor,
    *,
    next_preview_mode: bool,
    next_automation_enabled: bool,
    next_global_pause: bool,
    confirm_live_controls: bool,
) -> tuple[bool, dict | None]:
    """Validate and apply workspace publishing control changes safely.

    Always allows moving to a safer state (enabling preview_mode, disabling automation,
    or enabling global_pause). Opening live publishing requires explicit confirmation
    and all server environment gates enabled. Never modifies existing scheduled jobs.
    """
    prev = {
        "preview_mode": bool(workspace.preview_mode),
        "automation_enabled": bool(workspace.automation_enabled),
        "global_pause": bool(workspace.global_pause),
    }
    nxt = {
        "preview_mode": bool(next_preview_mode),
        "automation_enabled": bool(next_automation_enabled),
        "global_pause": bool(next_global_pause),
    }
    if prev == nxt:
        return True, None

    would_enable_live = (not nxt["preview_mode"]) and nxt["automation_enabled"] and (not nxt["global_pause"])
    was_live_ready = (not prev["preview_mode"]) and prev["automation_enabled"] and (not prev["global_pause"])
    opening_live = would_enable_live and not was_live_ready

    if opening_live:
        server_blockers = _server_live_blockers()
        if server_blockers:
            return False, {
                "detail": "Cannot enable live workspace publishing while server safeguards block it.",
                "blockers": server_blockers,
            }
        if not confirm_live_controls:
            return False, {
                "detail": (
                    "Explicit confirmation is required before disabling preview mode, enabling automation, "
                    "and resuming live publishing controls."
                ),
                "requires_confirmation": True,
            }

    workspace.preview_mode = nxt["preview_mode"]
    workspace.automation_enabled = nxt["automation_enabled"]
    workspace.global_pause = nxt["global_pause"]
    workspace.save(update_fields=["preview_mode", "automation_enabled", "global_pause", "updated_at"])

    changed_keys = [k for k in PROTECTED_CONTROL_FIELDS if prev[k] != nxt[k]]
    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action="workspace.publishing_controls.updated",
        resource_type="Workspace",
        resource_id=str(workspace.id),
        summary=f"Updated publishing controls ({', '.join(changed_keys)}).",
        metadata={
            "previous": prev,
            "current": nxt,
            "confirm_live_controls": bool(confirm_live_controls),
        },
    )
    return True, None


class RegisterView(generics.CreateAPIView):
    permission_classes = [permissions.AllowAny]
    serializer_class = RegisterSerializer


class MeView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        memberships = WorkspaceMember.objects.filter(
            user=request.user, is_active=True
        ).select_related("workspace")
        return Response(
            {
                "user": UserSerializer(request.user).data,
                "workspaces": [
                    {
                        "id": str(m.workspace.id),
                        "name": m.workspace.name,
                        "slug": m.workspace.slug,
                        "role": m.role,
                        "preview_mode": m.workspace.preview_mode,
                        "automation_enabled": m.workspace.automation_enabled,
                        "global_pause": m.workspace.global_pause,
                    }
                    for m in memberships
                ],
            }
        )

    def patch(self, request):
        serializer = UserSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class WorkspaceViewSet(viewsets.ModelViewSet):
    serializer_class = WorkspaceSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        return Workspace.objects.filter(
            memberships__user=self.request.user, memberships__is_active=True
        ).select_related("brand_kit").distinct()

    def perform_create(self, serializer):
        workspace = serializer.save(
            owner=self.request.user,
            preview_mode=True,
            automation_enabled=False,
            global_pause=True,
        )
        WorkspaceMember.objects.create(
            workspace=workspace,
            user=self.request.user,
            role=WorkspaceMember.Role.OWNER,
        )
        BrandKit.objects.create(workspace=workspace, store_name=workspace.name)

    def perform_update(self, serializer):
        instance = serializer.instance
        changing_admin_fields = any(field in serializer.validated_data for field in PROTECTED_ADMIN_FIELDS)
        if changing_admin_fields:
            role = get_workspace_role(self.request.user, str(instance.id))
            if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["admin"]:
                raise PermissionDenied("Owner or admin role is required to modify publishing controls or limits.")

        changing_controls = any(field in serializer.validated_data for field in PROTECTED_CONTROL_FIELDS)
        if changing_controls:
            next_preview = serializer.validated_data.pop("preview_mode", instance.preview_mode)
            next_auto = serializer.validated_data.pop("automation_enabled", instance.automation_enabled)
            next_pause = serializer.validated_data.pop("global_pause", instance.global_pause)
            confirm_raw = self.request.data.get("confirm_live_controls", False)
            confirm_live = confirm_raw is True or str(confirm_raw).strip().lower() == "true"

            ok, err_payload = _apply_publishing_controls(
                instance,
                self.request.user,
                next_preview_mode=next_preview,
                next_automation_enabled=next_auto,
                next_global_pause=next_pause,
                confirm_live_controls=confirm_live,
            )
            if not ok:
                raise ValidationError(err_payload)

        serializer.save()

    @action(detail=True, methods=["get", "patch", "post"], url_path="publishing-controls")
    def publishing_controls(self, request, pk=None):
        """Read or update owner/admin workspace publishing controls (preview_mode, automation_enabled, global_pause)."""
        workspace = self.get_object()
        if request.method == "GET":
            return Response(
                {
                    "workspace_id": str(workspace.id),
                    "role": get_workspace_role(request.user, str(workspace.id)),
                    "preview_mode": workspace.preview_mode,
                    "automation_enabled": workspace.automation_enabled,
                    "global_pause": workspace.global_pause,
                    "publishing_safeguards": get_workspace_publishing_safeguards(workspace),
                }
            )

        role = get_workspace_role(request.user, str(workspace.id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["admin"]:
            return Response(
                {"detail": "Owner or admin role is required to update publishing controls."},
                status=status.HTTP_403_FORBIDDEN,
            )

        ctrl_serializer = PublishingControlsSerializer(data=request.data)
        ctrl_serializer.is_valid(raise_exception=True)
        data = ctrl_serializer.validated_data

        ok, err_payload = _apply_publishing_controls(
            workspace,
            request.user,
            next_preview_mode=data.get("preview_mode", workspace.preview_mode),
            next_automation_enabled=data.get("automation_enabled", workspace.automation_enabled),
            next_global_pause=data.get("global_pause", workspace.global_pause),
            confirm_live_controls=bool(data.get("confirm_live_controls", False)),
        )
        if not ok:
            return Response(err_payload, status=status.HTTP_400_BAD_REQUEST)

        workspace.refresh_from_db()
        return Response(WorkspaceSerializer(workspace, context={"request": request}).data)

    @action(detail=True, methods=["get", "patch"], url_path="brand-kit")
    def brand_kit(self, request, pk=None):
        workspace = self.get_object()
        brand_kit, _ = BrandKit.objects.get_or_create(
            workspace=workspace, defaults={"store_name": workspace.name}
        )
        if request.method == "GET":
            return Response(BrandKitSerializer(brand_kit).data)
        serializer = BrandKitSerializer(brand_kit, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        AuditLog.objects.create(
            workspace=workspace,
            actor=request.user,
            action="brand_kit.updated",
            resource_type="BrandKit",
            resource_id=str(brand_kit.id),
        )
        return Response(serializer.data)

    @action(detail=True, methods=["get"], url_path="members")
    def members(self, request, pk=None):
        workspace = self.get_object()
        qs = WorkspaceMember.objects.filter(workspace=workspace).select_related("user")
        return Response(WorkspaceMemberSerializer(qs, many=True).data)


class LoginView(TokenObtainPairView):
    permission_classes = [permissions.AllowAny]


class RefreshView(TokenRefreshView):
    permission_classes = [permissions.AllowAny]
