from django.db import models
from apps.accounts.models import User, Workspace
from apps.commerce.models import Product
from apps.core.models import TimeStampedUUIDModel


class ContentTemplate(TimeStampedUUIDModel):
    class FormatType(models.TextChoices):
        SQUARE_1080 = "1080x1080", "Square (1080x1080)"
        PORTRAIT_1350 = "1080x1350", "Portrait (1080x1350)"
        STORY_1920 = "1080x1920", "Story / Reel (1080x1920)"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="content_templates")
    name = models.CharField(max_length=120)
    preset_key = models.CharField(max_length=64)
    format_type = models.CharField(max_length=16, choices=FormatType.choices, default=FormatType.SQUARE_1080)
    layout_config = models.JSONField(default=dict, blank=True)
    is_default = models.BooleanField(default=False)

    def __str__(self) -> str:
        return f"{self.name} ({self.format_type})"


class ContentDraft(TimeStampedUUIDModel):
    class Language(models.TextChoices):
        EN = "en", "English"
        TA = "ta", "Tamil"

    class ApprovalStatus(models.TextChoices):
        DRAFT = "draft", "Draft"
        AWAITING_REVIEW = "awaiting_review", "Awaiting Review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="content_drafts")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="content_drafts")
    language = models.CharField(max_length=8, choices=Language.choices, default=Language.EN)
    recommendation = models.TextField(blank=True)
    short_caption = models.TextField(blank=True)
    features_summary = models.JSONField(default=list, blank=True)
    comparison_notes = models.TextField(blank=True)
    advantages_limitations = models.JSONField(default=dict, blank=True)
    call_to_action = models.CharField(max_length=240, blank=True)
    hashtags = models.JSONField(default=list, blank=True)
    reel_narration = models.TextField(blank=True)
    story_content = models.TextField(blank=True)
    affiliate_disclosure = models.TextField(blank=True)
    script_validation_passed = models.BooleanField(default=True)
    script_validation_errors = models.JSONField(default=list, blank=True)
    model_used = models.CharField(max_length=64, blank=True)
    approval_status = models.CharField(
        max_length=24, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT
    )
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.product.title[:40]} ({self.language})"


class MediaAsset(TimeStampedUUIDModel):
    class AssetType(models.TextChoices):
        IMAGE = "image", "Promotional Image"
        VIDEO = "video", "Vertical Reel MP4"
        AUDIO = "audio", "Narration Audio"
        SUBTITLE_SRT = "srt", "SRT Subtitles"
        SUBTITLE_ASS = "ass", "ASS Subtitles"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="media_assets")
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True)
    asset_type = models.CharField(max_length=16, choices=AssetType.choices)
    storage_url = models.URLField(max_length=1000, blank=True)
    cloudinary_public_id = models.CharField(max_length=240, blank=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    duration_seconds = models.FloatField(null=True, blank=True)
    codec_info = models.JSONField(default=dict, blank=True)
    used_text_only_fallback = models.BooleanField(default=False)
    verified_by_ffprobe = models.BooleanField(default=False)


class VideoProject(TimeStampedUUIDModel):
    class Voice(models.TextChoices):
        TA_VALLUVAR = "ta-IN-ValluvarNeural", "Tamil Male (Valluvar)"
        TA_PALLAVI = "ta-IN-PallaviNeural", "Tamil Female (Pallavi)"
        EN_NEERJA = "en-IN-NeerjaNeural", "English India Female (Neerja)"
        EN_PRABHAT = "en-IN-PrabhatNeural", "English India Male (Prabhat)"

    class RenderStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        RENDERING = "rendering", "Rendering"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="video_projects")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="video_projects")
    draft = models.ForeignKey(ContentDraft, on_delete=models.SET_NULL, null=True, blank=True)
    language = models.CharField(max_length=8, default="ta")
    voice_name = models.CharField(max_length=64, choices=Voice.choices, default=Voice.TA_VALLUVAR)
    narration_script = models.TextField()
    normalized_script = models.TextField(blank=True)
    duration_target_seconds = models.PositiveSmallIntegerField(default=28)
    video_asset = models.ForeignKey(
        MediaAsset, on_delete=models.SET_NULL, null=True, blank=True, related_name="rendered_projects"
    )
    srt_content = models.TextField(blank=True)
    ass_content = models.TextField(blank=True)
    render_status = models.CharField(
        max_length=24, choices=RenderStatus.choices, default=RenderStatus.PENDING
    )
    error_reason = models.CharField(max_length=400, blank=True)
