import re
from rest_framework import serializers
from .models import CommissionRecord, Notification, NotificationChannel

TELEGRAM_CHAT_ID_RE = re.compile(r"^(@[A-Za-z][A-Za-z0-9_]{4,31}|-?\d{4,20})$")
TIME_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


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
    bot_token = serializers.CharField(write_only=True, required=False, allow_blank=True, trim_whitespace=True)
    has_token_override = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = NotificationChannel
        fields = [
            "id",
            "workspace",
            "channel_type",
            "destination_id",
            "bot_token",
            "is_enabled",
            "daily_report_time_ist",
            "has_token_override",
        ]

    def get_has_token_override(self, obj) -> bool:
        return bool(obj.encrypted_token)

    def validate_daily_report_time_ist(self, value: str) -> str:
        cleaned = (value or "").strip() or "22:00"
        if not TIME_HHMM_RE.match(cleaned):
            raise serializers.ValidationError("Daily report time must be in 24-hour HH:MM format (e.g., 22:00).")
        return cleaned

    def validate(self, attrs):
        instance = self.instance
        if instance is not None:
            if "workspace" in attrs and str(attrs["workspace"].id) != str(instance.workspace_id):
                raise serializers.ValidationError({"workspace": "Cannot move a notification channel to another workspace."})
            if "channel_type" in attrs and attrs["channel_type"] != instance.channel_type:
                raise serializers.ValidationError({"channel_type": "Channel type cannot be changed after creation."})

        channel_type = attrs.get("channel_type") or (
            instance.channel_type if instance else NotificationChannel.ChannelType.TELEGRAM
        )
        if "destination_id" in attrs or instance is None:
            raw_dest = (attrs.get("destination_id") or "").strip()
            if channel_type == NotificationChannel.ChannelType.TELEGRAM:
                if not raw_dest:
                    raise serializers.ValidationError({"destination_id": "Telegram Chat ID is required."})
                if not TELEGRAM_CHAT_ID_RE.match(raw_dest):
                    raise serializers.ValidationError(
                        {
                            "destination_id": (
                                "Enter a valid numeric Telegram Chat ID (e.g., 123456789 or -1001234567890) "
                                "or public @channelusername."
                            )
                        }
                    )
            attrs["destination_id"] = raw_dest
        return attrs

    def create(self, validated_data):
        token = (validated_data.pop("bot_token", "") or "").strip()
        obj = super().create(validated_data)
        if token:
            obj.set_token(token)
            obj.save(update_fields=["encrypted_token"])
        return obj

    def update(self, instance, validated_data):
        token = (validated_data.pop("bot_token", None) or "").strip()
        obj = super().update(instance, validated_data)
        # Preserve existing encrypted workspace token override when bot_token is omitted or blank.
        if token:
            obj.set_token(token)
            obj.save(update_fields=["encrypted_token"])
        return obj
