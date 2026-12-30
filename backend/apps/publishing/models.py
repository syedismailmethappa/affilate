from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.accounts.models import Workspace
from apps.core.models import TimeStampedUUIDModel
from apps.core.security import decrypt_secret, encrypt_secret


class SocialAccountConnection(TimeStampedUUIDModel):
    """Persistent, workspace-scoped social media account connection with Fernet-encrypted tokens."""

    class Provider(models.TextChoices):
        INSTAGRAM = "instagram", "Instagram Professional"
        FACEBOOK_PAGE = "facebook_page", "Facebook Page"

    class Status(models.TextChoices):
        NOT_CONFIGURED = "not_configured", "Not Configured"
        AUTHORIZATION_REQUIRED = "authorization_required", "Authorization Required"
        CONNECTED = "connected", "Connected"
        PERMISSION_MISSING = "permission_missing", "Permissions Missing"
        TOKEN_EXPIRED = "token_expired", "Token Expired"
        ERROR = "error", "Error"
        DISCONNECTED = "disconnected", "Disconnected"

    workspace = models.ForeignKey(
        Workspace, on_delete=models.CASCADE, related_name="social_connections"
    )
    provider = models.CharField(max_length=24, choices=Provider.choices, db_index=True)
    external_account_id = models.CharField(max_length=120, blank=True, db_index=True)
    account_name = models.CharField(max_length=180, blank=True)
    username = models.CharField(max_length=120, blank=True)
    linked_page_id = models.CharField(max_length=120, blank=True)
    category = models.CharField(max_length=120, blank=True)

    # Strictly encrypted at rest with Fernet; never serialized in API responses or logs.
    encrypted_access_token = models.TextField(blank=True)
    encrypted_user_token = models.TextField(blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    token_app_id = models.CharField(max_length=120, blank=True)

    granted_scopes = models.JSONField(default=list, blank=True)
    missing_permissions = models.JSONField(default=list, blank=True)
    asset_permissions = models.JSONField(default=list, blank=True)

    status = models.CharField(
        max_length=32, choices=Status.choices, default=Status.AUTHORIZATION_REQUIRED, db_index=True
    )
    can_publish = models.BooleanField(default=False)
    is_selected = models.BooleanField(default=False)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=400, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-is_selected", "provider", "account_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "provider", "external_account_id"],
                name="uniq_ws_social_provider_ext_id",
            )
        ]
        indexes = [
            models.Index(
                fields=["workspace", "provider", "status"],
                name="publishing__workspa_social_idx",
            ),
        ]

    def set_access_token(self, plaintext: str) -> None:
        self.encrypted_access_token = encrypt_secret(plaintext) if plaintext else ""

    def get_access_token(self) -> str:
        return decrypt_secret(self.encrypted_access_token) if self.encrypted_access_token else ""

    def set_user_token(self, plaintext: str) -> None:
        self.encrypted_user_token = encrypt_secret(plaintext) if plaintext else ""

    def get_user_token(self) -> str:
        return decrypt_secret(self.encrypted_user_token) if self.encrypted_user_token else ""

    @property
    def is_token_expired(self) -> bool:
        return bool(self.token_expires_at and self.token_expires_at <= timezone.now())

    def __str__(self) -> str:
        label = self.username or self.account_name or self.external_account_id or "unlinked"
        return f"{self.provider}:{label} ({self.status})"


class OAuthState(TimeStampedUUIDModel):
    """Database-backed, single-use OAuth state record shared across all Gunicorn workers.

    Stores strictly the SHA-256 hex digest of the state token — never the raw state value.
    """

    token_hash = models.CharField(max_length=64, unique=True, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="oauth_states"
    )
    workspace = models.ForeignKey(
        Workspace, on_delete=models.CASCADE, related_name="oauth_states"
    )
    provider = models.CharField(
        max_length=24, choices=SocialAccountConnection.Provider.choices, db_index=True
    )
    mode = models.CharField(max_length=24, default="connect")
    expires_at = models.DateTimeField(db_index=True)
    consumed_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["expires_at", "consumed_at"], name="publishing_oauth_exp_idx"),
            models.Index(fields=["workspace", "provider", "created_at"], name="publishing_oauth_ws_idx"),
        ]

    @property
    def is_expired(self) -> bool:
        return self.expires_at <= timezone.now()

    @property
    def is_consumed(self) -> bool:
        return self.consumed_at is not None

    def __str__(self) -> str:
        return f"OAuthState({self.provider}, ws={self.workspace_id}, consumed={self.is_consumed})"
