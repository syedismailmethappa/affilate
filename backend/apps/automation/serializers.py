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
            "failure_reason",
            "requires_reconciliation",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "attempt_count", "worker_id", "lease_expires_at", "heartbeat_at", "created_at", "updated_at"]


class ScheduledPostSerializer(serializers.ModelSerializer):
    product_title = serializers.CharField(source="product.title", read_only=True)
    draft_caption = serializers.CharField(source="draft.short_caption", read_only=True, default="")
    draft_status = serializers.CharField(source="draft.approval_status", read_only=True, default="")
    draft_language = serializers.CharField(source="draft.language", read_only=True, default="")
    media_asset_detail = serializers.SerializerMethodField(read_only=True)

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
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "draft_caption",
            "draft_status",
            "draft_language",
            "media_asset_detail",
            "created_at",
            "updated_at",
        ]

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


class PublishedPostSerializer(serializers.ModelSerializer):
    product_title = serializers.CharField(source="product.title", read_only=True)

    class Meta:
        model = PublishedPost
        fields = "__all__"
