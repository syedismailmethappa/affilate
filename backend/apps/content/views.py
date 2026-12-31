from datetime import timedelta
import logging
import uuid
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import AuditLog, Workspace
from apps.automation.models import AutomationJob, ScheduledPost
from apps.automation.queue import (
    build_bounded_idempotency_key,
    check_daily_quota,
    dispatch_github_workflow,
    enqueue_job,
    find_duplicate_active_render_job,
    mark_job_dispatched,
)
from apps.automation.serializers import AutomationJobSerializer, ScheduledPostSerializer
from apps.commerce.models import Product
from apps.core.permissions import ROLE_RANK, IsWorkspaceMember, get_workspace_role
from apps.core.security import sanitize_error_message
from apps.media_pipeline.image_renderer import PRESET_PALETTES, SIZES
from apps.media_pipeline.music_library import (
    BUILTIN_BY_ID,
    MUSIC_STYLES,
    list_builtin_tracks,
    list_music_styles,
    list_video_music_moods,
)
from apps.media_pipeline.templates_library import (
    UNIFIED_GRAPHIC_TEMPLATE_BY_ID,
    list_cinematic_templates,
    list_graphic_video_templates,
    resolve_graphic_to_video_template,
)
from apps.media_pipeline.video_renderer import ANIMATION_STYLES
from .models import ContentDraft, ContentTemplate, MediaAsset, VideoProject
from .serializers import (
    ContentDraftSerializer,
    ContentTemplateSerializer,
    MediaAssetSerializer,
    VideoProjectSerializer,
)
from .services.gemini_service import generate_marketing_content
from .services.tamil_validator import ensure_voice_matches_language, validate_tamil_script
from .services.ugc_prompt import build_ugc_video_prompt

IST = ZoneInfo("Asia/Kolkata")
ALLOWED_PUBLISH_CHANNELS = {"instagram", "facebook_page"}
logger = logging.getLogger(__name__)


def _collect_video_project_job_refs(workspace) -> tuple[set[str], dict[str, AutomationJob]]:
    """Return (project_ids_with_any_job, active_job_by_product_id) for render_video jobs in workspace."""
    referenced_project_ids: set[str] = set()
    active_job_by_product: dict[str, AutomationJob] = {}
    jobs = AutomationJob.objects.filter(
        workspace=workspace,
        job_type=AutomationJob.JobType.RENDER_VIDEO,
    ).order_by("-created_at")
    for job in jobs:
        payload = job.payload or {}
        proj_id = str(payload.get("project_id") or "").strip()
        if proj_id:
            referenced_project_ids.add(proj_id)
        if job.status in (AutomationJob.Status.QUEUED, AutomationJob.Status.RUNNING):
            prod_id = str(payload.get("product_id") or "").strip()
            if prod_id and prod_id not in active_job_by_product:
                active_job_by_product[prod_id] = job
    return referenced_project_ids, active_job_by_product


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
            .select_related("product", "approved_by", "workspace")
            .annotate(
                scheduled_posts_count_annotated=Count(
                    "scheduledpost",
                    filter=~Q(scheduledpost__status=ScheduledPost.Status.SKIPPED),
                    distinct=True,
                )
            )
            .distinct()
        )
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        product_id = self.request.query_params.get("product")
        if product_id:
            qs = qs.filter(product_id=product_id)
        approval_status = self.request.query_params.get("approval_status")
        if approval_status == "auto_validated":
            qs = qs.filter(
                approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
                advantages_limitations__automated_quality_gate_passed=True,
                advantages_limitations__approval_basis="autopilot_v6_policy",
            )
        elif approval_status:
            qs = qs.filter(approval_status=approval_status)
        return qs.order_by("-created_at")

    def _require_role(self, request, workspace_id: str, min_role: str, action_label: str):
        role = get_workspace_role(request.user, workspace_id)
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK.get(min_role, 2):
            return Response(
                {"detail": f"Requires {min_role} permission in this workspace to {action_label}."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def _build_draft_metadata(
        self,
        existing_meta,
        *,
        media_asset_id=...,
        platform: str = "",
        content_type: str = "",
        tone: str = "",
        review_state: str | None = None,
        review_note: str | None = None,
        reviewed_by_email: str | None = None,
        reviewed_at: str | None = None,
        submitted_for_review_at: str | None = None,
        live_publish_confirmed: bool | None = None,
    ) -> dict:
        meta = dict(existing_meta) if isinstance(existing_meta, dict) else {}
        if media_asset_id is not ...:
            if media_asset_id:
                meta["media_asset_id"] = str(media_asset_id)
            else:
                meta.pop("media_asset_id", None)
        if platform:
            meta["platform"] = str(platform)[:48]
        if content_type:
            meta["content_type"] = str(content_type)[:48]
        if tone:
            meta["tone"] = str(tone)[:48]
        if review_state is not None:
            meta["review_state"] = review_state
        if review_note is not None:
            meta["review_note"] = str(review_note).strip()[:600]
        if reviewed_by_email is not None:
            meta["reviewed_by_email"] = reviewed_by_email
        if reviewed_at is not None:
            meta["reviewed_at"] = reviewed_at
        if submitted_for_review_at is not None:
            meta["submitted_for_review_at"] = submitted_for_review_at
        if live_publish_confirmed is not None:
            meta["live_publish_confirmed"] = bool(live_publish_confirmed)
        return meta

    def _validate_language_and_disclosure(self, workspace, language: str, caption: str, narration: str, disclosure: str):
        final_disclosure = (disclosure or "").strip() or (
            workspace.affiliate_disclosure_ta if language == "ta" else workspace.affiliate_disclosure_en
        )
        final_caption = (caption or "").strip()
        if final_disclosure and final_caption and final_disclosure not in final_caption:
            final_caption = f"{final_caption}\n\n{final_disclosure}"

        script_valid = True
        script_errors: list[str] = []
        if language == "ta":
            text_to_check = (narration or "").strip() or final_caption
            if text_to_check:
                result = validate_tamil_script(text_to_check)
                script_valid = result.valid
                script_errors = result.errors
        return final_caption, final_disclosure, script_valid, script_errors

    def perform_create(self, serializer):
        from rest_framework.exceptions import PermissionDenied, ValidationError

        ws = serializer.validated_data["workspace"]
        role = get_workspace_role(self.request.user, str(ws.id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            raise PermissionDenied("Requires editor permission in this workspace to create drafts.")

        media_asset_id = serializer.validated_data.pop("media_asset", ...)
        platform = serializer.validated_data.pop("platform", "")
        content_type = serializer.validated_data.pop("content_type", "")
        tone = serializer.validated_data.pop("tone", "")
        language = serializer.validated_data.get("language", ContentDraft.Language.EN)
        desired_status = serializer.validated_data.get("approval_status", ContentDraft.ApprovalStatus.DRAFT)
        caption = serializer.validated_data.get("short_caption", "")
        narration = serializer.validated_data.get("reel_narration", "")
        disclosure = serializer.validated_data.get("affiliate_disclosure", "")

        final_caption, final_disclosure, script_valid, script_errors = self._validate_language_and_disclosure(
            ws, language, caption, narration, disclosure
        )
        if desired_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW and language == "ta" and not script_valid:
            raise ValidationError({"short_caption": script_errors or ["Tamil script validation failed."]})

        now_iso = timezone.now().isoformat()
        meta = self._build_draft_metadata(
            serializer.validated_data.get("advantages_limitations"),
            media_asset_id=media_asset_id,
            platform=platform,
            content_type=content_type,
            tone=tone,
            review_state=desired_status,
            submitted_for_review_at=now_iso if desired_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW else None,
        )

        draft = serializer.save(
            short_caption=final_caption,
            affiliate_disclosure=final_disclosure,
            advantages_limitations=meta,
            script_validation_passed=script_valid,
            script_validation_errors=script_errors,
            model_used=f"{tone or 'studio'} · {platform or 'instagram'} · manual-editor",
            approval_status=desired_status,
            approved_by=None,
        )
        AuditLog.objects.create(
            workspace=ws,
            actor=self.request.user,
            action="content.draft.submitted" if desired_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW else "content.draft.created",
            resource_type="ContentDraft",
            resource_id=str(draft.id),
            summary=f"Saved {draft.language.upper()} content draft ({draft.approval_status}) for '{draft.product.title[:60]}'.",
        )

    def perform_update(self, serializer):
        from rest_framework.exceptions import PermissionDenied, ValidationError

        instance = serializer.instance
        role = get_workspace_role(self.request.user, str(instance.workspace_id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            raise PermissionDenied("Requires editor permission in this workspace to update drafts.")

        media_asset_id = serializer.validated_data.pop("media_asset", ...)
        platform = serializer.validated_data.pop("platform", "")
        content_type = serializer.validated_data.pop("content_type", "")
        tone = serializer.validated_data.pop("tone", "")
        language = serializer.validated_data.get("language", instance.language)
        desired_status = serializer.validated_data.get("approval_status", instance.approval_status)
        if desired_status not in (
            ContentDraft.ApprovalStatus.DRAFT,
            ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        ):
            desired_status = ContentDraft.ApprovalStatus.DRAFT

        caption = serializer.validated_data.get("short_caption", instance.short_caption)
        narration = serializer.validated_data.get("reel_narration", instance.reel_narration)
        disclosure = serializer.validated_data.get("affiliate_disclosure", instance.affiliate_disclosure)

        final_caption, final_disclosure, script_valid, script_errors = self._validate_language_and_disclosure(
            instance.workspace, language, caption, narration, disclosure
        )
        if desired_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW and language == "ta" and not script_valid:
            raise ValidationError({"short_caption": script_errors or ["Tamil script validation failed."]})

        now_iso = timezone.now().isoformat()
        meta = self._build_draft_metadata(
            serializer.validated_data.get("advantages_limitations", instance.advantages_limitations),
            media_asset_id=media_asset_id,
            platform=platform,
            content_type=content_type,
            tone=tone,
            review_state=desired_status,
            submitted_for_review_at=now_iso if desired_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW else None,
        )

        # Any content edit invalidates prior approval so changes must be reviewed again.
        draft = serializer.save(
            short_caption=final_caption,
            affiliate_disclosure=final_disclosure,
            advantages_limitations=meta,
            script_validation_passed=script_valid,
            script_validation_errors=script_errors,
            approval_status=desired_status,
            approved_by=None,
        )
        AuditLog.objects.create(
            workspace=draft.workspace,
            actor=self.request.user,
            action="content.draft.updated",
            resource_type="ContentDraft",
            resource_id=str(draft.id),
            summary=f"Updated {draft.language.upper()} content draft ({draft.approval_status}).",
        )

    def perform_destroy(self, instance):
        from rest_framework.exceptions import PermissionDenied

        role = get_workspace_role(self.request.user, str(instance.workspace_id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            raise PermissionDenied("Requires editor permission in this workspace to delete drafts.")
        instance.delete()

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
        perm_err = self._require_role(request, str(product.workspace_id), "editor", "generate drafts")
        if perm_err:
            return perm_err
        from apps.automation.free_tier import check_free_tier_quota_for_generation

        quota_gate = check_free_tier_quota_for_generation(
            product.workspace,
            resource_scope="gemini",
            record_alert=True,
        )
        if not quota_gate["allowed"]:
            return Response(
                {
                    "detail": quota_gate["reason"],
                    "paused_by_free_quota": True,
                    "paused_resources": quota_gate["paused_resources"],
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        requested_model = request.data.get("model")
        try:
            generated = generate_marketing_content(product, language=language, model=requested_model)
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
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

    @action(detail=True, methods=["post"], url_path="submit-review")
    def submit_review(self, request, pk=None):
        draft = self.get_object()
        perm_err = self._require_role(request, str(draft.workspace_id), "editor", "submit drafts for review")
        if perm_err:
            return perm_err

        media_asset_id = request.data.get("media_asset", ...)
        if media_asset_id not in (..., None, ""):
            asset = MediaAsset.objects.filter(id=media_asset_id, workspace=draft.workspace).first()
            if not asset:
                return Response(
                    {"detail": "Selected media asset was not found in this workspace."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if asset.product_id and asset.product_id != draft.product_id:
                return Response(
                    {"detail": "Selected media asset belongs to a different product."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            media_asset_id = str(asset.id)
        elif media_asset_id in (None, ""):
            media_asset_id = ...

        final_caption, final_disclosure, script_valid, script_errors = self._validate_language_and_disclosure(
            draft.workspace,
            draft.language,
            draft.short_caption,
            draft.reel_narration,
            draft.affiliate_disclosure,
        )
        if not final_caption.strip() and not (draft.reel_narration or "").strip():
            return Response(
                {"detail": "Add caption copy or narration before submitting for review."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if draft.language == "ta" and not script_valid:
            return Response(
                {"detail": "Tamil script validation failed. Resolve script errors before submitting.", "errors": script_errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        draft.short_caption = final_caption
        draft.affiliate_disclosure = final_disclosure
        draft.script_validation_passed = script_valid
        draft.script_validation_errors = script_errors
        draft.approval_status = ContentDraft.ApprovalStatus.AWAITING_REVIEW
        draft.approved_by = None
        draft.advantages_limitations = self._build_draft_metadata(
            draft.advantages_limitations,
            media_asset_id=media_asset_id,
            review_state=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
            review_note="",
            submitted_for_review_at=timezone.now().isoformat(),
        )
        draft.save(
            update_fields=[
                "short_caption",
                "affiliate_disclosure",
                "script_validation_passed",
                "script_validation_errors",
                "approval_status",
                "approved_by",
                "advantages_limitations",
                "updated_at",
            ]
        )
        AuditLog.objects.create(
            workspace=draft.workspace,
            actor=request.user,
            action="content.draft.submitted",
            resource_type="ContentDraft",
            resource_id=str(draft.id),
            summary=f"Submitted {draft.language.upper()} draft for human review.",
        )
        return Response(ContentDraftSerializer(draft).data)

    def _apply_approve_draft(self, draft, user, *, note: str = "", confirm_live_publish: bool = False):
        from apps.automation.models import ScheduledPost
        from apps.automation.queue import get_workspace_publishing_safeguards

        safeguards = get_workspace_publishing_safeguards(draft.workspace)
        live_confirmed = bool(confirm_live_publish and safeguards.get("live_publishing_allowed"))

        draft.approval_status = ContentDraft.ApprovalStatus.APPROVED
        draft.approved_by = user
        draft.advantages_limitations = self._build_draft_metadata(
            draft.advantages_limitations,
            review_state=ContentDraft.ApprovalStatus.APPROVED,
            review_note=note,
            reviewed_by_email=getattr(user, "email", str(user)),
            reviewed_at=timezone.now().isoformat(),
            live_publish_confirmed=live_confirmed,
        )
        draft.save(update_fields=["approval_status", "approved_by", "advantages_limitations", "updated_at"])

        # Keep DRY_RUN safe default if live publishing was NOT explicitly confirmed;
        # NEVER convert existing is_dry_run=True posts to live!
        if not live_confirmed:
            ScheduledPost.objects.filter(
                workspace=draft.workspace,
                draft=draft,
                idempotency_key__startswith="campaign:",
                status__in=[
                    ScheduledPost.Status.PLANNED,
                    ScheduledPost.Status.PREPARING,
                    ScheduledPost.Status.READY,
                ],
                is_dry_run=False,
            ).update(is_dry_run=True, updated_at=timezone.now())

        return draft

    def _apply_reject_draft(self, draft, user, *, note: str):
        from apps.automation.models import ScheduledPost
        from apps.automation.queue import sync_cancelled_jobs_for_post

        draft.approval_status = ContentDraft.ApprovalStatus.REJECTED
        draft.approved_by = None
        draft.advantages_limitations = self._build_draft_metadata(
            draft.advantages_limitations,
            review_state=ContentDraft.ApprovalStatus.REJECTED,
            review_note=note,
            reviewed_by_email=getattr(user, "email", str(user)),
            reviewed_at=timezone.now().isoformat(),
            live_publish_confirmed=False,
        )
        draft.save(update_fields=["approval_status", "approved_by", "advantages_limitations", "updated_at"])

        # Cleanly skip any planned/pending daily campaign ScheduledPost tied to this rejected draft.
        campaign_posts = ScheduledPost.objects.filter(
            workspace=draft.workspace,
            draft=draft,
            idempotency_key__startswith="campaign:",
            status__in=[
                ScheduledPost.Status.PLANNED,
                ScheduledPost.Status.PREPARING,
                ScheduledPost.Status.READY,
            ],
        )
        for post in campaign_posts:
            reason = f"Skipped: campaign draft rejected ({note[:180]})."
            post.status = ScheduledPost.Status.SKIPPED
            post.skip_reason = reason[:300]
            post.save(update_fields=["status", "skip_reason", "updated_at"])
            sync_cancelled_jobs_for_post(post, reason=reason)
        return draft

    def _apply_request_changes_draft(self, draft, user, *, note: str):
        draft.approval_status = ContentDraft.ApprovalStatus.DRAFT
        draft.approved_by = None
        draft.advantages_limitations = self._build_draft_metadata(
            draft.advantages_limitations,
            review_state="changes_requested",
            review_note=note,
            reviewed_by_email=getattr(user, "email", str(user)),
            reviewed_at=timezone.now().isoformat(),
            live_publish_confirmed=False,
        )
        draft.save(update_fields=["approval_status", "approved_by", "advantages_limitations", "updated_at"])
        return draft

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        draft = self.get_object()
        perm_err = self._require_role(request, str(draft.workspace_id), "admin", "approve drafts")
        if perm_err:
            return perm_err
        if draft.language == "ta" and not draft.script_validation_passed:
            return Response(
                {"detail": "Tamil script validation failed. Resolve script errors before approving."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        note = str(request.data.get("note") or "").strip()[:600]
        raw_confirm = request.data.get("confirm_live_publish", False)
        confirm_live = raw_confirm is True or str(raw_confirm).strip().lower() == "true"
        self._apply_approve_draft(draft, request.user, note=note, confirm_live_publish=confirm_live)
        AuditLog.objects.create(
            workspace=draft.workspace,
            actor=request.user,
            action="content.draft.approved",
            resource_type="ContentDraft",
            resource_id=str(draft.id),
            summary=f"Approved {draft.language.upper()} draft for scheduling.",
            metadata={"note": note, "confirm_live_publish": confirm_live} if (note or confirm_live) else {},
        )
        return Response(ContentDraftSerializer(draft).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        draft = self.get_object()
        perm_err = self._require_role(request, str(draft.workspace_id), "admin", "reject drafts")
        if perm_err:
            return perm_err
        note = str(request.data.get("note") or "").strip()[:600]
        if not note:
            return Response(
                {"detail": "Provide a rejection reason so the editor knows what to fix."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        self._apply_reject_draft(draft, request.user, note=note)
        AuditLog.objects.create(
            workspace=draft.workspace,
            actor=request.user,
            action="content.draft.rejected",
            resource_type="ContentDraft",
            resource_id=str(draft.id),
            summary=f"Rejected {draft.language.upper()} draft.",
            metadata={"note": note},
        )
        return Response(ContentDraftSerializer(draft).data)

    @action(detail=True, methods=["post"], url_path="request-changes")
    def request_changes(self, request, pk=None):
        draft = self.get_object()
        perm_err = self._require_role(request, str(draft.workspace_id), "admin", "request changes on drafts")
        if perm_err:
            return perm_err
        note = str(request.data.get("note") or "").strip()[:600]
        if not note:
            return Response(
                {"detail": "Provide requested changes feedback before returning this draft."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        self._apply_request_changes_draft(draft, request.user, note=note)
        AuditLog.objects.create(
            workspace=draft.workspace,
            actor=request.user,
            action="content.draft.changes_requested",
            resource_type="ContentDraft",
            resource_id=str(draft.id),
            summary=f"Requested changes on {draft.language.upper()} draft.",
            metadata={"note": note},
        )
        return Response(ContentDraftSerializer(draft).data)

    @action(detail=False, methods=["post"], url_path="bulk-review")
    def bulk_review(self, request):
        """Owner/admin bulk approve, reject, or request changes for workspace-scoped drafts."""
        workspace_id = str(request.data.get("workspace") or "").strip()
        if not workspace_id:
            return Response({"detail": "workspace is required."}, status=status.HTTP_400_BAD_REQUEST)
        perm_err = self._require_role(request, workspace_id, "admin", "bulk-review drafts")
        if perm_err:
            return perm_err

        action_name = str(request.data.get("action") or "").strip().lower()
        if action_name not in ("approve", "reject", "request_changes"):
            return Response(
                {"detail": "action must be one of approve, reject, request_changes."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_ids = request.data.get("draft_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            return Response(
                {"detail": "draft_ids must be a non-empty list."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        draft_ids = [str(did).strip() for did in raw_ids if str(did).strip()]
        if len(draft_ids) > 50:
            return Response(
                {"detail": "Select at most 50 drafts per bulk action."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        note = str(request.data.get("note") or "").strip()[:600]
        if action_name in ("reject", "request_changes") and not note:
            return Response(
                {"detail": "Provide review feedback note when rejecting or requesting changes."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_confirm = request.data.get("confirm_live_publish", False)
        confirm_live = raw_confirm is True or str(raw_confirm).strip().lower() == "true"

        drafts_by_id = {
            str(d.id): d
            for d in ContentDraft.objects.filter(workspace_id=workspace_id, id__in=draft_ids).select_related(
                "product", "workspace", "approved_by"
            )
        }
        updated: list[ContentDraft] = []
        errors: list[dict[str, str]] = []

        for did in draft_ids:
            draft = drafts_by_id.get(did)
            if not draft:
                errors.append({"draft_id": did, "error": "Draft not found in this workspace."})
                continue
            if action_name == "approve":
                if draft.language == "ta" and not draft.script_validation_passed:
                    errors.append({"draft_id": did, "error": "Tamil script validation failed."})
                    continue
                self._apply_approve_draft(
                    draft,
                    request.user,
                    note=note,
                    confirm_live_publish=confirm_live,
                )
            elif action_name == "reject":
                self._apply_reject_draft(draft, request.user, note=note)
            else:
                self._apply_request_changes_draft(draft, request.user, note=note)
            updated.append(draft)

        if not updated and errors:
            return Response(
                {
                    "ok": False,
                    "action": action_name,
                    "updated_count": 0,
                    "errors": errors,
                    "detail": errors[0]["error"],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        AuditLog.objects.create(
            workspace_id=workspace_id,
            actor=request.user,
            action=f"content.draft.bulk_{action_name}",
            resource_type="ContentDraft",
            resource_id=",".join(str(d.id) for d in updated[:10]),
            summary=f"Bulk {action_name} completed for {len(updated)} draft(s).",
            metadata={
                "action": action_name,
                "updated_ids": [str(d.id) for d in updated],
                "errors": errors,
                "confirm_live_publish": confirm_live,
            },
        )
        return Response(
            {
                "ok": True,
                "action": action_name,
                "updated_count": len(updated),
                "errors": errors,
                "drafts": ContentDraftSerializer(updated, many=True).data,
            }
        )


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
        from apps.automation.free_tier import check_free_tier_quota_for_generation

        ws, err = _resolve_studio_workspace(request, request.data.get("workspace"), min_role="editor")
        if err:
            return err

        quota_gate = check_free_tier_quota_for_generation(ws, resource_scope="render", record_alert=True)
        if not quota_gate["allowed"]:
            return Response(
                {
                    "detail": quota_gate["reason"],
                    "paused_by_free_quota": True,
                    "paused_resources": quota_gate["paused_resources"],
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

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

        from apps.media_pipeline.background_engine import (
            background_config_hash,
            normalize_background_config,
        )

        raw_bg = request.data.get("background_config")
        bg_config = normalize_background_config(raw_bg) if isinstance(raw_bg, dict) else None
        bg_hash = background_config_hash(bg_config) if bg_config else "default"

        dedupe_key = f"render_image:{ws.id}:{product.id}:{format_type}:{preset_key}:{language}:{bg_hash}"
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
            idempotency_key=build_bounded_idempotency_key("render_image", dedupe_key, nonce=uuid.uuid4().hex[:12]),
            payload={
                "dedupe_key": dedupe_key,
                "manual_render": True,
                "product_id": str(product.id),
                "product_title": product.title[:120],
                "draft_id": str(draft_id) if draft_id else None,
                "format_type": format_type,
                "preset_key": preset_key,
                "language": language,
                **({"background_config": bg_config} if bg_config else {}),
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
    """Create a VideoProject and queue a vertical 1080x1920 30 FPS H.264/AAC MP4 Reel job.

    Defaults to music-only tech showcase mode (zero TTS API calls, zero speech subtitles,
    beat-synchronized transitions, instrumental background music only).
    """

    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "editor"

    def post(self, request):
        from apps.automation.free_tier import check_free_tier_quota_for_generation, get_server_free_mode_policy

        ws, err = _resolve_studio_workspace(request, request.data.get("workspace"), min_role="editor")
        if err:
            return err

        policy = get_server_free_mode_policy()
        raw_paid_video = request.data.get("use_paid_ai_video", False)
        requested_engine = str(request.data.get("video_engine") or "ffmpeg").strip().lower()
        if (
            raw_paid_video is True
            or str(raw_paid_video).strip().lower() in ("true", "1", "yes")
            or requested_engine not in ("", "ffmpeg")
        ) and not policy["allow_paid_ai_video"]:
            return Response(
                {
                    "detail": (
                        "Paid AI video generation is disabled in Strict Free Mode (₹0 budget). "
                        "FFmpeg is enforced for all Reel animations."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        quota_gate = check_free_tier_quota_for_generation(ws, resource_scope="render", record_alert=True)
        if not quota_gate["allowed"]:
            return Response(
                {
                    "detail": quota_gate["reason"],
                    "paused_by_free_quota": True,
                    "paused_resources": quota_gate["paused_resources"],
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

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
        preset_key = str(request.data.get("preset_key", "electronics_spotlight"))
        if preset_key not in PRESET_PALETTES and preset_key not in UNIFIED_GRAPHIC_TEMPLATE_BY_ID:
            preset_key = "electronics_spotlight"

        # Music-only mode is ON by default
        raw_music_only = request.data.get("music_only", True)
        music_only = raw_music_only if isinstance(raw_music_only, bool) else str(raw_music_only).strip().lower() not in ("0", "false", "no")

        music_style = str(request.data.get("music_style") or "auto").strip().lower()
        if music_style != "auto" and music_style not in MUSIC_STYLES:
            return Response(
                {"detail": f"Unsupported music_style '{music_style}'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        requested_animation_style = str(request.data.get("animation_style") or "cinematic_zoom").strip().lower()
        animation_style = requested_animation_style
        if animation_style not in ANIMATION_STYLES:
            return Response(
                {"detail": f"Unsupported animation_style '{animation_style}'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            music_volume = float(request.data.get("music_volume", 0.75))
        except (TypeError, ValueError):
            music_volume = 0.75
        music_volume = round(max(0.05, min(1.0, music_volume)), 2)

        try:
            duration_target = int(request.data.get("duration_target_seconds", 20) or 20)
        except (TypeError, ValueError):
            duration_target = 20

        music_track_id = str(request.data.get("music_track_id") or "").strip() or None
        if music_track_id and not music_track_id.startswith("builtin:"):
            track_asset = MediaAsset.objects.filter(
                id=music_track_id,
                workspace=ws,
                asset_type=MediaAsset.AssetType.AUDIO,
            ).first()
            if not track_asset or (track_asset.codec_info or {}).get("kind") != "music_track":
                return Response(
                    {"detail": "Selected soundtrack was not found in this workspace."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if not bool((track_asset.codec_info or {}).get("commercial_use_allowed")):
                return Response(
                    {"detail": "Selected soundtrack does not have commercial-use rights confirmed."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        elif music_track_id and music_track_id not in BUILTIN_BY_ID:
            return Response({"detail": "Unknown built-in soundtrack ID."}, status=status.HTTP_400_BAD_REQUEST)

        default_voice = VideoProject.Voice.TA_VALLUVAR if language == "ta" else VideoProject.Voice.EN_NEERJA
        voice_name = str(request.data.get("voice_name") or default_voice)
        script = ""
        normalized = ""

        from apps.media_pipeline.background_engine import (
            background_config_hash,
            normalize_background_config,
        )
        from apps.media_pipeline.cinematic_storyboard import RENDERER_VERSION as CINEMATIC_RENDERER_VERSION
        from apps.media_pipeline.motion_engine import (
            motion_config_hash,
            normalize_motion_config,
            resolve_motion_style,
        )
        from apps.media_pipeline.templates_library import resolve_cinematic_template

        try:
            raw_graphic_id = str(request.data.get("graphic_template_id") or preset_key).strip()
            raw_tpl_id = str(request.data.get("template_id") or "").strip()
            graphic_template = resolve_graphic_to_video_template(
                preset_key=raw_graphic_id,
                template_id=raw_tpl_id or None,
            )
            resolved_template = resolve_cinematic_template(
                raw_tpl_id or str(graphic_template.get("cinematic_template_id") or preset_key).strip()
            )
            template_id = str(resolved_template["id"])
            graphic_template_id = str(graphic_template["id"])
            raw_bg = request.data.get("background_config")
            bg_config = normalize_background_config(raw_bg) if isinstance(raw_bg, dict) else None
            bg_hash = background_config_hash(bg_config) if bg_config else "default"

            raw_motion = request.data.get("motion_config")
            motion_config = normalize_motion_config(raw_motion) if isinstance(raw_motion, dict) else None
            if motion_config and motion_config.get("style"):
                animation_style = str(motion_config["style"])
            elif motion_config and motion_config.get("mode") == "auto":
                animation_style = str(
                    resolve_motion_style(graphic_template.get("default_animation") or animation_style)["id"]
                )
            else:
                animation_style = str(resolve_motion_style(animation_style)["id"])
            motion_hash = motion_config_hash(motion_config) if motion_config else "default"
        except (TypeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        raw_force = request.data.get("force_rerender", False)
        force_rerender = (
            raw_force
            if isinstance(raw_force, bool)
            else str(raw_force).strip().lower() in ("1", "true", "yes")
        )

        if music_only:
            duration_target = max(15, min(duration_target, 25))
            dedupe_key = (
                f"render_video:{ws.id}:{product.id}:music:{language}:"
                f"{CINEMATIC_RENDERER_VERSION}:{template_id}:{graphic_template_id}:{bg_hash}:{motion_hash}:"
                f"{music_style}:{music_track_id or 'auto'}:{animation_style}:{duration_target}:{preset_key}"
            )
        else:
            duration_target = max(10, min(duration_target, 90))
            script = str(request.data.get("narration_script", "")).strip()
            if not script:
                return Response(
                    {"detail": "narration_script is required when music_only=false."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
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
            dedupe_key = f"render_video:{ws.id}:{product.id}:{language}:{voice_name}"

        draft_obj = None
        draft_id = request.data.get("draft")
        if draft_id:
            draft_obj = ContentDraft.objects.filter(id=draft_id, workspace=ws).first()
            if not draft_obj:
                return Response({"detail": "Draft not found in workspace."}, status=status.HTTP_404_NOT_FOUND)

        ugc_raw = request.data.get("ugc_spec")
        try:
            ugc_prompt_spec = (
                build_ugc_video_prompt(
                    product,
                    outfit_style=ugc_raw.get("outfit_style"),
                    room_setting=ugc_raw.get("room_setting"),
                    product_name=ugc_raw.get("product_name"),
                    product_action=ugc_raw.get("product_action"),
                )
                if isinstance(ugc_raw, dict)
                else None
            )
        except (TypeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        music_mood = str(request.data.get("music_mood") or "").strip() or None
        animation_intensity = str(request.data.get("animation_intensity") or "balanced").strip()
        brand_primary_color = str(request.data.get("brand_primary_color") or "").strip() or None
        scene_overrides = (
            request.data.get("scene_overrides")
            if isinstance(request.data.get("scene_overrides"), dict)
            else None
        )
        renderer_version = CINEMATIC_RENDERER_VERSION if music_only else "legacy_narrated_v1"

        reused_orphan = False
        duplicate_job = None
        project = None
        job = None

        try:
            with transaction.atomic():
                if not force_rerender:
                    existing = find_duplicate_active_render_job(
                        ws, AutomationJob.JobType.RENDER_VIDEO, dedupe_key
                    )
                    if existing:
                        duplicate_job = existing
                    else:
                        referenced_project_ids, _ = _collect_video_project_job_refs(ws)
                        pending_candidates = VideoProject.objects.filter(
                            workspace=ws,
                            product=product,
                            render_status=VideoProject.RenderStatus.PENDING,
                        ).order_by("-created_at")
                        for cand in pending_candidates:
                            if str(cand.id) not in referenced_project_ids:
                                project = cand
                                reused_orphan = True
                                project.draft = draft_obj
                                project.language = language
                                project.voice_name = voice_name
                                project.narration_script = script
                                project.normalized_script = normalized
                                project.duration_target_seconds = duration_target
                                project.error_reason = ""
                                project.save(
                                    update_fields=[
                                        "draft",
                                        "language",
                                        "voice_name",
                                        "narration_script",
                                        "normalized_script",
                                        "duration_target_seconds",
                                        "error_reason",
                                        "updated_at",
                                    ]
                                )
                                break

                if duplicate_job is None:
                    if project is None:
                        project = VideoProject.objects.create(
                            workspace=ws,
                            product=product,
                            draft=draft_obj,
                            language=language,
                            voice_name=voice_name,
                            narration_script=script,
                            normalized_script=normalized,
                            duration_target_seconds=duration_target,
                            render_status=VideoProject.RenderStatus.PENDING,
                        )

                    idempotency_key = build_bounded_idempotency_key(
                        "render_video",
                        dedupe_key,
                        nonce=uuid.uuid4().hex[:12],
                    )
                    job, _ = enqueue_job(
                        ws,
                        AutomationJob.JobType.RENDER_VIDEO,
                        idempotency_key=idempotency_key,
                        payload={
                            "dedupe_key": dedupe_key,
                            "manual_render": True,
                            "force_rerender": force_rerender,
                            "reused_orphan_project": reused_orphan,
                            "music_only": music_only,
                            "music_style": music_style,
                            "music_mood": music_mood,
                            "music_track_id": music_track_id,
                            "animation_style": animation_style,
                            "requested_animation_style": requested_animation_style,
                            "animation_intensity": animation_intensity,
                            "template_id": template_id,
                            "graphic_template_id": graphic_template_id,
                            "layered_composition": bool(music_only),
                            "renderer_version": renderer_version,
                            "brand_primary_color": brand_primary_color,
                            "scene_overrides": scene_overrides,
                            **({"background_config": bg_config} if bg_config else {}),
                            **({"motion_config": motion_config} if motion_config else {}),
                            "music_volume": music_volume,
                            "duration_target_seconds": duration_target,
                            "preset_key": preset_key,
                            "product_id": str(product.id),
                            "product_title": product.title[:120],
                            "project_id": str(project.id),
                            "draft_id": str(draft_obj.id) if draft_obj else None,
                            "language": language,
                            "voice_name": voice_name,
                            "stage": "queued",
                            "progress_pct": 0,
                            "has_authorized_media": has_rights,
                            **({"ugc_prompt_spec": ugc_prompt_spec} if ugc_prompt_spec else {}),
                        },
                    )
        except Exception as exc:
            logger.exception(
                "studio.render_reel.enqueue_failed workspace=%s product=%s error=%s",
                ws.id,
                product.id,
                exc,
            )
            return Response(
                {
                    "detail": (
                        f"Unable to queue Reel render job: {sanitize_error_message(str(exc))}. "
                        "No pending video project was left orphaned."
                    )
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        if duplicate_job is not None:
            return Response(
                {
                    "duplicate": True,
                    "job": AutomationJobSerializer(duplicate_job).data,
                    "project_id": (duplicate_job.payload or {}).get("project_id"),
                    "template_id": template_id,
                    "renderer_version": renderer_version,
                    "dispatch_status": "already_queued",
                    "message": "An identical Reel render job is already queued or running.",
                },
                status=status.HTTP_200_OK,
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
                "reused_orphan_project": reused_orphan,
                "project": VideoProjectSerializer(project).data,
                "job": AutomationJobSerializer(job).data,
                "music_only": music_only,
                "template_id": template_id,
                "graphic_template_id": graphic_template_id,
                "renderer_version": renderer_version,
                "dispatch_status": "dispatched" if ok else "queued_for_scheduler",
                "dispatch_note": dispatch_note,
                "text_only_expected": not has_rights,
            },
            status=status.HTTP_201_CREATED,
        )


class StudioRecoverPendingReelsView(APIView):
    """Safely recover orphaned pending VideoProject rows without duplicating render_video jobs."""

    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "editor"

    def post(self, request):
        from apps.automation.free_tier import check_free_tier_quota_for_generation
        from apps.media_pipeline.cinematic_storyboard import RENDERER_VERSION as CINEMATIC_RENDERER_VERSION

        ws, err = _resolve_studio_workspace(request, request.data.get("workspace"), min_role="editor")
        if err:
            return err

        product_filter = str(request.data.get("product") or request.data.get("product_id") or "").strip() or None
        project_filter = str(request.data.get("project") or request.data.get("project_id") or "").strip() or None

        pending_qs = (
            VideoProject.objects.filter(
                workspace=ws,
                render_status=VideoProject.RenderStatus.PENDING,
            )
            .select_related("product", "draft")
            .prefetch_related("product__media_items")
            .order_by("-created_at")
        )
        if product_filter:
            pending_qs = pending_qs.filter(product_id=product_filter)
        if project_filter:
            pending_qs = pending_qs.filter(id=project_filter)

        pending_projects = list(pending_qs)
        referenced_project_ids, active_job_by_product = _collect_video_project_job_refs(ws)

        skipped_with_active_job: list[dict] = []
        orphans_by_product: dict[str, list[VideoProject]] = {}

        for proj in pending_projects:
            pid_str = str(proj.id)
            if pid_str in referenced_project_ids:
                skipped_with_active_job.append(
                    {
                        "project_id": pid_str,
                        "product_id": str(proj.product_id),
                        "reason": "already_has_render_job",
                    }
                )
                continue
            orphans_by_product.setdefault(str(proj.product_id), []).append(proj)

        recovered_jobs: list[dict] = []
        recovered_projects: list[dict] = []
        blocked: list[dict] = []
        duplicate_orphans_marked = 0
        dispatch_targets: list[tuple[str, str]] = []

        if orphans_by_product:
            quota_gate = check_free_tier_quota_for_generation(ws, resource_scope="render", record_alert=False)
            if not quota_gate["allowed"]:
                return Response(
                    {
                        "detail": quota_gate["reason"],
                        "paused_by_free_quota": True,
                        "paused_resources": quota_gate["paused_resources"],
                        "recovered_count": 0,
                        "skipped_with_active_job": len(skipped_with_active_job),
                        "duplicate_orphans_marked": 0,
                    },
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )

        for prod_id, orphan_group in orphans_by_product.items():
            canonical = orphan_group[0]
            older_duplicates = orphan_group[1:] if not project_filter else []
            product = canonical.product
            has_rights = any(m.can_use_in_render for m in product.media_items.all())

            if prod_id in active_job_by_product:
                active_job = active_job_by_product[prod_id]
                skipped_with_active_job.append(
                    {
                        "project_id": str(canonical.id),
                        "product_id": prod_id,
                        "active_job_id": str(active_job.id),
                        "reason": "product_already_has_active_render_job",
                    }
                )
                continue

            if not has_rights and ws.block_render_without_media_rights:
                blocked.append(
                    {
                        "project_id": str(canonical.id),
                        "product_id": prod_id,
                        "product_title": product.title[:120],
                        "reason": "Workspace policy blocks rendering without authorized product media.",
                    }
                )
                continue

            music_only = not bool((canonical.narration_script or "").strip())
            duration_target = (
                max(15, min(int(canonical.duration_target_seconds or 20), 25))
                if music_only
                else max(10, min(int(canonical.duration_target_seconds or 28), 90))
            )
            preset_key = "cinematic_tech"
            graphic_template_id = "cinematic_tech"
            template_id = "cinematic_tech_reveal"
            renderer_version = CINEMATIC_RENDERER_VERSION if music_only else "legacy_narrated_v1"
            dedupe_key = (
                f"render_video:{ws.id}:{prod_id}:music:{canonical.language}:"
                f"{renderer_version}:{template_id}:{graphic_template_id}:default:default:auto:auto:cinematic_zoom:{duration_target}:{preset_key}"
                if music_only
                else f"render_video:{ws.id}:{prod_id}:{canonical.language}:{canonical.voice_name}"
            )
            idempotency_key = build_bounded_idempotency_key(
                "render_video",
                dedupe_key,
                nonce=f"recover-{str(canonical.id)[:8]}",
            )

            with transaction.atomic():
                job, created = enqueue_job(
                    ws,
                    AutomationJob.JobType.RENDER_VIDEO,
                    idempotency_key=idempotency_key,
                    payload={
                        "dedupe_key": dedupe_key,
                        "manual_render": True,
                        "recovered_orphan": True,
                        "superseded_orphan_project_ids": [str(p.id) for p in older_duplicates],
                        "music_only": music_only,
                        "music_style": "auto",
                        "music_track_id": None,
                        "animation_style": "cinematic_zoom",
                        "template_id": template_id,
                        "graphic_template_id": graphic_template_id,
                        "layered_composition": bool(music_only),
                        "renderer_version": renderer_version,
                        "music_volume": 0.75,
                        "duration_target_seconds": duration_target,
                        "preset_key": preset_key,
                        "product_id": prod_id,
                        "product_title": product.title[:120],
                        "project_id": str(canonical.id),
                        "draft_id": str(canonical.draft_id) if canonical.draft_id else None,
                        "language": canonical.language,
                        "voice_name": canonical.voice_name,
                        "stage": "queued",
                        "progress_pct": 0,
                        "has_authorized_media": has_rights,
                    },
                )
                if older_duplicates:
                    reason = f"Superseded duplicate orphaned pending project; recovered via {canonical.id}."
                    for dup in older_duplicates:
                        dup.render_status = VideoProject.RenderStatus.FAILED
                        dup.error_reason = reason[:400]
                        dup.save(update_fields=["render_status", "error_reason", "updated_at"])
                        duplicate_orphans_marked += 1

                if created:
                    active_job_by_product[prod_id] = job
                    dispatch_targets.append((str(canonical.id), str(job.id)))

                AuditLog.objects.create(
                    workspace=ws,
                    actor=request.user,
                    action="studio.recover_pending_reels",
                    resource_type="VideoProject",
                    resource_id=str(canonical.id),
                    summary=(
                        f"Recovered orphaned pending Reel project for '{product.title[:60]}' "
                        f"and marked {len(older_duplicates)} duplicate orphan(s) superseded."
                    ),
                    metadata={
                        "job_id": str(job.id),
                        "job_created": created,
                        "superseded_project_ids": [str(p.id) for p in older_duplicates],
                    },
                )

            recovered_jobs.append(AutomationJobSerializer(job).data)
            recovered_projects.append(VideoProjectSerializer(canonical).data)

        dispatch_results: dict[str, str] = {}
        for proj_id, job_id in dispatch_targets:
            ok, dispatch_note = dispatch_github_workflow(
                "video-render.yml",
                {"project_id": proj_id, "job_id": job_id},
            )
            if ok:
                mark_job_dispatched(job_id, dispatcher="studio-recover")
                dispatch_results[job_id] = "dispatched"
            else:
                dispatch_results[job_id] = dispatch_note or "queued_for_scheduler"

        return Response(
            {
                "recovered_count": len(recovered_jobs),
                "skipped_with_active_job": len(skipped_with_active_job),
                "skipped_details": skipped_with_active_job,
                "duplicate_orphans_marked": duplicate_orphans_marked,
                "blocked_count": len(blocked),
                "blocked": blocked,
                "recovered_jobs": recovered_jobs,
                "projects": recovered_projects,
                "dispatch_results": dispatch_results,
            },
            status=status.HTTP_200_OK,
        )


class StudioUgcPromptView(APIView):
    """Compile a verified 9:16 20s 30 FPS UGC Showcase prompt grounded in authorized ProductMedia."""

    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def post(self, request):
        ws, err = _resolve_studio_workspace(request, request.data.get("workspace"), min_role="viewer")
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

        compiled = build_ugc_video_prompt(
            product,
            outfit_style=request.data.get("outfit_style"),
            room_setting=request.data.get("room_setting"),
            product_name=request.data.get("product_name"),
            product_action=request.data.get("product_action"),
        )
        return Response(compiled)


class MusicTrackListView(APIView):
    """List built-in original instrumental tracks + workspace commercial-use soundtracks."""

    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get(self, request):
        ws_id = request.query_params.get("workspace")
        ws, err = _resolve_studio_workspace(request, ws_id, min_role="viewer")
        if err:
            return err

        uploaded_assets = MediaAsset.objects.filter(
            workspace=ws,
            asset_type=MediaAsset.AssetType.AUDIO,
        ).order_by("-created_at")

        uploaded_tracks = []
        for asset in uploaded_assets:
            ci = asset.codec_info or {}
            if ci.get("kind") != "music_track":
                continue
            uploaded_tracks.append(
                {
                    "id": str(asset.id),
                    "title": ci.get("title") or "Workspace Soundtrack",
                    "style": ci.get("style") or "upbeat_tech",
                    "style_label": MUSIC_STYLES.get(ci.get("style") or "", {}).get("label", "Custom"),
                    "bpm": ci.get("bpm") or 112,
                    "source": "uploaded_licensed",
                    "storage_url": asset.storage_url,
                    "duration_seconds": asset.duration_seconds,
                    "license_type": ci.get("license_type") or "",
                    "rights_source": ci.get("rights_source") or "",
                    "permission_evidence": ci.get("permission_evidence") or "",
                    "commercial_use_allowed": bool(ci.get("commercial_use_allowed")),
                    "created_at": asset.created_at.isoformat(),
                }
            )

        return Response(
            {
                "styles": list_music_styles(),
                "music_moods": list_video_music_moods(),
                "cinematic_templates": list_cinematic_templates(),
                "graphic_video_templates": list_graphic_video_templates(),
                "animation_styles": [
                    {"key": k, "label": v["label"], "description": v["description"]}
                    for k, v in ANIMATION_STYLES.items()
                ],
                "builtin_tracks": list_builtin_tracks(),
                "uploaded_tracks": uploaded_tracks,
            }
        )


class MusicTrackUploadView(APIView):
    """Upload a commercially licensed instrumental soundtrack to Cloudinary (no YT/IG scraping)."""

    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "editor"

    MAX_AUDIO_BYTES = 15 * 1024 * 1024
    ALLOWED_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".ogg"}
    ALLOWED_MIME_TYPES = {
        "audio/mpeg",
        "audio/mp3",
        "audio/wav",
        "audio/x-wav",
        "audio/mp4",
        "audio/aac",
        "audio/x-m4a",
        "audio/ogg",
    }

    def post(self, request):
        import os
        import tempfile
        from pathlib import Path
        from apps.accounts.models import AuditLog
        from apps.core.security import sanitize_error_message
        from apps.media_pipeline.cloudinary_storage import upload_media_asset

        ws, err = _resolve_studio_workspace(request, request.data.get("workspace"), min_role="editor")
        if err:
            return err

        upload = request.FILES.get("file")
        if not upload:
            return Response({"detail": "Audio file is required."}, status=status.HTTP_400_BAD_REQUEST)
        if upload.size <= 0 or upload.size > self.MAX_AUDIO_BYTES:
            return Response(
                {"detail": "Audio file must be between 1 byte and 15 MB."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        ext = Path(upload.name or "").suffix.lower()
        if ext not in self.ALLOWED_EXTENSIONS:
            return Response(
                {"detail": "Only MP3, WAV, M4A, AAC, and OGG instrumental files are permitted."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        content_type = (getattr(upload, "content_type", "") or "").lower().split(";", 1)[0].strip()
        if content_type and content_type not in self.ALLOWED_MIME_TYPES:
            return Response(
                {"detail": "Unsupported audio MIME type. Use MP3, WAV, M4A, AAC, or OGG."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        title = str(request.data.get("title") or "").strip()[:120]
        if not title:
            return Response({"detail": "Soundtrack title is required."}, status=status.HTTP_400_BAD_REQUEST)

        style = str(request.data.get("style") or "upbeat_tech").strip().lower()
        if style not in MUSIC_STYLES:
            return Response({"detail": f"Unsupported music style '{style}'."}, status=status.HTTP_400_BAD_REQUEST)

        commercial_ok = str(request.data.get("commercial_use_allowed", "")).strip().lower() in ("1", "true", "yes")
        if not commercial_ok:
            return Response(
                {"detail": "You must confirm commercial-use rights before uploading a soundtrack."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        license_type = str(request.data.get("license_type") or "").strip()[:160]
        rights_source = str(request.data.get("rights_source") or "").strip()[:240]
        permission_evidence = str(request.data.get("permission_evidence") or "").strip()[:400]
        if not (license_type or rights_source or permission_evidence):
            return Response(
                {"detail": "Provide license_type, rights_source, or permission_evidence for soundtrack rights."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            bpm = max(60, min(180, int(request.data.get("bpm") or MUSIC_STYLES[style]["default_bpm"])))
        except (TypeError, ValueError):
            bpm = int(MUSIC_STYLES[style]["default_bpm"])

        tmp_path: str | None = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix="affiliatepilot_music_", suffix=ext)
            with os.fdopen(fd, "wb") as out_f:
                for chunk in upload.chunks():
                    out_f.write(chunk)

            folder = f"affiliatepilot/{ws.slug}/music"
            # Cloudinary stores audio uploads under resource_type="video"
            cloud_res = upload_media_asset(tmp_path, resource_type="video", folder=folder)
        except RuntimeError as exc:
            return Response(
                {"detail": sanitize_error_message(str(exc))},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except Exception as exc:
            return Response(
                {"detail": sanitize_error_message(f"Audio upload failed: {exc}")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

        asset = MediaAsset.objects.create(
            workspace=ws,
            product=None,
            asset_type=MediaAsset.AssetType.AUDIO,
            storage_url=cloud_res["secure_url"],
            cloudinary_public_id=cloud_res["public_id"],
            codec_info={
                "kind": "music_track",
                "title": title,
                "style": style,
                "bpm": bpm,
                "format": cloud_res.get("format") or ext.lstrip("."),
                "bytes": cloud_res.get("bytes"),
                "license_type": license_type,
                "rights_source": rights_source,
                "permission_evidence": permission_evidence,
                "commercial_use_allowed": True,
                "uploaded_by": str(request.user.id),
            },
            used_text_only_fallback=False,
            verified_by_ffprobe=False,
        )
        AuditLog.objects.create(
            workspace=ws,
            actor=request.user,
            action="music.track.uploaded",
            resource_type="MediaAsset",
            resource_id=str(asset.id),
            summary=f"Uploaded commercial-use soundtrack '{title[:60]}' ({style}).",
        )
        return Response(
            {
                "id": str(asset.id),
                "title": title,
                "style": style,
                "style_label": MUSIC_STYLES[style]["label"],
                "bpm": bpm,
                "source": "uploaded_licensed",
                "storage_url": asset.storage_url,
                "license_type": license_type,
                "rights_source": rights_source,
                "permission_evidence": permission_evidence,
                "commercial_use_allowed": True,
                "created_at": asset.created_at.isoformat(),
            },
            status=status.HTTP_201_CREATED,
        )


class MusicTrackDeleteView(APIView):
    """Delete a workspace-uploaded soundtrack (isolated to active workspace & editor+ role)."""

    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "editor"

    def delete(self, request, pk: str):
        asset = MediaAsset.objects.filter(
            id=pk,
            asset_type=MediaAsset.AssetType.AUDIO,
            workspace__memberships__user=request.user,
            workspace__memberships__is_active=True,
        ).first()
        if not asset or (asset.codec_info or {}).get("kind") != "music_track":
            return Response({"detail": "Soundtrack not found."}, status=status.HTTP_404_NOT_FOUND)
        role = get_workspace_role(request.user, str(asset.workspace_id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            return Response({"detail": "Requires editor permission."}, status=status.HTTP_403_FORBIDDEN)
        asset.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class StudioSchedulePostView(APIView):
    """Schedule approved content safely in DRY_RUN mode enforcing daily quotas, workspace isolation, and job queueing."""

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
            if draft.product_id != product.id:
                return Response(
                    {"detail": "Selected draft does not match the selected product."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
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

        channel = str(request.data.get("channel", "instagram")).strip().lower()
        if channel not in ALLOWED_PUBLISH_CHANNELS:
            return Response(
                {"detail": f"Unsupported publishing channel '{channel}'. Use 'instagram' or 'facebook_page'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        content_kind = str(request.data.get("content_kind", "image")).strip().lower()
        if content_kind not in ("image", "reel"):
            return Response(
                {"detail": "content_kind must be 'image' or 'reel'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        media_asset = None
        media_asset_id = request.data.get("media_asset")
        if media_asset_id:
            media_asset = MediaAsset.objects.filter(id=media_asset_id, workspace=ws).first()
            if not media_asset:
                return Response({"detail": "Media asset not found in workspace."}, status=status.HTTP_404_NOT_FOUND)
            if media_asset.product_id and media_asset.product_id != product.id:
                return Response(
                    {"detail": "Media asset belongs to a different product."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if content_kind == "reel" and media_asset.asset_type != MediaAsset.AssetType.VIDEO:
                return Response(
                    {"detail": "Vertical Reel scheduling requires a completed video (MP4) media asset."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if content_kind == "image" and media_asset.asset_type != MediaAsset.AssetType.IMAGE:
                return Response(
                    {"detail": "Promotional image scheduling requires a completed image (PNG) media asset."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        raw_dt = str(request.data.get("scheduled_for", "")).strip()
        if not raw_dt:
            return Response({"detail": "scheduled_for date and time (IST) are required."}, status=status.HTTP_400_BAD_REQUEST)
        scheduled_for = parse_datetime(raw_dt)
        if not scheduled_for:
            return Response({"detail": "Invalid scheduled_for timestamp."}, status=status.HTTP_400_BAD_REQUEST)
        if timezone.is_naive(scheduled_for):
            scheduled_for = timezone.make_aware(scheduled_for, IST)

        allowed, count, limit = check_daily_quota(ws, content_kind, target_dt=scheduled_for)
        if not allowed:
            return Response(
                {"detail": f"Daily {content_kind} limit reached ({count}/{limit}) for that IST date."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        from apps.automation.queue import get_workspace_publishing_safeguards

        safeguards = get_workspace_publishing_safeguards(ws)
        raw_is_dry_run = request.data.get("is_dry_run", True)
        if isinstance(raw_is_dry_run, bool):
            requested_dry_run = raw_is_dry_run
        elif str(raw_is_dry_run).strip().lower() in ("false", "0", "no"):
            requested_dry_run = False
        else:
            requested_dry_run = True

        if requested_dry_run:
            is_dry_run = True
        else:
            role = get_workspace_role(request.user, str(ws.id))
            if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["admin"]:
                return Response(
                    {"detail": "Owner or admin role is required to schedule a live post."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            if not safeguards["live_publishing_allowed"]:
                return Response(
                    {
                        "detail": "Live scheduling is blocked by active publishing safeguards.",
                        "blockers": safeguards["blockers"],
                        "publishing_safeguards": safeguards,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            raw_confirm = request.data.get("confirm_live_publish", False)
            confirmed_live = raw_confirm is True or str(raw_confirm).strip().lower() == "true"
            if not confirmed_live:
                return Response(
                    {
                        "detail": "Explicit confirmation (confirm_live_publish=true) is required to schedule live publishing.",
                        "requires_confirmation": True,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            is_dry_run = False

        prepare_after = scheduled_for - timedelta(minutes=ws.prep_lead_minutes or 35)
        idem_key = f"sched:{ws.id}:{product.id}:{content_kind}:{channel}:{scheduled_for.astimezone(IST).strftime('%Y%m%d%H%M')}"

        with transaction.atomic():
            existing_post = ScheduledPost.objects.filter(idempotency_key=idem_key).first()
            if existing_post and existing_post.is_dry_run and not is_dry_run:
                return Response(
                    {
                        "detail": (
                            "An existing DRY_RUN schedule already occupies this slot. "
                            "Existing dry-run jobs are never converted into live posts; choose a new time."
                        )
                    },
                    status=status.HTTP_409_CONFLICT,
                )

            post, created = ScheduledPost.objects.get_or_create(
                idempotency_key=idem_key,
                defaults={
                    "workspace": ws,
                    "product": product,
                    "draft": draft,
                    "media_asset": media_asset,
                    "channel": channel,
                    "content_kind": content_kind,
                    "scheduled_for": scheduled_for,
                    "prepare_after": prepare_after,
                    "status": ScheduledPost.Status.READY if media_asset else ScheduledPost.Status.PLANNED,
                    "is_dry_run": is_dry_run,
                },
            )
            job_type = (
                AutomationJob.JobType.PUBLISH_POST
                if media_asset
                else AutomationJob.JobType.PREPARE_PUBLISHING
            )
            job_scheduled_for = scheduled_for if media_asset else prepare_after
            job, _ = enqueue_job(
                ws,
                job_type,
                idempotency_key=f"{job_type}:{post.id}",
                scheduled_for=job_scheduled_for,
                payload={
                    "scheduled_post_id": str(post.id),
                    "product_id": str(product.id),
                    "product_title": product.title[:120],
                    "draft_id": str(draft.id) if draft else None,
                    "media_asset_id": str(media_asset.id) if media_asset else None,
                    "output_url": media_asset.storage_url if media_asset else None,
                    "channel": channel,
                    "content_kind": content_kind,
                    "is_dry_run": post.is_dry_run,
                    "live_confirmed_by": getattr(request.user, "email", str(request.user)) if not post.is_dry_run else None,
                    "scheduled_for_ist": scheduled_for.astimezone(IST).isoformat(),
                    "stage": "scheduled" if media_asset else "planned",
                    "progress_pct": 100 if media_asset else 25,
                },
            )
            if created:
                AuditLog.objects.create(
                    workspace=ws,
                    actor=request.user,
                    action="content.post.scheduled",
                    resource_type="ScheduledPost",
                    resource_id=str(post.id),
                    summary=(
                        f"Scheduled {content_kind} for {channel} at "
                        f"{scheduled_for.astimezone(IST).strftime('%Y-%m-%d %H:%M IST')} "
                        f"(dry_run={post.is_dry_run})."
                    ),
                    metadata={"automation_job_id": str(job.id), "job_type": job_type},
                )

        return Response(
            {
                "duplicate": not created,
                "scheduled_post": ScheduledPostSerializer(post).data,
                "automation_job": AutomationJobSerializer(job).data,
                "is_dry_run": post.is_dry_run,
                "publishing_safeguards": safeguards,
            },
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class BackgroundPresetListView(APIView):
    """Read-only catalog of the 12 Dynamic Cinematic Background Engine presets & controls."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from apps.media_pipeline.background_engine import (
            BACKGROUND_MODES,
            SPOTLIGHT_POSITIONS,
            list_background_presets,
        )

        return Response(
            {
                "presets": list_background_presets(),
                "modes": list(BACKGROUND_MODES),
                "spotlight_positions": list(SPOTLIGHT_POSITIONS),
            },
            status=status.HTTP_200_OK,
        )


class MotionStyleListView(APIView):
    """Read-only catalog of the 12 Premium Product Motion V3 animation styles & modes."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from apps.media_pipeline.motion_engine import (
            MOTION_MODES,
            MOTION_RENDERER_VERSION,
            list_motion_styles,
        )

        return Response(
            {
                "renderer_version": MOTION_RENDERER_VERSION,
                "styles": list_motion_styles(),
                "modes": list(MOTION_MODES),
            },
            status=status.HTTP_200_OK,
        )


