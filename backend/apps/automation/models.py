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
        WAITING_FOR_PROVIDER = "waiting_for_provider", "Waiting for Provider"
        WAITING_FOR_QUOTA = "waiting_for_quota", "Waiting for Quota"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"
        CANCELLED = "cancelled", "Cancelled"
        AWAITING_REVIEW = "awaiting_review", "Awaiting Review"
        NEEDS_REVIEW = "needs_review", "Needs Review"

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
    failure_classification = models.CharField(max_length=40, blank=True, db_index=True)
    failure_reason = models.CharField(max_length=400, blank=True)
    next_eligible_at = models.DateTimeField(null=True, blank=True, db_index=True)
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


def _default_organic_schedule_slots() -> list[dict]:
    return [
        {
            "time_ist": "09:00",
            "content_format": "carousel",
            "language": "en",
            "label": "Morning Educational Carousel",
            "enabled": True,
        },
        {
            "time_ist": "13:00",
            "content_format": "reel",
            "language": "ta",
            "label": "Afternoon Shopping Tips Reel",
            "enabled": True,
        },
        {
            "time_ist": "19:00",
            "content_format": "reel",
            "language": "en",
            "label": "Evening Tech & Gadget Reel",
            "enabled": True,
        },
    ]


def _default_organic_languages() -> list[str]:
    return ["en", "ta"]


class OrganicContentConfig(TimeStampedUUIDModel):
    """Per-workspace configuration for independent Instagram Organic Content Mode.

    Operates independently of Amazon API approval, Cuelinks verification, or affiliate products.
    Live publishing remains strictly disabled until explicitly authorized by the workspace owner.
    """

    LIVE_CONFIRMATION_PHRASE = "ENABLE LIVE ORGANIC"

    workspace = models.OneToOneField(
        Workspace, on_delete=models.CASCADE, related_name="organic_content_config"
    )
    enabled = models.BooleanField(default=False)
    live_publishing_enabled = models.BooleanField(default=False)
    live_authorized_by = models.CharField(max_length=160, blank=True)
    live_authorized_at = models.DateTimeField(null=True, blank=True)
    timezone = models.CharField(max_length=64, default="Asia/Kolkata")
    brand_name = models.CharField(max_length=60, default="ISMAA")
    instagram_handle = models.CharField(max_length=80, default="ismaa_products24l7")
    schedule_slots = models.JSONField(default=_default_organic_schedule_slots)
    languages = models.JSONField(default=_default_organic_languages)
    max_posts_per_day = models.PositiveSmallIntegerField(default=3)
    max_reels_per_day = models.PositiveSmallIntegerField(default=2)
    last_planned_date_ist = models.DateField(null=True, blank=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=400, blank=True)
    preferences = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        mode = "LIVE" if self.live_publishing_enabled else "DRY_RUN"
        return f"OrganicContentConfig({self.workspace_id}, enabled={self.enabled}, {mode})"


class OrganicContentPost(TimeStampedUUIDModel):
    """Standalone educational Instagram post completely decoupled from Product/AffiliateLink."""

    class Category(models.TextChoices):
        SMARTPHONE_TIPS = "smartphone_tips", "Smartphone Tips"
        GADGET_BUYING_GUIDES = "gadget_buying_guides", "Gadget Buying Guides"
        HOME_KITCHEN_TIPS = "home_kitchen_tips", "Home & Kitchen Tips"
        SHOPPING_MISTAKES = "shopping_mistakes", "Shopping Mistakes"
        MONEY_SAVING_TIPS = "money_saving_tips", "Money-Saving Tips"
        TECH_FACTS = "tech_facts", "Useful Tech Facts"
        PRODUCT_SELECTION = "product_selection_guides", "Product Selection Guides"
        TAMIL_ENGLISH_EDU = "tamil_english_education", "Tamil & English Educational"
        ELECTRONICS_BASICS = "electronics_basics", "Electronics Basics"
        AUDIO_ACCESSORIES = "audio_accessories", "Audio & Accessories"
        MOBILE_CAMERA_TIPS = "mobile_camera_tips", "Mobile Camera Tips"
        DIGITAL_SAFETY = "digital_safety", "Digital Safety & Privacy"
        APPLIANCE_MAINTENANCE = "appliance_maintenance", "Appliance Maintenance"
        PRODUCTIVITY_TOOLS = "productivity_tools", "Productivity Tools"
        EVERYDAY_SHORTCUTS = "everyday_shortcuts", "Everyday Shortcuts"
        MYTH_VS_FACT = "myth_vs_fact", "Myth vs Fact"
        SMART_HOME_BASICS = "smart_home_basics", "Smart Home Basics"
        STUDENT_TECH_GUIDES = "student_tech_guides", "Student Tech Guides"

    class Format(models.TextChoices):
        IMAGE = "image", "Image (1080x1350 JPEG)"
        CAROUSEL = "carousel", "Carousel (1080x1350 JPEG slides)"
        REEL = "reel", "Reel (1080x1920 MP4)"

    class Language(models.TextChoices):
        EN = "en", "English"
        TA = "ta", "Tamil"
        BILINGUAL = "bilingual", "Tamil + English"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PREVIEW = "preview", "Preview"
        RENDERING = "rendering", "Rendering"
        WAITING_FOR_PROVIDER = "waiting_for_provider", "Waiting for Provider"
        WAITING_FOR_QUOTA = "waiting_for_quota", "Waiting for Quota"
        NEEDS_REVIEW = "needs_review", "Needs Review"
        READY = "ready", "Ready"
        PUBLISHING = "publishing", "Publishing"
        RECONCILING = "reconciling", "Needs Reconciliation"
        PUBLISHED = "published", "Published"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"
        EXPIRED = "expired", "Expired"

    workspace = models.ForeignKey(
        Workspace, on_delete=models.CASCADE, related_name="organic_posts"
    )
    topic_key = models.CharField(max_length=140, db_index=True)
    topic_title = models.CharField(max_length=200)
    category = models.CharField(max_length=40, choices=Category.choices, db_index=True)
    language = models.CharField(max_length=16, choices=Language.choices, default=Language.EN)
    content_format = models.CharField(max_length=16, choices=Format.choices, default=Format.CAROUSEL)
    hook = models.CharField(max_length=240)
    script_slides = models.JSONField(default=list, blank=True)
    caption = models.TextField(blank=True)
    caption_hash = models.CharField(max_length=64, db_index=True, blank=True)
    hashtags = models.JSONField(default=list, blank=True)
    cta_text = models.CharField(max_length=240, blank=True)
    media_urls = models.JSONField(default=list, blank=True)
    media_format = models.CharField(max_length=16, blank=True)
    media_width = models.PositiveIntegerField(null=True, blank=True)
    media_height = models.PositiveIntegerField(null=True, blank=True)
    duration_seconds = models.FloatField(null=True, blank=True)
    quality_passed = models.BooleanField(default=False)
    quality_errors = models.JSONField(default=list, blank=True)
    quality_score = models.PositiveSmallIntegerField(default=0)
    scheduled_for = models.DateTimeField(null=True, blank=True, db_index=True)
    slot_time_ist = models.CharField(max_length=8, blank=True)
    idempotency_key = models.CharField(max_length=180, unique=True)
    status = models.CharField(
        max_length=24, choices=Status.choices, default=Status.DRAFT, db_index=True
    )
    is_dry_run = models.BooleanField(default=True)
    retry_count = models.PositiveSmallIntegerField(default=0)
    max_retries = models.PositiveSmallIntegerField(default=3)
    meta_creation_id = models.CharField(max_length=160, blank=True)
    meta_child_ids = models.JSONField(default=list, blank=True)
    meta_container_status = models.CharField(max_length=40, blank=True)
    platform_post_id = models.CharField(max_length=160, blank=True, db_index=True)
    published_url = models.URLField(max_length=1000, blank=True)
    published_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_error = models.CharField(max_length=400, blank=True)
    failure_classification = models.CharField(max_length=40, blank=True, db_index=True)
    next_eligible_at = models.DateTimeField(null=True, blank=True, db_index=True)
    diagnostics = models.JSONField(default=dict, blank=True)
    impressions = models.PositiveIntegerField(null=True, blank=True)
    reach = models.PositiveIntegerField(null=True, blank=True)
    likes = models.PositiveIntegerField(null=True, blank=True)
    comments = models.PositiveIntegerField(null=True, blank=True)
    saves = models.PositiveIntegerField(null=True, blank=True)
    shares = models.PositiveIntegerField(null=True, blank=True)
    metrics_updated_at = models.DateTimeField(null=True, blank=True)
    telegram_notified = models.BooleanField(default=False)

    class Meta:
        ordering = ["-scheduled_for", "-created_at"]
        indexes = [
            models.Index(fields=["workspace", "status", "scheduled_for"]),
            models.Index(fields=["workspace", "topic_key"]),
        ]

    def __str__(self) -> str:
        return f"OrganicContentPost({str(self.id)[:8]}, {self.content_format}, {self.status})"


class OrganicNotificationDelivery(TimeStampedUUIDModel):
    """Persistent atomic deduplication ledger for Organic Content Telegram notifications."""

    workspace = models.ForeignKey(
        Workspace, on_delete=models.CASCADE, related_name="organic_notification_deliveries"
    )
    organic_post = models.ForeignKey(
        OrganicContentPost,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="notification_deliveries",
    )
    event_type = models.CharField(max_length=48, db_index=True)
    render_generation = models.CharField(max_length=80, blank=True, default="")
    dedupe_key = models.CharField(max_length=200, unique=True)
    title = models.CharField(max_length=180)
    delivered_telegram = models.BooleanField(default=False)
    suppressed = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["workspace", "event_type", "created_at"],
                name="automation__ws_ev_cr_orgnotif",
            ),
            models.Index(
                fields=["organic_post", "event_type"],
                name="automation__post_ev_orgnotif",
            ),
        ]

    def __str__(self) -> str:
        return f"OrganicNotificationDelivery({self.event_type}, {self.dedupe_key[:40]})"


class ProviderRateLimitState(TimeStampedUUIDModel):
    """Persistent per-provider & per-host HTTP 429 cooldown state stored in PostgreSQL."""

    provider = models.CharField(max_length=48, db_index=True)
    host = models.CharField(max_length=160, blank=True, default="")
    last_request_at = models.DateTimeField(null=True, blank=True)
    last_http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    retry_after_raw = models.CharField(max_length=80, blank=True)
    cooldown_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    consecutive_failures = models.PositiveSmallIntegerField(default=0)
    next_eligible_at = models.DateTimeField(null=True, blank=True, db_index=True)
    diagnostics = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["provider", "host"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "host"],
                name="uniq_provider_host_ratelimit",
            )
        ]

    def __str__(self) -> str:
        return f"ProviderRateLimitState({self.provider}, {self.host or '*'}, status={self.last_http_status})"


class AuthorizedMediaAsset(TimeStampedUUIDModel):
    """Permanent metadata & Cloudinary/source reference library for licensed, verified visuals."""

    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="authorized_media_library",
    )
    asset_key = models.CharField(max_length=180, unique=True)
    provider = models.CharField(max_length=48, db_index=True)
    media_kind = models.CharField(max_length=16, default="image")
    source_url = models.URLField(max_length=1000)
    source_page_url = models.URLField(max_length=1000, blank=True)
    cloudinary_url = models.URLField(max_length=1000, blank=True)
    cloudinary_public_id = models.CharField(max_length=255, blank=True)
    creator = models.CharField(max_length=160, blank=True)
    license_name = models.CharField(max_length=160, blank=True)
    license_url = models.URLField(max_length=500, blank=True)
    attribution = models.CharField(max_length=320, blank=True)
    commercial_use_allowed = models.BooleanField(default=True)
    modification_allowed = models.BooleanField(default=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    duration_seconds = models.FloatField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True, db_index=True)
    phash = models.CharField(max_length=32, blank=True)
    center_phash = models.CharField(max_length=32, blank=True)
    title = models.CharField(max_length=200, blank=True)
    subject_tags = models.JSONField(default=list, blank=True)
    category = models.CharField(max_length=48, blank=True, db_index=True)
    use_count = models.PositiveIntegerField(default=0)
    last_used_at = models.DateTimeField(null=True, blank=True)
    usage_history = models.JSONField(default=list, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["-last_used_at", "-created_at"]
        indexes = [
            models.Index(
                fields=["workspace", "is_active", "category"],
                name="aut_authmedia_ws_act_cat",
            ),
            models.Index(
                fields=["provider", "is_active"],
                name="aut_authmedia_prov_act",
            ),
        ]

    def __str__(self) -> str:
        return f"AuthorizedMediaAsset({self.asset_key}, {self.provider}, uses={self.use_count})"

