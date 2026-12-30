from rest_framework import serializers
from .models import CommissionRecord, Notification, NotificationChannel


class CommissionRecordSerializer(serializers.ModelSerializer):
    network_name = serializers.CharField(source="network.name", read_only=True)

    class Meta:
        model = CommissionRecord
        fields = [
            "id",
            "workspace",
            "network",
            "network_name",
            "product",
            "external_transaction_id",
            "order_value",
            "commission_amount",
            "currency",
            "status",
            "reported_clicks",
            "transaction_date",
        ]


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "workspace", "event_type", "severity", "title", "message", "is_read", "delivered_telegram", "created_at"]


class NotificationChannelSerializer(serializers.ModelSerializer):
    bot_token = serializers.CharField(write_only=True, required=False, allow_blank=True)

    class Meta:
        model = NotificationChannel
        fields = ["id", "workspace", "channel_type", "destination_id", "bot_token", "is_enabled", "daily_report_time_ist"]

    def create(self, validated_data):
        token = validated_data.pop("bot_token", "")
        obj = super().create(validated_data)
        if token:
            obj.set_token(token)
            obj.save(update_fields=["encrypted_token"])
        return obj

    def update(self, instance, validated_data):
        token = validated_data.pop("bot_token", None)
        obj = super().update(instance, validated_data)
        if token:
            obj.set_token(token)
            obj.save(update_fields=["encrypted_token"])
        return obj
