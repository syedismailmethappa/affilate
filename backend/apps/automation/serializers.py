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

    class Meta:
        model = ScheduledPost
        fields = [
            "id",
            "workspace",
            "product",
            "product_title",
            "draft",
            "media_asset",
            "slot",
            "channel",
            "content_kind",
            "scheduled_for",
            "prepare_after",
            "idempotency_key",
            "status",
            "skip_reason",
            "is_dry_run",
        ]


class PublishedPostSerializer(serializers.ModelSerializer):
    product_title = serializers.CharField(source="product.title", read_only=True)

    class Meta:
        model = PublishedPost
        fields = "__all__"
