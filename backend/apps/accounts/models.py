import uuid
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models

from apps.core.models import TimeStampedUUIDModel


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email: str, password: str | None, **extra_fields):
        if not email:
            raise ValueError("Email address is required.")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email: str, password: str | None = None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email: str, password: str, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = None
    email = models.EmailField(unique=True, db_index=True)
    full_name = models.CharField(max_length=150, blank=True)
    preferred_language = models.CharField(
        max_length=10, choices=[("en", "English"), ("ta", "Tamil")], default="en"
    )
    timezone = models.CharField(max_length=64, default="Asia/Kolkata")
    theme_preference = models.CharField(
        max_length=10, choices=[("dark", "Dark"), ("light", "Light")], default="dark"
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    objects = UserManager()

    def __str__(self) -> str:
        return self.email


class Workspace(TimeStampedUUIDModel):
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=120, unique=True, db_index=True)
    owner = models.ForeignKey(User, on_delete=models.PROTECT, related_name="owned_workspaces")
    timezone = models.CharField(max_length=64, default="Asia/Kolkata")
    currency = models.CharField(max_length=8, default="INR")
    preview_mode = models.BooleanField(default=True)
    automation_enabled = models.BooleanField(default=False)
    global_pause = models.BooleanField(default=True)
    max_images_per_day = models.PositiveSmallIntegerField(default=6)
    max_reels_per_day = models.PositiveSmallIntegerField(default=2)
    prep_lead_minutes = models.PositiveSmallIntegerField(default=35)
    block_render_without_media_rights = models.BooleanField(default=False)
    affiliate_disclosure_en = models.TextField(
        default="Disclosure: This post contains affiliate links. We may earn a commission from qualifying purchases at no extra cost to you."
    )
    affiliate_disclosure_ta = models.TextField(
        default="வெளிப்படுத்தல்: இந்தப் பதிவில் இணைப்பு (affiliate) இணைப்புகள் உள்ளன. உங்கள் கூடுதல் செலவின்றி தகுதியான கொள்முதலுக்கு நாங்கள் கமிஷன் பெறலாம்."
    )
    preferred_categories = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class WorkspaceMember(TimeStampedUUIDModel):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ADMIN = "admin", "Admin"
        EDITOR = "editor", "Editor"
        VIEWER = "viewer", "Viewer"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="workspace_memberships")
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.VIEWER)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["workspace", "user"], name="uniq_workspace_user")
        ]
        indexes = [models.Index(fields=["workspace", "role"])]

    def __str__(self) -> str:
        return f"{self.user.email} ({self.role}) @ {self.workspace.slug}"


class BrandKit(TimeStampedUUIDModel):
    workspace = models.OneToOneField(Workspace, on_delete=models.CASCADE, related_name="brand_kit")
    store_name = models.CharField(max_length=120)
    tagline = models.CharField(max_length=220, blank=True)
    logo_url = models.URLField(blank=True)
    primary_color = models.CharField(max_length=16, default="#10B981")
    secondary_color = models.CharField(max_length=16, default="#2563EB")
    background_color = models.CharField(max_length=16, default="#060D1A")
    social_links = models.JSONField(default=dict, blank=True)
    storefront_enabled = models.BooleanField(default=True)

    def __str__(self) -> str:
        return f"BrandKit: {self.store_name}"


class AuditLog(TimeStampedUUIDModel):
    workspace = models.ForeignKey(
        Workspace, on_delete=models.CASCADE, null=True, blank=True, related_name="audit_logs"
    )
    actor = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="audit_actions"
    )
    action = models.CharField(max_length=120, db_index=True)
    resource_type = models.CharField(max_length=64)
    resource_id = models.CharField(max_length=64, blank=True)
    summary = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["workspace", "action", "created_at"])]

    def __str__(self) -> str:
        return f"{self.action} ({self.resource_type})"
