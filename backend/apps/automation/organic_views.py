"""REST API endpoints for independent Instagram Organic Content Mode."""
from __future__ import annotations

from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import Workspace
from apps.core.permissions import ROLE_RANK, get_workspace_role
from .models import OrganicContentPost
from .organic_service import (
    configure_organic_mode,
    generate_organic_post,
    get_organic_analytics,
    get_organic_queue,
    get_organic_status_summary,
    regenerate_organic_post,
    retry_organic_post,
    run_organic_autopilot_tick,
    serialize_organic_post,
)
from .publisher import publish_organic_post_to_instagram


def _resolve_workspace(request, *, min_role: str = "viewer") -> tuple[Workspace | None, str, Response | None]:
    ws_id = request.query_params.get("workspace") or (
        request.data.get("workspace") if isinstance(request.data, dict) else None
    )
    if not ws_id:
        return None, "", Response({"detail": "workspace parameter is required."}, status=status.HTTP_400_BAD_REQUEST)
    role = get_workspace_role(request.user, str(ws_id))
    if not role:
        return None, "", Response({"detail": "Not a member of this workspace."}, status=status.HTTP_403_FORBIDDEN)
    if ROLE_RANK.get(role, 0) < ROLE_RANK.get(min_role, 1):
        return None, role, Response({"detail": f"Requires {min_role} role or higher."}, status=status.HTTP_403_FORBIDDEN)
    ws = Workspace.objects.filter(id=ws_id).first()
    if not ws:
        return None, role, Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
    return ws, role, None


class OrganicStatusView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        ws, _, err = _resolve_workspace(request, min_role="viewer")
        if err:
            return err
        return Response(get_organic_status_summary(ws))


class OrganicConfigureView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        ws, role, err = _resolve_workspace(request, min_role="admin")
        if err:
            return err
        data = request.data if isinstance(request.data, dict) else {}
        res = configure_organic_mode(ws, data, actor_user=request.user, actor_role=role)
        if not res.get("ok"):
            return Response(res, status=status.HTTP_400_BAD_REQUEST)
        return Response(res)


class OrganicGenerateView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        ws, _, err = _resolve_workspace(request, min_role="editor")
        if err:
            return err
        data = request.data if isinstance(request.data, dict) else {}
        res = generate_organic_post(
            ws,
            content_format=str(data.get("content_format") or "carousel"),
            language=str(data.get("language") or "en"),
            preferred_category=data.get("category") or None,
            v3_format=data.get("v3_format") or None,
            design_style=data.get("design_style") or None,
            renderer_version=data.get("renderer_version") or None,
            enqueue_render=bool(data.get("enqueue_render", False)),
        )
        post = res["post"]
        return Response(
            {
                "ok": True,
                "created": res["created"],
                "render_job_id": res.get("render_job_id"),
                "renderer_version": res.get("renderer_version"),
                "post": serialize_organic_post(post),
            },
            status=status.HTTP_201_CREATED,
        )


class OrganicRunCycleView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        ws, _, err = _resolve_workspace(request, min_role="admin")
        if err:
            return err
        res = run_organic_autopilot_tick(worker_id=f"manual:{request.user.id}", workspace_id=str(ws.id))
        return Response(res)


class OrganicQueueView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        ws, _, err = _resolve_workspace(request, min_role="viewer")
        if err:
            return err
        return Response({"results": get_organic_queue(ws)})


class OrganicAnalyticsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        ws, _, err = _resolve_workspace(request, min_role="viewer")
        if err:
            return err
        return Response(get_organic_analytics(ws))


class OrganicPostDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, post_id: str):
        ws, _, err = _resolve_workspace(request, min_role="viewer")
        if err:
            return err
        post = OrganicContentPost.objects.filter(id=post_id, workspace=ws).first()
        if not post:
            return Response({"detail": "Organic post not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(serialize_organic_post(post))


class OrganicPostDryRunView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, post_id: str):
        ws, _, err = _resolve_workspace(request, min_role="editor")
        if err:
            return err
        post = OrganicContentPost.objects.filter(id=post_id, workspace=ws).first()
        if not post:
            return Response({"detail": "Organic post not found."}, status=status.HTTP_404_NOT_FOUND)
        res = publish_organic_post_to_instagram(post, dry_run_override=True)
        return Response({**res, "post": serialize_organic_post(post)})


class OrganicPostRetryView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, post_id: str):
        ws, _, err = _resolve_workspace(request, min_role="editor")
        if err:
            return err
        res = retry_organic_post(ws, str(post_id))
        if not res.get("ok") and "not found" in str(res.get("error", "")).lower():
            return Response(res, status=status.HTTP_404_NOT_FOUND)
        return Response(res)


class OrganicPostSkipView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, post_id: str):
        ws, _, err = _resolve_workspace(request, min_role="editor")
        if err:
            return err
        post = OrganicContentPost.objects.filter(id=post_id, workspace=ws).first()
        if not post:
            return Response({"detail": "Organic post not found."}, status=status.HTTP_404_NOT_FOUND)
        if post.status == OrganicContentPost.Status.PUBLISHED and post.platform_post_id:
            return Response({"detail": "Cannot skip an already published post."}, status=status.HTTP_400_BAD_REQUEST)
        post.status = OrganicContentPost.Status.SKIPPED
        post.save(update_fields=["status", "updated_at"])
        return Response({"ok": True, "post": serialize_organic_post(post)})


class OrganicPostRegenerateView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, post_id: str):
        ws, _, err = _resolve_workspace(request, min_role="editor")
        if err:
            return err
        data = request.data if isinstance(request.data, dict) else {}
        res = regenerate_organic_post(
            ws,
            str(post_id),
            actor=request.user,
            renderer_version=data.get("renderer_version") or None,
        )
        if not res.get("ok"):
            err_msg = str(res.get("error", "")).lower()
            code = status.HTTP_404_NOT_FOUND if "not found" in err_msg else status.HTTP_400_BAD_REQUEST
            return Response(res, status=code)
        return Response(res, status=status.HTTP_202_ACCEPTED)
