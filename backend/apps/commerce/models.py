from decimal import Decimal
from django.db import models
from django.utils import timezone

from apps.accounts.models import Workspace
from apps.core.models import TimeStampedUUIDModel
from apps.core.security import decrypt_secret, encrypt_secret


class AffiliateNetwork(TimeStampedUUIDModel):
    slug = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=120)
    region = models.CharField(max_length=64, default="India")
    supports_api = models.BooleanField(default=False)
    supports_csv_import = models.BooleanField(default=True)
    supports_reporting_api = models.BooleanField(default=False)
    rate_limit_per_minute = models.PositiveIntegerField(default=30)
    documentation_url = models.URLField(blank=True)
    disclosure_note = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class AffiliateAccount(TimeStampedUUIDModel):
    class Status(models.TextChoices):
        NOT_CONFIGURED = "not_configured", "Not Configured"
        PENDING_VERIFICATION = "pending_verification", "Pending Verification"
        CONNECTED = "connected", "Connected"
        MANUAL_ONLY = "manual_only", "Manual Import Only"
        ERROR = "error", "Error"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="affiliate_accounts")
    network = models.ForeignKey(AffiliateNetwork, on_delete=models.PROTECT, related_name="accounts")
    account_label = models.CharField(max_length=120)
    partner_tag = models.CharField(max_length=120, blank=True)
    encrypted_credentials = models.TextField(blank=True)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.NOT_CONFIGURED)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=400, blank=True)
    rate_limit_remaining = models.IntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "network", "account_label"],
                name="uniq_ws_network_label",
            )
        ]

    def set_credentials(self, payload: str) -> None:
        self.encrypted_credentials = encrypt_secret(payload)

    def get_credentials(self) -> str:
        return decrypt_secret(self.encrypted_credentials)

    def __str__(self) -> str:
        return f"{self.network.name} - {self.account_label} ({self.status})"


class Product(TimeStampedUUIDModel):
    class Category(models.TextChoices):
        ELECTRONICS = "electronics", "Electronics"
        SMARTPHONES = "smartphones", "Smartphones"
        COMPUTERS = "computers", "Computers"
        FASHION = "fashion", "Fashion"
        HOME_KITCHEN = "home_kitchen", "Home and Kitchen"
        BOOKS = "books", "Books"
        ACCESSORIES = "accessories", "Accessories"
        BEAUTY = "beauty", "Beauty"
        OTHER = "other", "Other Approved Products"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        PAUSED = "paused", "Paused"
        EXPIRED = "expired", "Expired"
        UNAVAILABLE = "unavailable", "Unavailable"

    class Availability(models.TextChoices):
        IN_STOCK = "in_stock", "In Stock"
        LOW_STOCK = "low_stock", "Low Stock"
        OUT_OF_STOCK = "out_of_stock", "Out of Stock"
        UNKNOWN = "unknown", "Unknown"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="products")
    network = models.ForeignKey(AffiliateNetwork, on_delete=models.PROTECT, related_name="products")
    account = models.ForeignKey(
        AffiliateAccount, on_delete=models.SET_NULL, null=True, blank=True, related_name="products"
    )
    external_sku = models.CharField(max_length=120, blank=True, db_index=True)
    title = models.CharField(max_length=240)
    merchant = models.CharField(max_length=120)
    category = models.CharField(max_length=32, choices=Category.choices, default=Category.OTHER, db_index=True)
    description = models.TextField(blank=True)
    current_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    original_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    original_price_verified = models.BooleanField(default=False)
    currency = models.CharField(max_length=8, default="INR")
    availability = models.CharField(max_length=24, choices=Availability.choices, default=Availability.IN_STOCK)
    source_url = models.URLField(max_length=600)
    affiliate_url = models.URLField(max_length=1000)
    is_favorite = models.BooleanField(default=False)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.DRAFT, db_index=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    offer_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    merchant_restricted = models.BooleanField(default=False)
    last_promoted_at = models.DateTimeField(null=True, blank=True)
    is_preview_fixture = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["workspace", "status", "category"]),
            models.Index(fields=["workspace", "offer_expires_at"]),
        ]

    AUTHORIZED_API_PRICE_SOURCES = frozenset({"pa_api", "official_api", "amazon_paapi", "api_sync"})

    @property
    def is_offer_expired(self) -> bool:
        return bool(self.offer_expires_at and self.offer_expires_at <= timezone.now())

    @property
    def is_amazon_product(self) -> bool:
        net_slug = (self.network.slug if self.network_id else "").lower()
        merchant = (self.merchant or "").lower()
        source = (self.source_url or "").lower()
        affiliate = (self.affiliate_url or "").lower()
        return any(
            marker in field
            for marker in ("amazon", "amzn.to", "amzn.in")
            for field in (net_slug, merchant, source, affiliate)
        )

    @property
    def is_price_authorized(self) -> bool:
        if not self.is_amazon_product:
            return True
        if not self.account_id or not self.account or self.account.status != AffiliateAccount.Status.CONNECTED:
            return False
        if not self.network.supports_api:
            return False
        # Inspect prefetched cache if available to avoid N+1 queries.
        history = list(self.price_history.all())
        if not history:
            return False
        return (history[0].source or "").strip().lower() in self.AUTHORIZED_API_PRICE_SOURCES

    @property
    def public_price_display(self) -> str:
        if self.is_amazon_product and not self.is_price_authorized:
            return "Check price on Amazon"
        return f"{self.currency} {self.current_price}"

    def is_eligible_for_promotion(self, max_verification_age_hours: int = 48) -> tuple[bool, str]:
        if self.status != self.Status.APPROVED:
            return False, "Product is not approved."
        if self.merchant_restricted:
            return False, "Merchant restrictions prevent automated promotion."
        if self.availability != self.Availability.IN_STOCK and self.availability != self.Availability.LOW_STOCK:
            return False, f"Product availability is {self.availability}."
        if self.is_offer_expired:
            return False, "Offer has expired."
        if not self.affiliate_url:
            return False, "Missing approved affiliate URL."
        if not self.verified_at:
            return False, "Product price and availability have not been verified."
        age_hours = (timezone.now() - self.verified_at).total_seconds() / 3600
        if age_hours > max_verification_age_hours:
            return False, f"Verification is stale ({int(age_hours)}h old)."
        if self.current_price <= 0:
            return False, "Invalid current price."
        return True, "Eligible"

    def __str__(self) -> str:
        return self.title


class ProductPriceHistory(TimeStampedUUIDModel):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="price_history")
    price = models.DecimalField(max_digits=12, decimal_places=2)
    original_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=8, default="INR")
    availability = models.CharField(max_length=24, default="in_stock")
    source = models.CharField(max_length=64, default="manual")
    recorded_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-recorded_at"]


class ProductMedia(TimeStampedUUIDModel):
    class RightsStatus(models.TextChoices):
        AUTHORIZED = "authorized", "Merchant Authorized"
        LICENSED = "licensed", "Licensed Stock"
        USER_OWNED = "user_owned", "User Owned"
        UNVERIFIED = "unverified", "Unverified"
        RESTRICTED = "restricted", "Restricted / Do Not Use"

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="media_items")
    image_url = models.URLField(max_length=1000)
    rights_status = models.CharField(
        max_length=24, choices=RightsStatus.choices, default=RightsStatus.UNVERIFIED
    )
    rights_source = models.CharField(max_length=240, blank=True)
    allow_modification = models.BooleanField(default=False)
    is_primary = models.BooleanField(default=False)

    @property
    def can_use_in_render(self) -> bool:
        return self.rights_status in (
            self.RightsStatus.AUTHORIZED,
            self.RightsStatus.LICENSED,
            self.RightsStatus.USER_OWNED,
        )


class AffiliateLink(TimeStampedUUIDModel):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="affiliate_links")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="affiliate_links")
    network = models.ForeignKey(AffiliateNetwork, on_delete=models.PROTECT)
    short_code = models.SlugField(max_length=64, unique=True, db_index=True)
    destination_url = models.URLField(max_length=1000)
    preserves_tracking_params = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    click_count_local = models.PositiveIntegerField(default=0)
    last_checked_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"{self.short_code} -> {self.product.title[:40]}"
