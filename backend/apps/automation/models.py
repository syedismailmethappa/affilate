from django.db import models
from django.utils import timezone

from apps.accounts.models import Workspace
from apps.commerce.models import Product
from apps.content.models import ContentDraft, MediaAsset
from apps.core.models import TimeStampedUUIDModel


class PublishingSlot(TimeStampedUUIDModel):
    class ContentKind(models.TextChoices):
        IMAGE = "image", "Promotional Image"
        REEL = "reel", "Product Reel"
        REPORT = "report", "Daily Analytics Report"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="publishing_slots")
    time_ist = models.TimeField()
    label = models.CharField(max_length=120)
    content_kind = models.CharField(max_length=16, choices=ContentKind.choices)
    language = models.CharField(max_length=8, default="en")
    is_active = models.BooleanField(default=True)
    prep_lead_minutes = models.PositiveSmallIntegerField(default=35)

    class Meta:
        ordering = ["time_ist"]
        constraints = [
            models.UniqueConstraint(fields=["workspace", "time_ist"], name="uniq_ws_slot_time")
        ]


class AutomationJob(TimeStampedUUIDModel):
    class JobType(models.TextChoices):
        SYNC_PRODUCTS = "sync_products", "Sync Products"
        VERIFY_PRICES = "verify_prices", "Verify Prices"
        DISCOVER_OFFERS = "discover_offers", "Discover Offers"
        GENERATE_CONTENT = "generate_content", "Generate Content"
        RENDER_IMAGE = "render_image", "Render Image"
        RENDER_VIDEO = "render_video", "Render Video"
        PREPARE_PUBLISHING = "prepare_publishing", "Prepare Publishing"
        PUBLISH_POST = "publish_post", "Publish Post"
        REFRESH_ANALYTICS = "refresh_analytics", "Refresh Analytics"
        SEND_DAILY_REPORT = "send_daily_report", "Send Daily Report"

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"
        CANCELLED = "cancelled", "Cancelled"
        AWAITING_REVIEW = "awaiting_review", "Awaiting Review"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="automation_jobs")
    job_type = models.CharField(max_length=32, choices=JobType.choices, db_index=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.QUEUED, db_index=True)
    idempotency_key = models.CharField(max_length=180, unique=True)
    payload = models.JSONField(default=dict, blank=True)
    scheduled_for = models.DateTimeField(default=timezone.now, db_index=True)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    max_retries = models.PositiveSmallIntegerField(default=3)
    worker_id = models.CharField(max_length=120, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    error_class = models.CharField(max_length=80, blank=True)
    failure_reason = models.CharField(max_length=400, blank=True)
    requires_reconciliation = models.BooleanField(default=False)

    class Meta:
        ordering = ["scheduled_for", "created_at"]
        indexes = [
            models.Index(fields=["status", "scheduled_for"]),
            models.Index(fields=["workspace", "job_type", "status"]),
        ]


class ScheduledPost(TimeStampedUUIDModel):
    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        PREPARING = "preparing", "Preparing"
        READY = "ready", "Ready"
        SKIPPED = "skipped", "Skipped"
        PUBLISHING = "publishing", "Publishing"
        RECONCILING = "reconciling", "Needs Reconciliation"
        PUBLISHED = "published", "Published"
        FAILED = "failed", "Failed"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="scheduled_posts")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="scheduled_posts")
    draft = models.ForeignKey(ContentDraft, on_delete=models.SET_NULL, null=True, blank=True)
    media_asset = models.ForeignKey(MediaAsset, on_delete=models.SET_NULL, null=True, blank=True)
    slot = models.ForeignKey(PublishingSlot, on_delete=models.SET_NULL, null=True, blank=True)
    channel = models.CharField(max_length=32, default="instagram")
    content_kind = models.CharField(max_length=16, default="image")
    scheduled_for = models.DateTimeField(db_index=True)
    prepare_after = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=180, unique=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PLANNED)
    skip_reason = models.CharField(max_length=300, blank=True)
    is_dry_run = models.BooleanField(default=True)


class PublishedPost(TimeStampedUUIDModel):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="published_posts")
    scheduled_post = models.OneToOneField(
        ScheduledPost, on_delete=models.SET_NULL, null=True, blank=True, related_name="publication"
    )
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="published_posts")
    channel = models.CharField(max_length=32)
    platform_post_id = models.CharField(max_length=160, db_index=True)
    published_url = models.URLField(max_length=1000, blank=True)
    published_at = models.DateTimeField(default=timezone.now, db_index=True)
    caption_snapshot = models.TextField(blank=True)
    impressions = models.PositiveIntegerField(null=True, blank=True)
    reach = models.PositiveIntegerField(null=True, blank=True)
    is_dry_run = models.BooleanField(default=True)
