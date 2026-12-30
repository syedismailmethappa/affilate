import uuid

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import Workspace
from apps.automation.models import AutomationJob, ScheduledPost
from apps.automation.queue import (
    check_daily_quota,
    dispatch_github_workflow,
    enqueue_job,
    find_duplicate_active_render_job,
    mark_job_dispatched,
)
from apps.automation.serializers import AutomationJobSerializer, ScheduledPostSerializer
from apps.commerce.models import Product
from apps.core.permissions import ROLE_RANK, IsWorkspaceMember, get_workspace_role
from apps.media_pipeline.image_renderer import PRESET_PALETTES, SIZES
from .models import ContentDraft, ContentTemplate, MediaAsset, VideoProject
from .serializers import (
    ContentDraftSerializer,
    ContentTemplateSerializer,
    MediaAssetSerializer,
    VideoProjectSerializer,
)
from .services.gemini_service import generate_marketing_content
from .services.tamil_validator import ensure_voice_matches_language, validate_tamil_script


def _resolve_studio_workspace(request, workspace_id: str | None, min_role: str = "editor"):
    if not workspace_id:
        return None, Response({"detail": "workspace is required."}, status=status.HTTP_400_BAD_REQUEST)
    role = get_workspace_role(request.user, workspace_id)
    if not role or ROLE_RANK.get(role, 0) < ROLE_RANK.get(min_role, 2):
        return None, Response(
            {"detail": f"Requires {min_role} permission in this workspace."},
            status=status.HTTP_403_FORBIDDEN,
        )
    ws = Workspace.objects.filter(id=workspace_id).first()
    if not ws:
        return None, Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
    return ws, None


class ContentTemplateViewSet(viewsets.ModelViewSet):
    serializer_class = ContentTemplateSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        qs = ContentTemplate.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).distinct()
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        return qs


class ContentDraftViewSet(viewsets.ModelViewSet):
    serializer_class = ContentDraftSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        qs = (
            ContentDraft.objects.filter(
                workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
            )
            .select_related("product")
            .distinct()
        )
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        product_id = self.request.query_params.get("product")
        if product_id:
            qs = qs.filter(product_id=product_id)
        approval_status = self.request.query_params.get("approval_status")
        if approval_status:
            qs = qs.filter(approval_status=approval_status)
        return qs.order_by("-created_at")

    @action(detail=False, methods=["post"], url_path="generate")
    def generate(self, request):
        product_id = request.data.get("product")
        language = request.data.get("language", "en")
        product = (
            Product.objects.filter(
                id=product_id,
                workspace__memberships__user=request.user,
                workspace__memberships__is_active=True,
            )
            .select_related("workspace", "network")
            .first()
        )
        if not product:
            return Response({"detail": "Product not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            generated = generate_marketing_content(product, language=language)
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        draft = ContentDraft.objects.create(
            workspace=product.workspace,
            product=product,
            language=language,
            recommendation=generated.get("recommendation", ""),
            short_caption=generated.get("short_caption", ""),
            features_summary=generated.get("features_summary", []),
            comparison_notes=generated.get("comparison_notes", ""),
            advantages_limitations=generated.get("advantages_limitations", {}),
            call_to_action=generated.get("call_to_action", ""),
            hashtags=generated.get("hashtags", []),
            reel_narration=generated.get("reel_narration", ""),
            story_content=generated.get("story_content", ""),
            affiliate_disclosure=generated.get("affiliate_disclosure", ""),
            script_validation_passed=generated.get("script_validation_passed", True),
            script_validation_errors=generated.get("script_validation_errors", []),
            model_used=generated.get("model_used", ""),
            approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        )
        return Response(ContentDraftSerializer(draft).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        draft = self.get_object()
        if draft.language == "ta" and not draft.script_validation_passed:
            return Response(
                {"detail": "Tamil script validation failed. Resolve script errors before approving."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        draft.approval_status = ContentDraft.ApprovalStatus.APPROVED
        draft.approved_by = request.user
        draft.save(update_fields=["approval_status", "approved_by"])
        return Response(ContentDraftSerializer(draft).data)


class ValidateTamilView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        text = request.data.get("text", "")
        result = validate_tamil_script(text)
        return Response(
            {
                "valid": result.valid,
                "errors": result.errors,
                "tamil_ratio": result.tamil_ratio,
                "normalized_text": result.normalized_text,
            }
        )


class VideoProjectViewSet(viewsets.ModelViewSet):
    serializer_class = VideoProjectSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        qs = (
            VideoProject.objects.filter(
                workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
            )
            .select_related("product", "video_asset")
            .distinct()
        )
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        product_id = self.request.query_params.get("product")
        if product_id:
            qs = qs.filter(product_id=product_id)
        return qs.order_by("-created_at")

    def perform_create(self, serializer):
        lang = serializer.validated_data.get("language", "ta")
        voice = serializer.validated_data.get("voice_name", VideoProject.Voice.TA_VALLUVAR)
        script = serializer.validated_data.get("narration_script", "")
        ensure_voice_matches_language(lang, voice)
        normalized = script
        if lang == "ta":
            validation = validate_tamil_script(script)
            if not validation.valid:
                from rest_framework.exceptions import ValidationError

                raise ValidationError({"narration_script": validation.errors})
            normalized = validation.normalized_text
        serializer.save(normalized_script=normalized)


class MediaAssetViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = MediaAssetSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        qs = (
            MediaAsset.objects.filter(
                workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
            )
            .select_related("product")
            .distinct()
        )
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        product_id = self.request.query_params.get("product")
        if product_id:
            qs = qs.filter(product_id=product_id)
        asset_type = self.request.query_params.get("asset_type")
        if asset_type:
            qs = qs.filter(asset_type=asset_type)
        return qs.order_by("-created_at")


class StudioRenderImageView(APIView):
    """Queue a server-backed promotional PNG render job with duplicate prevention and rights checks."""

    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "editor"

    def post(self, request):
        ws, err = _resolve_studio_workspace(request, request.data.get("workspace"), min_role="editor")
        if err:
            return err

        product_id = request.data.get("product")
        product = (
            Product.objects.filter(id=product_id, workspace=ws)
            .prefetch_related("media_items")
            .first()
        )
        if not product:
            return Response({"detail": "Product not found in workspace."}, status=status.HTTP_404_NOT_FOUND)

        has_rights = any(m.can_use_in_render for m in product.media_items.all())
        if not has_rights and ws.block_render_without_media_rights:
            return Response(
                {
                    "detail": (
                        "Workspace policy blocks rendering without authorized product media. "
                        "Upload permitted media in Product Catalog first."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        format_type = str(request.data.get("format_type", "1080x1080"))
        if format_type not in SIZES:
            return Response({"detail": f"Unsupported format_type: {format_type}"}, status=status.HTTP_400_BAD_REQUEST)

        preset_key = str(request.data.get("preset_key", "featured_product"))
        if preset_key not in PRESET_PALETTES:
            preset_key = "featured_product"

        language = "ta" if str(request.data.get("language", "en")) == "ta" else "en"
        draft_id = request.data.get("draft")
        if draft_id:
            if not ContentDraft.objects.filter(id=draft_id, workspace=ws).exists():
                return Response({"detail": "Draft not found in workspace."}, status=status.HTTP_404_NOT_FOUND)

        dedupe_key = f"render_image:{ws.id}:{product.id}:{format_type}:{preset_key}:{language}"
        existing = find_duplicate_active_render_job(ws, AutomationJob.JobType.RENDER_IMAGE, dedupe_key)
        if existing:
            return Response(
                {
                    "duplicate": True,
                    "job": AutomationJobSerializer(existing).data,
                    "dispatch_status": "already_queued",
                    "message": "An identical image render job is already queued or running.",
                },
                status=status.HTTP_200_OK,
            )

        job, _ = enqueue_job(
            ws,
            AutomationJob.JobType.RENDER_IMAGE,
            idempotency_key=f"{dedupe_key}:{uuid.uuid4().hex[:12]}",
            payload={
                "dedupe_key": dedupe_key,
                "manual_render": True,
                "product_id": str(product.id),
                "product_title": product.title[:120],
                "draft_id": str(draft_id) if draft_id else None,
                "format_type": format_type,
                "preset_key": preset_key,
                "language": language,
                "stage": "queued",
                "progress_pct": 0,
                "has_authorized_media": has_rights,
            },
        )
        ok, dispatch_note = dispatch_github_workflow("image-render.yml", {"job_id": str(job.id)})
        if ok:
            mark_job_dispatched(str(job.id), dispatcher="studio-api")
            job.refresh_from_db()

        return Response(
            {
                "duplicate": False,
                "job": AutomationJobSerializer(job).data,
                "dispatch_status": "dispatched" if ok else "queued_for_scheduler",
                "dispatch_note": dispatch_note,
                "text_only_expected": not has_rights,
            },
            status=status.HTTP_201_CREATED,
        )


class StudioRenderReelView(APIView):
    """Create a validated VideoProject and queue a server-backed vertical 1080x1920 MP4 Reel job."""

    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "editor"

    def post(self, request):
        ws, err = _resolve_studio_workspace(request, request.data.get("workspace"), min_role="editor")
        if err:
            return err

        product_id = request.data.get("product")
        product = (
            Product.objects.filter(id=product_id, workspace=ws)
            .prefetch_related("media_items")
            .first()
        )
        if not product:
            return Response({"detail": "Product not found in workspace."}, status=status.HTTP_404_NOT_FOUND)

        has_rights = any(m.can_use_in_render for m in product.media_items.all())
        if not has_rights and ws.block_render_without_media_rights:
            return Response(
                {
                    "detail": (
                        "Workspace policy blocks rendering without authorized product media. "
                        "Upload permitted media in Product Catalog first."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        language = "ta" if str(request.data.get("language", "ta")) == "ta" else "en"
        default_voice = VideoProject.Voice.TA_VALLUVAR if language == "ta" else VideoProject.Voice.EN_NEERJA
        voice_name = str(request.data.get("voice_name", default_voice))
        script = str(request.data.get("narration_script", "")).strip()

        if not script:
            return Response({"detail": "narration_script is required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            ensure_voice_matches_language(language, voice_name)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        normalized = script
        if language == "ta":
            validation = validate_tamil_script(script)
            if not validation.valid:
                return Response(
                    {"detail": "; ".join(validation.errors), "errors": validation.errors},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            normalized = validation.normalized_text

        draft_obj = None
        draft_id = request.data.get("draft")
        if draft_id:
            draft_obj = ContentDraft.objects.filter(id=draft_id, workspace=ws).first()
            if not draft_obj:
                return Response({"detail": "Draft not found in workspace."}, status=status.HTTP_404_NOT_FOUND)

        dedupe_key = f"render_video:{ws.id}:{product.id}:{language}:{voice_name}"
        existing = find_duplicate_active_render_job(ws, AutomationJob.JobType.RENDER_VIDEO, dedupe_key)
        if existing:
            return Response(
                {
                    "duplicate": True,
                    "job": AutomationJobSerializer(existing).data,
                    "project_id": (existing.payload or {}).get("project_id"),
                    "dispatch_status": "already_queued",
                    "message": "A Reel render job for this product and voice is already queued or running.",
                },
                status=status.HTTP_200_OK,
            )

        project = VideoProject.objects.create(
            workspace=ws,
            product=product,
            draft=draft_obj,
            language=language,
            voice_name=voice_name,
            narration_script=script,
            normalized_script=normalized,
            duration_target_seconds=max(10, min(int(request.data.get("duration_target_seconds", 28) or 28), 90)),
            render_status=VideoProject.RenderStatus.PENDING,
        )

        job, _ = enqueue_job(
            ws,
            AutomationJob.JobType.RENDER_VIDEO,
            idempotency_key=f"{dedupe_key}:{uuid.uuid4().hex[:12]}",
            payload={
                "dedupe_key": dedupe_key,
                "manual_render": True,
                "product_id": str(product.id),
                "product_title": product.title[:120],
                "project_id": str(project.id),
                "draft_id": str(draft_obj.id) if draft_obj else None,
                "language": language,
                "voice_name": voice_name,
                "stage": "queued",
                "progress_pct": 0,
                "has_authorized_media": has_rights,
            },
        )
        ok, dispatch_note = dispatch_github_workflow(
            "video-render.yml",
            {"project_id": str(project.id), "job_id": str(job.id)},
        )
        if ok:
            mark_job_dispatched(str(job.id), dispatcher="studio-api")
            job.refresh_from_db()

        return Response(
            {
                "duplicate": False,
                "project": VideoProjectSerializer(project).data,
                "job": AutomationJobSerializer(job).data,
                "dispatch_status": "dispatched" if ok else "queued_for_scheduler",
                "dispatch_note": dispatch_note,
                "text_only_expected": not has_rights,
            },
            status=status.HTTP_201_CREATED,
        )


class StudioSchedulePostView(APIView):
    """Schedule approved content safely in DRY_RUN mode enforcing daily quotas and workspace isolation."""

    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "editor"

    def post(self, request):
        ws, err = _resolve_studio_workspace(request, request.data.get("workspace"), min_role="editor")
        if err:
            return err

        product = Product.objects.filter(id=request.data.get("product"), workspace=ws).first()
        if not product:
            return Response({"detail": "Product not found in workspace."}, status=status.HTTP_404_NOT_FOUND)

        draft_id = request.data.get("draft")
        draft = None
        if draft_id:
            draft = ContentDraft.objects.filter(id=draft_id, workspace=ws).first()
            if not draft:
                return Response({"detail": "Draft not found in workspace."}, status=status.HTTP_404_NOT_FOUND)
            if draft.approval_status != ContentDraft.ApprovalStatus.APPROVED:
                return Response(
                    {"detail": "Only approved drafts can be scheduled."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if draft.language == "ta" and not draft.script_validation_passed:
                return Response(
                    {"detail": "Tamil script validation failed for this draft."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        media_asset = None
        media_asset_id = request.data.get("media_asset")
        if media_asset_id:
            media_asset = MediaAsset.objects.filter(id=media_asset_id, workspace=ws).first()
            if not media_asset:
                return Response({"detail": "Media asset not found in workspace."}, status=status.HTTP_404_NOT_FOUND)

        content_kind = "reel" if request.data.get("content_kind") == "reel" else "image"
        raw_dt = str(request.data.get("scheduled_for", "")).strip()
        scheduled_for = parse_datetime(raw_dt) if raw_dt else timezone.now()
        if not scheduled_for:
            return Response({"detail": "Invalid scheduled_for timestamp."}, status=status.HTTP_400_BAD_REQUEST)
        if timezone.is_naive(scheduled_for):
            scheduled_for = timezone.make_aware(scheduled_for, timezone.get_current_timezone())

        allowed, count, limit = check_daily_quota(ws, content_kind, target_dt=scheduled_for)
        if not allowed:
            return Response(
                {"detail": f"Daily {content_kind} limit reached ({count}/{limit}) for that IST date."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        is_dry_run = bool(
            settings.DRY_RUN
            or not settings.ALLOW_LIVE_PUBLISHING
            or not settings.ENABLE_SCHEDULED_LIVE_PUBLISHING
        )
        idem_key = f"sched:{ws.id}:{product.id}:{content_kind}:{scheduled_for.strftime('%Y%m%d%H%M')}"
        post, created = ScheduledPost.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "workspace": ws,
                "product": product,
                "draft": draft,
                "media_asset": media_asset,
                "channel": str(request.data.get("channel", "instagram"))[:32],
                "content_kind": content_kind,
                "scheduled_for": scheduled_for,
                "status": ScheduledPost.Status.READY if media_asset else ScheduledPost.Status.PLANNED,
                "is_dry_run": is_dry_run,
            },
        )
        return Response(
            {
                "duplicate": not created,
                "scheduled_post": ScheduledPostSerializer(post).data,
                "is_dry_run": post.is_dry_run,
            },
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )
