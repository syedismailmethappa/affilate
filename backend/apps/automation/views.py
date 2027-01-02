from datetime import timedelta
import json
import logging
import uuid
from django.conf import settings
from django.utils import timezone
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import IsWorkerOrAdmin, IsWorkspaceMember
from apps.core.security import sanitize_error_message
from .models import AutomationJob, PublishedPost, PublishingSlot, ScheduledPost
from .publisher import execute_due_publishing_jobs, run_manual_dry_run_for_scheduled_post

logger = logging.getLogger(__name__)
from .queue import (
    claim_job_by_id,
    claim_next_job,
    collect_render_dispatch_plan,
    complete_job,
    dispatch_github_workflow,
    get_render_dispatch_candidates,
    heartbeat_job,
    mark_job_dispatched,
    record_job_failure,
    recover_stale_jobs,
    seed_default_schedule,
    sync_cancelled_jobs_for_post,
    sync_cancelled_post_for_job,
)
from .serializers import (
    AutomationJobSerializer,
    PublishedPostSerializer,
    PublishingSlotSerializer,
    ScheduledPostSerializer,
)


class PublishingSlotViewSet(viewsets.ModelViewSet):
    serializer_class = PublishingSlotSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        qs = PublishingSlot.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).distinct()
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        return qs.order_by("time_ist", "id")

    def _require_editor_role(self, workspace_id: str, action_label: str):
        from rest_framework.exceptions import PermissionDenied
        from apps.core.permissions import ROLE_RANK, get_workspace_role

        role = get_workspace_role(self.request.user, str(workspace_id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            raise PermissionDenied(f"Requires editor permission in this workspace to {action_label} IST slots.")

    def perform_create(self, serializer):
        ws = serializer.validated_data.get("workspace")
        self._require_editor_role(str(ws.id), "create")
        serializer.save()

    def perform_update(self, serializer):
        from rest_framework.exceptions import ValidationError

        instance = serializer.instance
        self._require_editor_role(str(instance.workspace_id), "update")
        target_ws = serializer.validated_data.get("workspace")
        if target_ws and target_ws.id != instance.workspace_id:
            raise ValidationError({"workspace": "Cannot move a publishing slot to another workspace."})
        serializer.save(workspace=instance.workspace)

    def perform_destroy(self, instance):
        self._require_editor_role(str(instance.workspace_id), "delete")
        instance.delete()

    @action(detail=False, methods=["post"], url_path="seed-default")
    def seed_default(self, request):
        from apps.accounts.models import Workspace
        from apps.core.permissions import ROLE_RANK, get_workspace_role

        ws = Workspace.objects.filter(
            id=request.data.get("workspace"),
            memberships__user=request.user,
            memberships__is_active=True,
        ).first()
        if not ws:
            return Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
        role = get_workspace_role(request.user, str(ws.id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            return Response(
                {"detail": "Requires editor permission to reset default IST schedule slots."},
                status=status.HTTP_403_FORBIDDEN,
            )
        raw_sync = request.data.get("sync_defaults", False)
        sync_defaults = raw_sync is True or str(raw_sync).strip().lower() == "true"
        slots = seed_default_schedule(ws, sync_defaults=sync_defaults)
        return Response(PublishingSlotSerializer(slots, many=True).data)


class AutomationJobViewSet(viewsets.ModelViewSet):
    serializer_class = AutomationJobSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        qs = AutomationJob.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).distinct()
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        job_type = self.request.query_params.get("job_type")
        if job_type:
            qs = qs.filter(job_type=job_type)
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        return qs.order_by("-created_at")

    def _require_editor(self, request, workspace_id: str, action_label: str):
        from apps.core.permissions import ROLE_RANK, get_workspace_role

        role = get_workspace_role(request.user, workspace_id)
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            return Response(
                {"detail": f"Editor, admin, or owner role is required to {action_label} jobs."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        job = self.get_object()
        perm_err = self._require_editor(request, str(job.workspace_id), "cancel")
        if perm_err:
            return perm_err
        if job.status == AutomationJob.Status.COMPLETED:
            return Response(
                {"detail": "Completed jobs cannot be cancelled."},
                status=status.HTTP_409_CONFLICT,
            )
        from django.db import transaction

        with transaction.atomic():
            job.status = AutomationJob.Status.CANCELLED
            job.lease_expires_at = None
            job.worker_id = ""
            job.save(update_fields=["status", "lease_expires_at", "worker_id", "updated_at"])
            sync_cancelled_post_for_job(job, reason="Cancelled: automation job cancelled.")
        return Response(AutomationJobSerializer(job).data)

    @action(detail=True, methods=["post"])
    def retry(self, request, pk=None):
        job = self.get_object()
        perm_err = self._require_editor(request, str(job.workspace_id), "retry")
        if perm_err:
            return perm_err
        if job.requires_reconciliation:
            return Response(
                {"detail": "Job requires manual reconciliation before retrying publication."},
                status=status.HTTP_409_CONFLICT,
            )
        if job.status in (AutomationJob.Status.RUNNING, AutomationJob.Status.COMPLETED):
            return Response(
                {"detail": f"Cannot retry a job in '{job.status}' status."},
                status=status.HTTP_409_CONFLICT,
            )
        payload = dict(job.payload or {})
        payload["stage"] = "queued"
        payload["progress_pct"] = 0
        payload.pop("dispatched_at", None)
        payload.pop("last_dispatch_error", None)
        if job.job_type in (AutomationJob.JobType.RENDER_IMAGE, AutomationJob.JobType.RENDER_VIDEO):
            payload["manual_render"] = True
        if job.job_type == AutomationJob.JobType.RENDER_VIDEO and payload.get("music_only", True):
            from apps.media_pipeline.cinematic_storyboard import RENDERER_VERSION as CINEMATIC_RENDERER_VERSION
            from apps.media_pipeline.templates_library import (
                resolve_cinematic_template,
                resolve_graphic_to_video_template,
            )

            resolved_graphic = resolve_graphic_to_video_template(
                preset_key=str(payload.get("graphic_template_id") or payload.get("preset_key") or "") or None,
                template_id=str(payload.get("template_id") or "") or None,
            )
            resolved_tpl = resolve_cinematic_template(
                str(payload.get("template_id") or resolved_graphic.get("cinematic_template_id") or payload.get("preset_key") or "cinematic_tech_reveal")
            )
            payload["layered_composition"] = True
            payload["renderer_version"] = CINEMATIC_RENDERER_VERSION
            payload["template_id"] = str(resolved_tpl["id"])
            payload["graphic_template_id"] = str(resolved_graphic["id"])

        job.status = AutomationJob.Status.QUEUED
        job.scheduled_for = timezone.now()
        job.worker_id = ""
        job.lease_expires_at = None
        job.error_class = ""
        job.failure_reason = ""
        job.payload = payload
        # Keep attempt history intact while guaranteeing a manual retry gets one more bounded attempt.
        if job.attempt_count >= job.max_retries:
            job.max_retries = job.attempt_count + 1
        job.save(
            update_fields=[
                "status",
                "scheduled_for",
                "worker_id",
                "lease_expires_at",
                "error_class",
                "failure_reason",
                "payload",
                "max_retries",
                "updated_at",
            ]
        )
        return Response(AutomationJobSerializer(job).data)

    @action(detail=True, methods=["post"])
    def reconcile(self, request, pk=None):
        from apps.accounts.models import AuditLog

        job = self.get_object()
        perm_err = self._require_editor(request, str(job.workspace_id), "reconcile")
        if perm_err:
            return perm_err
        if not job.requires_reconciliation:
            return Response(
                {"detail": "Job is not flagged for manual reconciliation."},
                status=status.HTTP_409_CONFLICT,
            )
        note = str(request.data.get("note", "")).strip()[:400]
        payload = dict(job.payload or {})
        payload["reconciled_at"] = timezone.now().isoformat()
        payload["reconciled_by"] = getattr(request.user, "email", str(request.user))
        if note:
            payload["reconciliation_note"] = note

        job.requires_reconciliation = False
        job.status = AutomationJob.Status.CANCELLED
        job.lease_expires_at = None
        job.worker_id = ""
        job.payload = payload
        job.save(
            update_fields=[
                "requires_reconciliation",
                "status",
                "lease_expires_at",
                "worker_id",
                "payload",
                "updated_at",
            ]
        )
        sync_cancelled_post_for_job(
            job,
            reason=f"Cancelled after manual reconciliation. {note}".strip(),
        )
        AuditLog.objects.create(
            workspace=job.workspace,
            actor=request.user,
            action="automation.job.reconciled",
            resource_type="AutomationJob",
            resource_id=str(job.id),
            summary=f"Manually reconciled {job.job_type} job without duplicate retry.",
            metadata={"note": note},
        )
        return Response(AutomationJobSerializer(job).data)


class ScheduledPostViewSet(viewsets.ModelViewSet):
    serializer_class = ScheduledPostSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        qs = (
            ScheduledPost.objects.filter(
                workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
            )
            .select_related("product", "draft", "media_asset")
            .distinct()
        )
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        return qs.order_by("scheduled_for")

    def _enforce_editor_and_draft_gate(self, serializer, existing=None):
        from rest_framework.exceptions import PermissionDenied, ValidationError
        from apps.content.models import ContentDraft
        from apps.core.permissions import ROLE_RANK, get_workspace_role
        from .queue import get_workspace_publishing_safeguards

        ws = serializer.validated_data.get("workspace") or (existing.workspace if existing else None)
        role = get_workspace_role(self.request.user, str(ws.id) if ws else None)
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            raise PermissionDenied("Requires editor permission in this workspace to manage scheduled posts.")

        draft = serializer.validated_data.get("draft") if "draft" in serializer.validated_data else (existing.draft if existing else None)
        if draft:
            if ws and draft.workspace_id != ws.id:
                raise ValidationError({"draft": "Draft does not belong to this workspace."})
            if draft.approval_status != ContentDraft.ApprovalStatus.APPROVED:
                raise ValidationError({"draft": "Only approved drafts can be scheduled."})

        requested_dry_run = serializer.validated_data.get(
            "is_dry_run", existing.is_dry_run if existing else True
        )
        # Never convert an existing dry-run ScheduledPost into a live post.
        if existing and existing.is_dry_run and requested_dry_run is False:
            raise ValidationError(
                {"is_dry_run": "Existing dry-run scheduled posts cannot be converted into live posts."}
            )

        if requested_dry_run is False:
            if ROLE_RANK.get(role, 0) < ROLE_RANK["admin"]:
                raise PermissionDenied("Owner or admin role is required to schedule live publishing.")
            safeguards = get_workspace_publishing_safeguards(ws) if ws else {"live_publishing_allowed": False, "blockers": ["Workspace missing."]}
            if not safeguards["live_publishing_allowed"]:
                raise ValidationError(
                    {
                        "is_dry_run": "Live publishing is blocked by active safeguards.",
                        "blockers": safeguards["blockers"],
                    }
                )
            if not existing:
                raw_confirm = self.request.data.get("confirm_live_publish", False)
                confirmed = raw_confirm is True or str(raw_confirm).strip().lower() == "true"
                if not confirmed:
                    raise ValidationError(
                        {"confirm_live_publish": "Explicit confirmation is required for live publishing."}
                    )
            return False

        return True

    def perform_create(self, serializer):
        effective_dry_run = self._enforce_editor_and_draft_gate(serializer)
        serializer.save(is_dry_run=effective_dry_run)

    def perform_update(self, serializer):
        effective_dry_run = self._enforce_editor_and_draft_gate(serializer, existing=serializer.instance)
        post = serializer.save(is_dry_run=effective_dry_run)
        if post.status == ScheduledPost.Status.SKIPPED:
            sync_cancelled_jobs_for_post(post, reason=post.skip_reason or "Cancelled: scheduled post skipped.")

    def perform_destroy(self, instance):
        from rest_framework.exceptions import PermissionDenied, ValidationError
        from apps.core.permissions import ROLE_RANK, get_workspace_role

        role = get_workspace_role(self.request.user, str(instance.workspace_id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            raise PermissionDenied("Requires editor permission in this workspace to delete scheduled posts.")
        if instance.status == ScheduledPost.Status.PUBLISHED or hasattr(instance, "publication"):
            raise ValidationError("Published posts cannot be deleted.")
        sync_cancelled_jobs_for_post(instance, reason="Cancelled: scheduled post deleted.")
        instance.delete()

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """Cancel a scheduled post and synchronize all linked publishing jobs."""
        from django.db import transaction
        from apps.accounts.models import AuditLog
        from apps.core.permissions import ROLE_RANK, get_workspace_role

        post = self.get_object()
        role = get_workspace_role(request.user, str(post.workspace_id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            return Response(
                {"detail": "Editor, admin, or owner role is required to cancel scheduled posts."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if post.status == ScheduledPost.Status.PUBLISHED or hasattr(post, "publication"):
            return Response(
                {"detail": "Published posts cannot be cancelled."},
                status=status.HTTP_409_CONFLICT,
            )
        if post.status == ScheduledPost.Status.RECONCILING:
            return Response(
                {"detail": "Posts requiring manual reconciliation must be reconciled in Jobs first."},
                status=status.HTTP_409_CONFLICT,
            )
        note = str(request.data.get("reason", "")).strip()[:240]
        reason = f"Cancelled by user: {note}" if note else "Cancelled by user."
        with transaction.atomic():
            post.status = ScheduledPost.Status.SKIPPED
            post.skip_reason = reason
            post.save(update_fields=["status", "skip_reason", "updated_at"])
            cancelled_jobs = sync_cancelled_jobs_for_post(post, reason=reason)
            AuditLog.objects.create(
                workspace=post.workspace,
                actor=request.user,
                action="automation.scheduled_post.cancelled",
                resource_type="ScheduledPost",
                resource_id=str(post.id),
                summary=f"Cancelled scheduled {post.content_kind} ({cancelled_jobs} linked job(s) cancelled).",
                metadata={"reason": reason, "cancelled_jobs": cancelled_jobs},
            )
        return Response(
            {
                "ok": True,
                "cancelled_jobs": cancelled_jobs,
                "scheduled_post": ScheduledPostSerializer(post).data,
            }
        )

    @action(detail=True, methods=["post"], url_path="dry-run")
    def dry_run(self, request, pk=None):
        """Explicit owner/admin manual DRY_RUN execution without unpausing automation."""
        from apps.core.permissions import ROLE_RANK, get_workspace_role

        post = self.get_object()
        role = get_workspace_role(request.user, str(post.workspace_id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["admin"]:
            return Response(
                {"detail": "Owner or admin role is required to run a manual dry-run publish."},
                status=status.HTTP_403_FORBIDDEN,
            )
        worker_id = f"manual-dry-run:{request.user.id}"[:120]
        result = run_manual_dry_run_for_scheduled_post(post, request.user, worker_id=worker_id)
        http_code = result.pop("status_code", status.HTTP_200_OK)
        post.refresh_from_db()
        return Response(
            {
                **result,
                "scheduled_post": ScheduledPostSerializer(post).data,
            },
            status=http_code,
        )


class PublishedPostViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = PublishedPostSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        qs = PublishedPost.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).select_related("product").distinct()
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        return qs.order_by("-published_at")


class WorkerTickView(APIView):
    """Protected endpoint invoked by Cloudflare Scheduler Worker or GitHub Actions."""

    permission_classes = [IsWorkerOrAdmin]

    @staticmethod
    def _safe_int(raw_value, default: int, min_val: int, max_val: int) -> int:
        try:
            parsed = int(raw_value) if raw_value not in (None, "") else default
        except (TypeError, ValueError):
            parsed = default
        return max(min_val, min(parsed, max_val))

    def _error_response(self, *, request_id: str, stage: str, exc: Exception, http_status: int = 500) -> Response:
        error_class = type(exc).__name__
        safe_detail = sanitize_error_message(str(exc), max_length=280)
        logger.exception(
            "worker_tick.failed request_id=%s stage=%s error_class=%s detail=%s",
            request_id,
            stage,
            error_class,
            safe_detail,
        )
        return Response(
            {
                "ok": False,
                "request_id": request_id,
                "failed_stage": stage,
                "error_code": error_class,
                "error_class": error_class,
                "detail": safe_detail or f"Scheduler tick failed at stage '{stage}'.",
            },
            status=http_status,
        )

    def post(self, request):
        from .campaign import run_due_daily_automation_ticks

        request_id = (
            str(request.headers.get("X-Request-Id") or "").strip()[:64]
            or uuid.uuid4().hex[:12]
        )
        stage = "init"
        stage_errors: list[dict[str, str]] = []

        try:
            data = request.data if isinstance(request.data, dict) else {}
            worker_id = str(data.get("worker_id", "cloudflare-cron"))[:120]
            auto_dispatch = bool(data.get("dispatch_render_jobs", True))
            execute_publishing = bool(data.get("execute_publishing_jobs", True))
            run_daily = bool(data.get("run_daily_automation", True))
            max_publishing = self._safe_int(data.get("max_publishing_jobs"), 5, 1, 20)
            max_dispatches = self._safe_int(data.get("max_render_dispatches"), 5, 1, 10)

            logger.info("worker_tick.started request_id=%s worker_id=%s", request_id, worker_id)

            stage = "recover_stale_jobs"
            recovered = recover_stale_jobs()

            stage = "daily_automation"
            daily_automation = (
                run_due_daily_automation_ticks(worker_id=worker_id)
                if run_daily
                else {"prepared_campaigns": [], "approval_reminders": [], "daily_reports": []}
            )

            stage = "execute_publishing_jobs"
            executed_publishing = (
                execute_due_publishing_jobs(worker_id=worker_id, max_jobs=max_publishing)
                if execute_publishing
                else []
            )

            stage = "claim_inline"
            claimed = claim_next_job(worker_id=worker_id) if data.get("claim_inline", False) else None

            stage = "collect_render_dispatch_plan"
            dispatch_plan = (
                collect_render_dispatch_plan(max_dispatches=max_dispatches)
                if auto_dispatch
                else {
                    "queued_render_jobs": 0,
                    "queued_organic_render_jobs": 0,
                    "candidates": [],
                    "skipped": [],
                    "superseded_jobs": [],
                }
            )
            candidates = dispatch_plan["candidates"]
            superseded_jobs = list(dispatch_plan.get("superseded_jobs") or [])
            dispatched: list[dict] = []
            deferred_candidates: list[dict] = []
            failed_dispatches: list[dict] = []

            stage = "dispatch_render_jobs"
            for cand in candidates:
                try:
                    ok, reason = dispatch_github_workflow(cand["workflow"], cand["inputs"])
                    if ok:
                        mark_job_dispatched(cand["job_id"], dispatcher=worker_id)
                        dispatched.append(
                            {
                                **cand,
                                "dispatch_status": "dispatched",
                                "dispatch_result": "dispatched",
                                "skip_reason": "",
                            }
                        )
                        if cand.get("mode") == "organic" and cand.get("organic_post_id"):
                            try:
                                from .organic_service import notify_organic_render_started

                                notify_organic_render_started(
                                    cand["workspace_id"],
                                    cand["organic_post_id"],
                                    cand["job_id"],
                                    cand["workflow"],
                                )
                            except Exception as notif_exc:
                                logger.exception(
                                    "worker_tick.organic_notify_failed request_id=%s job_id=%s error_class=%s",
                                    request_id,
                                    cand.get("job_id"),
                                    type(notif_exc).__name__,
                                )
                    else:
                        mark_job_dispatched(cand["job_id"], dispatcher=worker_id, error=reason)
                        safe_fail = sanitize_error_message(reason, max_length=240)
                        entry = {
                            **cand,
                            "reason": safe_fail,
                            "skip_reason": safe_fail,
                            "dispatch_status": "failed",
                            "dispatch_result": "failed",
                        }
                        deferred_candidates.append(entry)
                        failed_dispatches.append(entry)
                except Exception as cand_exc:
                    safe_cand_err = sanitize_error_message(str(cand_exc), max_length=240)
                    logger.exception(
                        "worker_tick.dispatch_candidate_failed request_id=%s job_id=%s error_class=%s detail=%s",
                        request_id,
                        cand.get("job_id"),
                        type(cand_exc).__name__,
                        safe_cand_err,
                    )
                    try:
                        mark_job_dispatched(cand["job_id"], dispatcher=worker_id, error=safe_cand_err)
                    except Exception:
                        pass
                    entry = {
                        **cand,
                        "error_class": type(cand_exc).__name__,
                        "reason": safe_cand_err,
                        "skip_reason": safe_cand_err,
                        "dispatch_status": "failed",
                        "dispatch_result": "failed",
                    }
                    deferred_candidates.append(entry)
                    failed_dispatches.append(entry)

            per_job_diagnostics: list[dict] = []
            for item in [*dispatched, *failed_dispatches, *dispatch_plan["skipped"], *superseded_jobs]:
                if not isinstance(item, dict):
                    continue
                per_job_diagnostics.append(
                    {
                        "job_id": str(item.get("job_id") or ""),
                        "job_type": str(item.get("job_type") or ""),
                        "mode": str(item.get("mode") or ""),
                        "organic_post_id": str(item.get("organic_post_id") or ""),
                        "renderer_version": str(item.get("renderer_version") or ""),
                        "generation_number": item.get("generation_number"),
                        "skip_reason": sanitize_error_message(
                            str(item.get("skip_reason") or item.get("reason") or ""),
                            max_length=160,
                        ),
                        "quota_used": item.get("quota_used"),
                        "quota_limit": item.get("quota_limit"),
                        "quota_scope": str(item.get("quota_scope") or ""),
                        "next_eligible_at": item.get("next_eligible_at"),
                        "dispatch_result": str(item.get("dispatch_result") or item.get("dispatch_status") or ""),
                    }
                )

            scheduler_diagnostics = {
                "request_id": request_id,
                "queued_render_jobs": dispatch_plan["queued_render_jobs"],
                "queued_organic_render_jobs": dispatch_plan["queued_organic_render_jobs"],
                "dispatch_attempts": len(candidates),
                "successful_dispatches": len(dispatched),
                "skipped_count": len(dispatch_plan["skipped"]),
                "skipped_jobs": dispatch_plan["skipped"],
                "superseded_count": len(superseded_jobs),
                "superseded_jobs": superseded_jobs,
                "failed_dispatches": len(failed_dispatches),
                "jobs": per_job_diagnostics,
                "github_dispatch_configured": bool(
                    (getattr(settings, "GITHUB_ACTIONS_TOKEN", "") or "").strip()
                    and (getattr(settings, "GITHUB_REPOSITORY", "") or "").strip()
                ),
                "stage_errors": stage_errors,
            }

            stage = "record_scheduler_heartbeat"
            heartbeat_info: dict = {}
            try:
                from .autopilot_v6 import record_scheduler_heartbeat

                heartbeat_summary = {
                    "recovered_stale_jobs": recovered,
                    "research_runs": len(daily_automation.get("discovery_v2_research") or []),
                    "autopilot_v6_recoveries": len(daily_automation.get("autopilot_v6_recovery") or []),
                    "prepared_campaigns": len(daily_automation.get("prepared_campaigns") or []),
                    "executed_publishing_jobs": len(executed_publishing),
                    "dispatched_render_jobs": len(dispatched),
                    "queued_organic_render_jobs": dispatch_plan["queued_organic_render_jobs"],
                }
                heartbeat_info = record_scheduler_heartbeat(worker_id=worker_id, summary=heartbeat_summary)
            except Exception as hb_exc:
                safe_hb_err = sanitize_error_message(str(hb_exc), max_length=200)
                logger.exception(
                    "worker_tick.heartbeat_failed request_id=%s error_class=%s detail=%s",
                    request_id,
                    type(hb_exc).__name__,
                    safe_hb_err,
                )
                stage_errors.append(
                    {
                        "stage": "record_scheduler_heartbeat",
                        "error_class": type(hb_exc).__name__,
                        "detail": safe_hb_err,
                    }
                )

            stage = "serialize_response"
            response_body = {
                "ok": True,
                "request_id": request_id,
                "recovered_stale_jobs": recovered,
                "daily_automation": daily_automation,
                "executed_publishing_jobs": executed_publishing,
                "claimed_job": AutomationJobSerializer(claimed).data if claimed else None,
                "dispatched_render_jobs": dispatched,
                "dispatch_candidates": deferred_candidates,
                "scheduler_diagnostics": scheduler_diagnostics,
                "scheduler_heartbeat": heartbeat_info,
            }
            # Validate strict JSON serializability before returning so UUID/datetime bugs
            # emit structured stage diagnostics instead of an opaque HTML 500.
            json.dumps(response_body)

            logger.info(
                "worker_tick.completed request_id=%s recovered=%s queued_organic=%s dispatched=%s failed_dispatches=%s",
                request_id,
                recovered,
                dispatch_plan["queued_organic_render_jobs"],
                len(dispatched),
                len(failed_dispatches),
            )
            return Response(response_body)
        except Exception as exc:
            return self._error_response(request_id=request_id, stage=stage, exc=exc)


class DailyCampaignStatusView(APIView):
    """Workspace-scoped Daily Campaign summary (Today & Tomorrow IST, safeguards, history, reports)."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from apps.accounts.models import Workspace
        from .campaign import get_daily_campaign_status

        ws_id = str(request.query_params.get("workspace") or "").strip()
        if not ws_id:
            return Response({"detail": "workspace query parameter is required."}, status=status.HTTP_400_BAD_REQUEST)
        ws = Workspace.objects.filter(
            id=ws_id,
            memberships__user=request.user,
            memberships__is_active=True,
        ).first()
        if not ws:
            return Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(get_daily_campaign_status(ws))


class RunDailyPreparationView(APIView):
    """Manually trigger advance daily campaign planning, caption generation, and render queuing."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from apps.accounts.models import Workspace
        from apps.core.permissions import ROLE_RANK, get_workspace_role
        from .campaign import get_daily_campaign_status, prepare_daily_campaign

        ws_id = str(request.data.get("workspace") or "").strip()
        if not ws_id:
            return Response({"detail": "workspace is required."}, status=status.HTTP_400_BAD_REQUEST)
        ws = Workspace.objects.filter(
            id=ws_id,
            memberships__user=request.user,
            memberships__is_active=True,
        ).first()
        if not ws:
            return Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
        role = get_workspace_role(request.user, str(ws.id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            return Response(
                {"detail": "Editor, admin, or owner role is required to run daily preparation."},
                status=status.HTTP_403_FORBIDDEN,
            )

        target = request.data.get("target_date_ist", "tomorrow")
        try:
            prep_res = prepare_daily_campaign(
                ws,
                target_date_ist=target,
                actor=request.user,
                source="manual",
                allow_while_paused=True,
            )
        except ValueError as exc:
            return Response({"detail": f"Invalid target_date_ist: {exc}"}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "preparation": prep_res,
                "campaign": get_daily_campaign_status(ws),
            }
        )


class SendDailyReportView(APIView):
    """Owner/admin trigger to compile & deliver the 22:00 IST Telegram daily summary report."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from apps.accounts.models import Workspace
        from apps.core.permissions import ROLE_RANK, get_workspace_role
        from .campaign import get_daily_campaign_status, resolve_target_date_ist, send_daily_campaign_report

        ws_id = str(request.data.get("workspace") or "").strip()
        if not ws_id:
            return Response({"detail": "workspace is required."}, status=status.HTTP_400_BAD_REQUEST)
        ws = Workspace.objects.filter(
            id=ws_id,
            memberships__user=request.user,
            memberships__is_active=True,
        ).first()
        if not ws:
            return Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
        role = get_workspace_role(request.user, str(ws.id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["admin"]:
            return Response(
                {"detail": "Owner or admin role is required to send daily campaign reports."},
                status=status.HTTP_403_FORBIDDEN,
            )

        raw_date = request.data.get("report_date_ist")
        report_date = resolve_target_date_ist(raw_date) if raw_date else None
        raw_force = request.data.get("force", True)
        force = raw_force is True or str(raw_force).strip().lower() == "true"
        rep_res = send_daily_campaign_report(ws, report_date_ist=report_date, force=force)
        return Response(
            {
                "report": rep_res,
                "campaign": get_daily_campaign_status(ws),
            }
        )


class WorkerClaimView(APIView):
    permission_classes = [IsWorkerOrAdmin]

    def post(self, request):
        job_id = str(request.data.get("job_id", "")).strip()
        worker_id = str(request.data.get("worker_id", "remote-worker"))[:120]
        lease_seconds = max(60, min(int(request.data.get("lease_seconds", 300)), 900))
        job = (
            claim_job_by_id(job_id, worker_id=worker_id, lease_seconds=lease_seconds)
            if job_id
            else claim_next_job(worker_id=worker_id, lease_seconds=lease_seconds)
        )
        if not job:
            return Response({"claimed": False, "job": None}, status=status.HTTP_200_OK)
        return Response({"claimed": True, "job": AutomationJobSerializer(job).data})


class WorkerHeartbeatView(APIView):
    permission_classes = [IsWorkerOrAdmin]

    def post(self, request):
        job_id = str(request.data.get("job_id", "")).strip()
        worker_id = str(request.data.get("worker_id", "")).strip()[:120]
        if not job_id or not worker_id:
            return Response({"detail": "job_id and worker_id are required."}, status=status.HTTP_400_BAD_REQUEST)
        progress = request.data.get("progress_pct")
        stage = request.data.get("stage")
        lease_seconds = max(60, min(int(request.data.get("lease_seconds", 300)), 900))
        job = heartbeat_job(
            job_id,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            progress_pct=int(progress) if progress is not None else None,
            stage=str(stage) if stage is not None else None,
        )
        if not job:
            return Response({"detail": "Active lease not found for worker."}, status=status.HTTP_409_CONFLICT)
        return Response({"ok": True, "job": AutomationJobSerializer(job).data})


class WorkerCompleteView(APIView):
    permission_classes = [IsWorkerOrAdmin]

    def post(self, request):
        job_id = str(request.data.get("job_id", "")).strip()
        worker_id = str(request.data.get("worker_id", "")).strip()[:120]
        if not job_id or not worker_id:
            return Response({"detail": "job_id and worker_id are required."}, status=status.HTTP_400_BAD_REQUEST)
        result_payload = request.data.get("result") if isinstance(request.data.get("result"), dict) else {}
        job = complete_job(job_id, worker_id=worker_id, result_payload=result_payload)
        if not job:
            return Response({"detail": "Active lease not found for worker."}, status=status.HTTP_409_CONFLICT)
        return Response({"ok": True, "job": AutomationJobSerializer(job).data})


class WorkerFailView(APIView):
    permission_classes = [IsWorkerOrAdmin]

    def post(self, request):
        job_id = str(request.data.get("job_id", "")).strip()
        worker_id = str(request.data.get("worker_id", "")).strip()[:120]
        if not job_id:
            return Response({"detail": "job_id is required."}, status=status.HTTP_400_BAD_REQUEST)
        job = AutomationJob.objects.filter(id=job_id, status=AutomationJob.Status.RUNNING).first()
        if not job:
            return Response({"detail": "Running job not found."}, status=status.HTTP_404_NOT_FOUND)
        if worker_id and job.worker_id and job.worker_id != worker_id:
            return Response({"detail": "Worker does not hold lease for this job."}, status=status.HTTP_409_CONFLICT)
        updated = record_job_failure(
            job,
            str(request.data.get("error_class", "RenderError")),
            str(request.data.get("failure_reason", "Worker execution failed.")),
        )
        return Response({"ok": True, "job": AutomationJobSerializer(updated).data})


class WorkerMarkDispatchedView(APIView):
    permission_classes = [IsWorkerOrAdmin]

    def post(self, request):
        job_id = str(request.data.get("job_id", "")).strip()
        if not job_id:
            return Response({"detail": "job_id is required."}, status=status.HTTP_400_BAD_REQUEST)
        ok = mark_job_dispatched(
            job_id,
            dispatcher=str(request.data.get("dispatcher", "cloudflare-scheduler")),
            error=str(request.data.get("error", "")),
        )
        if not ok:
            return Response({"detail": "Job not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"ok": True})


class FreeTierStatusView(APIView):
    """Workspace-scoped Strict Free Mode policy and live GitHub Actions / Cloudinary / Gemini quota usage."""

    permission_classes = [permissions.IsAuthenticated]

    def _resolve_ws(self, request, ws_id: str | None, *, min_role: str = "viewer"):
        from apps.accounts.models import Workspace
        from apps.core.permissions import ROLE_RANK, get_workspace_role

        cleaned = str(ws_id or "").strip()
        if not cleaned:
            return None, Response({"detail": "workspace is required."}, status=status.HTTP_400_BAD_REQUEST)
        ws = Workspace.objects.filter(
            id=cleaned,
            memberships__user=request.user,
            memberships__is_active=True,
        ).first()
        if not ws:
            return None, Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
        role = get_workspace_role(request.user, str(ws.id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK.get(min_role, 1):
            return None, Response(
                {"detail": f"{min_role.title()} permission required."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return ws, None

    def get(self, request):
        from .free_tier import get_free_tier_usage_summary

        ws, err = self._resolve_ws(request, request.query_params.get("workspace"), min_role="viewer")
        if err:
            return err
        include_probe = str(request.query_params.get("probe", "")).strip().lower() in ("1", "true", "yes")
        return Response(get_free_tier_usage_summary(ws, include_live_probes=include_probe))

    def post(self, request):
        from apps.accounts.models import AuditLog
        from .free_tier import get_free_tier_usage_summary, save_workspace_free_mode_config

        ws, err = self._resolve_ws(request, request.data.get("workspace"), min_role="admin")
        if err:
            return err
        # Explicitly reject attempts to enable paid AI video or non-zero budget when Strict Free Mode is active
        if request.data.get("allow_paid_ai_video") is True:
            return Response(
                {
                    "detail": (
                        "Paid AI video generation is permanently disabled in Strict Free Mode (₹0 budget). "
                        "Use FFmpeg animation styles for Reels."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if request.data.get("activate_billing") is True or request.data.get("purchase_subscription") is True:
            return Response(
                {"detail": "Billing activation and paid subscriptions are blocked in Strict Free Mode."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        updated = save_workspace_free_mode_config(ws, request.data)
        AuditLog.objects.create(
            workspace=ws,
            actor=request.user,
            action="automation.free_tier.updated",
            resource_type="Workspace",
            resource_id=str(ws.id),
            summary=f"Updated free-tier quota guard (auto_pause={updated['auto_pause_before_quota']}, threshold={updated['pause_at_pct']}%).",
            metadata=updated,
        )
        return Response(get_free_tier_usage_summary(ws))


def _resolve_autopilot_v6_workspace(request, raw_ws_id: str | None, *, min_role: str = "viewer"):
    from apps.accounts.models import Workspace
    from apps.core.permissions import ROLE_RANK, get_workspace_role

    cleaned = str(raw_ws_id or "").strip()
    if not cleaned:
        return None, None, Response({"detail": "workspace is required."}, status=status.HTTP_400_BAD_REQUEST)
    ws = Workspace.objects.filter(
        id=cleaned,
        memberships__user=request.user,
        memberships__is_active=True,
    ).first()
    if not ws:
        return None, None, Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
    role = get_workspace_role(request.user, str(ws.id))
    if not role or ROLE_RANK.get(role, 0) < ROLE_RANK.get(min_role, 1):
        return (
            None,
            role,
            Response({"detail": f"{min_role.title()} role is required."}, status=status.HTTP_403_FORBIDDEN),
        )
    return ws, role, None


class AutopilotV6StatusView(APIView):
    """Workspace-scoped Full Autopilot V6 telemetry and policy status."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from .autopilot_v6 import get_autopilot_v6_status

        ws, _, err = _resolve_autopilot_v6_workspace(
            request, request.query_params.get("workspace"), min_role="viewer"
        )
        if err:
            return err
        return Response(get_autopilot_v6_status(ws))


class AutopilotV6ConfigureView(APIView):
    """Admin/Owner endpoint to toggle Full Autopilot V6, execution mode, and automation stage flags."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from .autopilot_v6 import get_autopilot_v6_status, save_autopilot_v6_config

        ws, role, err = _resolve_autopilot_v6_workspace(
            request, request.data.get("workspace"), min_role="admin"
        )
        if err:
            return err
        # Only workspace owner may switch into live autopilot mode
        if str(request.data.get("execution_mode") or "").strip().lower() == "autopilot_live" and role != "owner":
            return Response(
                {"detail": "Only the workspace owner may switch Autopilot V6 into autopilot_live mode."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            save_autopilot_v6_config(ws, request.data, actor=request.user)
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(get_autopilot_v6_status(ws))

    def patch(self, request):
        return self.post(request)


class AutopilotV6AuthorizeLiveView(APIView):
    """Owner-only explicit one-time confirmation authorizing Autopilot V6 live Instagram publishing."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from .autopilot_v6 import (
            LIVE_AUTH_CONFIRM_PHRASE,
            authorize_autopilot_live_v6,
            get_autopilot_v6_status,
        )

        ws, role, err = _resolve_autopilot_v6_workspace(
            request, request.data.get("workspace"), min_role="owner"
        )
        if err:
            return err
        if role != "owner":
            return Response(
                {"detail": "Owner role is strictly required to authorize live autopilot publishing."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if request.data.get("confirm") is not True:
            return Response(
                {"detail": "Explicit confirm=true is required to authorize live publishing."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        phrase = str(request.data.get("confirmation_phrase") or "").strip()
        try:
            authorize_autopilot_live_v6(
                ws,
                actor=request.user,
                confirm=True,
                confirmation_phrase=phrase,
            )
        except ValueError as exc:
            return Response(
                {"detail": f"{exc} Required phrase: {LIVE_AUTH_CONFIRM_PHRASE}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(get_autopilot_v6_status(ws))


class AutopilotV6RunCycleView(APIView):
    """Editor+ endpoint to trigger an incremental Autopilot V6 scheduling & research refresh cycle."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from .autopilot_v6 import (
            get_autopilot_v6_status,
            is_autopilot_v6_enabled,
            recover_and_schedule_autopilot_v6_creatives,
        )
        from .campaign import get_ist_now, prepare_daily_campaign

        ws, _, err = _resolve_autopilot_v6_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        if not is_autopilot_v6_enabled(ws):
            return Response(
                {"detail": "Full Autopilot V6 is currently disabled for this workspace."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        recovery_res = recover_and_schedule_autopilot_v6_creatives(ws, worker_id="autopilot_v6_manual")
        now_ist = get_ist_now()
        today_res = prepare_daily_campaign(
            ws, target_date_ist=now_ist.date(), actor=request.user, source="autopilot_v6_manual"
        )
        tomorrow_res = prepare_daily_campaign(
            ws,
            target_date_ist=now_ist.date() + timedelta(days=1),
            actor=request.user,
            source="autopilot_v6_manual",
        )
        return Response(
            {
                "recovery": recovery_res,
                "today": today_res,
                "tomorrow": tomorrow_res,
                "status": get_autopilot_v6_status(ws),
            }
        )


class AutomationHealthView(APIView):
    """Workspace-scoped 22-subsystem V7 platform health report."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from .health_v7 import get_workspace_health_report

        ws, _, err = _resolve_autopilot_v6_workspace(
            request, request.query_params.get("workspace"), min_role="viewer"
        )
        if err:
            return err
        return Response(get_workspace_health_report(ws))


class AutomationHealthTestView(APIView):
    """Admin+ endpoint executing non-destructive platform & connector verification tests."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from .health_v7 import get_workspace_health_report, run_safe_connection_tests

        ws, _, err = _resolve_autopilot_v6_workspace(
            request, request.data.get("workspace"), min_role="admin"
        )
        if err:
            return err
        include_live = bool(request.data.get("include_live_probes", False))
        test_results = run_safe_connection_tests(ws, include_live_probes=include_live)
        return Response({
            **test_results,
            "test_results": test_results,
            "health": get_workspace_health_report(ws),
        })


class AuthorizedMediaLibraryView(APIView):
    """Workspace-scoped reusable AuthorizedMediaAsset library."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from .health_v7 import list_authorized_media_library

        ws, _, err = _resolve_autopilot_v6_workspace(
            request, request.query_params.get("workspace"), min_role="viewer"
        )
        if err:
            return err
        include_blacklisted = str(request.query_params.get("include_blacklisted", "")).lower() in ("1", "true")
        category = str(request.query_params.get("category") or "")
        provider = str(request.query_params.get("provider") or "")
        return Response(
            list_authorized_media_library(
                ws,
                category=category,
                provider=provider,
                include_blacklisted=include_blacklisted,
            )
        )


class AuthorizedMediaToggleView(APIView):
    """Editor+ endpoint to enable or blacklist a reusable AuthorizedMediaAsset."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, asset_id: str):
        from .health_v7 import toggle_authorized_media_blacklist

        ws, _, err = _resolve_autopilot_v6_workspace(
            request, request.data.get("workspace") or request.query_params.get("workspace"), min_role="editor"
        )
        if err:
            return err
        raw_val = request.data.get("is_blacklisted") if isinstance(request.data, dict) else None
        res = toggle_authorized_media_blacklist(
            ws,
            asset_id,
            is_blacklisted=bool(raw_val) if isinstance(raw_val, bool) else None,
            actor=request.user,
        )
        if not res.get("ok"):
            return Response(res, status=status.HTTP_404_NOT_FOUND)
        return Response(res)


