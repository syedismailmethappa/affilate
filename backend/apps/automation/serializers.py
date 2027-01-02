from rest_framework import serializers
from .models import AutomationJob, PublishedPost, PublishingSlot, ScheduledPost


class PublishingSlotSerializer(serializers.ModelSerializer):
    class Meta:
        model = PublishingSlot
        fields = ["id", "workspace", "time_ist", "label", "content_kind", "language", "is_active", "prep_lead_minutes"]


class AutomationJobSerializer(serializers.ModelSerializer):
    class Meta:
        model = AutomationJob
        fields = [
            "id",
            "workspace",
            "job_type",
            "status",
            "idempotency_key",
            "payload",
            "scheduled_for",
            "attempt_count",
            "max_retries",
            "worker_id",
            "lease_expires_at",
            "heartbeat_at",
            "error_class",
            "failure_classification",
            "failure_reason",
            "next_eligible_at",
            "requires_reconciliation",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "attempt_count", "worker_id", "lease_expires_at", "heartbeat_at", "created_at", "updated_at"]


class ScheduledPostSerializer(serializers.ModelSerializer):
    product_title = serializers.CharField(source="product.title", read_only=True)
    draft_caption = serializers.CharField(source="draft.short_caption", read_only=True, default="")
    draft_status = serializers.CharField(source="draft.approval_status", read_only=True, default="")
    draft_auto_validated = serializers.SerializerMethodField(read_only=True)
    draft_language = serializers.CharField(source="draft.language", read_only=True, default="")
    media_asset_detail = serializers.SerializerMethodField(read_only=True)
    execution_summary = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = ScheduledPost
        fields = [
            "id",
            "workspace",
            "product",
            "product_title",
            "draft",
            "draft_caption",
            "draft_status",
            "draft_auto_validated",
            "draft_language",
            "media_asset",
            "media_asset_detail",
            "slot",
            "channel",
            "content_kind",
            "scheduled_for",
            "prepare_after",
            "idempotency_key",
            "status",
            "skip_reason",
            "is_dry_run",
            "execution_summary",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "draft_caption",
            "draft_status",
            "draft_auto_validated",
            "draft_language",
            "media_asset_detail",
            "execution_summary",
            "created_at",
            "updated_at",
        ]

    def get_draft_auto_validated(self, obj):
        draft = obj.draft
        if not draft or draft.approval_status != "awaiting_review":
            return False
        meta = draft.advantages_limitations if isinstance(draft.advantages_limitations, dict) else {}
        return bool(
            meta.get("automated_quality_gate_passed") is True
            and meta.get("approval_basis") == "autopilot_v6_policy"
        )

    def get_media_asset_detail(self, obj):
        asset = obj.media_asset
        if not asset:
            return None
        return {
            "id": str(asset.id),
            "asset_type": asset.asset_type,
            "storage_url": asset.storage_url,
            "width": asset.width,
            "height": asset.height,
            "duration_seconds": asset.duration_seconds,
            "used_text_only_fallback": asset.used_text_only_fallback,
            "verified_by_ffprobe": asset.verified_by_ffprobe,
        }

    def get_execution_summary(self, obj):
        from django.db.models import Q

        pid = str(obj.id)
        job = (
            AutomationJob.objects.filter(
                workspace_id=obj.workspace_id,
                job_type__in=(
                    AutomationJob.JobType.PREPARE_PUBLISHING,
                    AutomationJob.JobType.PUBLISH_POST,
                ),
            )
            .filter(
                Q(payload__scheduled_post_id=pid)
                | Q(idempotency_key=f"publish_post:{pid}")
                | Q(idempotency_key=f"prepare_publishing:{pid}")
            )
            .order_by("-updated_at", "-created_at")
            .first()
        )
        payload = job.payload if job and isinstance(job.payload, dict) else {}
        simulated = bool(
            payload.get("simulated")
            or (obj.skip_reason or "").startswith("DRY_RUN_SIMULATED:")
        )
        published_live = bool(obj.status == ScheduledPost.Status.PUBLISHED and not obj.is_dry_run)
        is_job_cancelled = bool(job and job.status == AutomationJob.Status.CANCELLED)
        is_post_skipped = obj.status == ScheduledPost.Status.SKIPPED
        is_cancelled = bool(
            obj.status != ScheduledPost.Status.PUBLISHED
            and (
                is_job_cancelled
                or (is_post_skipped and "cancel" in (obj.skip_reason or "").lower())
            )
        )
        counts_toward_quota = bool(
            obj.status == ScheduledPost.Status.PUBLISHED
            or (not is_post_skipped and not is_job_cancelled)
        )

        is_processing_container = bool(
            job
            and job.status == AutomationJob.Status.QUEUED
            and payload.get("stage") == "awaiting_container_ready"
        )

        if published_live:
            mode = "live_published"
        elif is_cancelled:
            mode = "cancelled"
        elif obj.status == ScheduledPost.Status.RECONCILING or (job and job.requires_reconciliation):
            mode = "reconciliation_required"
        elif obj.status == ScheduledPost.Status.FAILED or (job and job.status == AutomationJob.Status.FAILED):
            mode = "failed"
        elif is_processing_container:
            mode = "processing_container"
        elif simulated:
            mode = "simulated_dry_run"
        elif obj.is_dry_run:
            mode = "dry_run_pending"
        else:
            mode = "live_pending"

        meta_error = payload.get("meta_error") if isinstance(payload.get("meta_error"), dict) else None

        return {
            "mode": mode,
            "simulated": simulated,
            "published_to_meta": published_live,
            "counts_toward_quota": counts_toward_quota,
            "simulation_completed_at": payload.get("simulation_completed_at"),
            "last_job_id": str(job.id) if job else None,
            "last_job_type": job.job_type if job else None,
            "last_job_status": job.status if job else None,
            "last_job_error": job.failure_reason if job else "",
            "job_stage": payload.get("stage") or None,
            "meta_creation_id": payload.get("meta_creation_id") or None,
            "meta_container_status": payload.get("meta_container_status") or None,
            "meta_container_poll_count": payload.get("meta_container_poll_count"),
            "meta_container_defer_count": payload.get("meta_container_defer_count"),
            "meta_error": meta_error,
            "requires_reconciliation": bool(job.requires_reconciliation) if job else False,
            "telegram_notified": bool(payload.get("telegram_notified", False)),
            "checks": payload.get("checks") if isinstance(payload.get("checks"), dict) else None,
        }


class PublishedPostSerializer(serializers.ModelSerializer):
    product_title = serializers.CharField(source="product.title", read_only=True)

    class Meta:
        model = PublishedPost
        fields = "__all__"
