from rest_framework import generics, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.core.permissions import IsWorkspaceMember
from .models import AuditLog, BrandKit, Workspace, WorkspaceMember
from .serializers import (
    BrandKitSerializer,
    RegisterSerializer,
    UserSerializer,
    WorkspaceMemberSerializer,
    WorkspaceSerializer,
)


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
