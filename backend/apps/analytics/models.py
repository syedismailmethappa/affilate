from decimal import Decimal
from django.db import models
from django.utils import timezone

from apps.accounts.models import Workspace
from apps.commerce.models import AffiliateLink, AffiliateNetwork, Product
from apps.core.models import TimeStampedUUIDModel
from apps.core.security import decrypt_secret, encrypt_secret


class ClickEvent(TimeStampedUUIDModel):
    """Locally measured outbound click event — never assumed to equal a purchase."""

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="click_events")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="click_events")
    affiliate_link = models.ForeignKey(
        AffiliateLink, on_delete=models.SET_NULL, null=True, blank=True, related_name="clicks"
    )
    source_channel = models.CharField(max_length=32, default="storefront")
    referrer = models.CharField(max_length=240, blank=True)
    clicked_at = models.DateTimeField(default=timezone.now, db_index=True)
    is_outbound_interaction = models.BooleanField(default=True)


class ConversionReport(TimeStampedUUIDModel):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="conversion_reports")
    network = models.ForeignKey(AffiliateNetwork, on_delete=models.PROTECT)
    report_period_start = models.DateField()
    report_period_end = models.DateField()
    source = models.CharField(max_length=32, choices=[("api", "Official API"), ("csv", "CSV Import")], default="csv")
    row_count = models.PositiveIntegerField(default=0)
    imported_at = models.DateTimeField(default=timezone.now)


class CommissionRecord(TimeStampedUUIDModel):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        REVERSED = "reversed", "Reversed"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="commission_records")
    report = models.ForeignKey(
        ConversionReport, on_delete=models.SET_NULL, null=True, blank=True, related_name="records"
    )
    network = models.ForeignKey(AffiliateNetwork, on_delete=models.PROTECT)
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True)
    external_transaction_id = models.CharField(max_length=160)
    order_value = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    commission_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    currency = models.CharField(max_length=8, default="INR")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PENDING, db_index=True)
    reported_clicks = models.PositiveIntegerField(null=True, blank=True)
    transaction_date = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "network", "external_transaction_id"],
                name="uniq_ws_network_tx",
            )
        ]


class AnalyticsSnapshot(TimeStampedUUIDModel):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="analytics_snapshots")
    snapshot_date = models.DateField(db_index=True)
    active_products = models.PositiveIntegerField(default=0)
    posts_published = models.PositiveIntegerField(default=0)
    reels_rendered = models.PositiveIntegerField(default=0)
    failed_jobs = models.PositiveIntegerField(default=0)
    outbound_clicks_local = models.PositiveIntegerField(default=0)
    reported_clicks_merchant = models.PositiveIntegerField(null=True, blank=True)
    reported_conversions = models.PositiveIntegerField(null=True, blank=True)
    pending_commissions = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    confirmed_commissions = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["workspace", "snapshot_date"], name="uniq_ws_snapshot_date")
        ]


class NotificationChannel(TimeStampedUUIDModel):
    class ChannelType(models.TextChoices):
        TELEGRAM = "telegram", "Telegram Bot"
        EMAIL = "email", "Email"
        WEBHOOK = "webhook", "Webhook"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="notification_channels")
    channel_type = models.CharField(max_length=24, choices=ChannelType.choices, default=ChannelType.TELEGRAM)
    destination_id = models.CharField(max_length=240)  # e.g., Telegram chat_id
    encrypted_token = models.TextField(blank=True)
    is_enabled = models.BooleanField(default=True)
    daily_report_time_ist = models.CharField(max_length=8, default="22:00")

    def set_token(self, token: str) -> None:
        self.encrypted_token = encrypt_secret(token)

    def get_token(self) -> str:
        return decrypt_secret(self.encrypted_token)


class Notification(TimeStampedUUIDModel):
    class Severity(models.TextChoices):
        INFO = "info", "Info"
        WARNING = "warning", "Warning"
        ERROR = "error", "Error"
        SUCCESS = "success", "Success"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="notifications")
    event_type = models.CharField(max_length=64, db_index=True)
    severity = models.CharField(max_length=16, choices=Severity.choices, default=Severity.INFO)
    title = models.CharField(max_length=180)
    message = models.TextField()
    is_read = models.BooleanField(default=False)
    delivered_telegram = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]


class ReportRun(TimeStampedUUIDModel):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="report_runs")
    report_type = models.CharField(max_length=48, default="daily_summary")
    period_start = models.DateField()
    period_end = models.DateField()
    status = models.CharField(max_length=24, default="completed")
    summary_payload = models.JSONField(default=dict, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
