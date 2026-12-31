from rest_framework import serializers
from apps.core.security import validate_safe_external_url
from .models import (
    AffiliateAccount,
    AffiliateLink,
    AffiliateNetwork,
    Product,
    ProductMedia,
    ProductPriceHistory,
)


class AffiliateNetworkSerializer(serializers.ModelSerializer):
    class Meta:
        model = AffiliateNetwork
        fields = [
            "id",
            "slug",
            "name",
            "region",
            "supports_api",
            "supports_csv_import",
            "supports_reporting_api",
            "rate_limit_per_minute",
            "documentation_url",
            "disclosure_note",
        ]


class AffiliateAccountSerializer(serializers.ModelSerializer):
    network_name = serializers.CharField(source="network.name", read_only=True)
    network_slug = serializers.CharField(source="network.slug", read_only=True)
    credentials = serializers.JSONField(write_only=True, required=False)

    class Meta:
        model = AffiliateAccount
        fields = [
            "id",
            "workspace",
            "network",
            "network_name",
            "network_slug",
            "account_label",
            "partner_tag",
            "credentials",
            "status",
            "last_verified_at",
            "last_synced_at",
            "last_error",
            "rate_limit_remaining",
            "created_at",
        ]
        # encrypted_credentials is NEVER exposed in responses
        read_only_fields = [
            "id",
            "status",
            "last_verified_at",
            "last_synced_at",
            "last_error",
            "rate_limit_remaining",
            "created_at",
        ]

    def create(self, validated_data):
        import json

        creds = validated_data.pop("credentials", None)
        instance = super().create(validated_data)
        if creds:
            instance.set_credentials(json.dumps(creds))
            instance.status = AffiliateAccount.Status.PENDING_VERIFICATION
            instance.save(update_fields=["encrypted_credentials", "status"])
        return instance

    def update(self, instance, validated_data):
        import json

        creds = validated_data.pop("credentials", None)
        instance = super().update(instance, validated_data)
        if creds:
            instance.set_credentials(json.dumps(creds))
            instance.status = AffiliateAccount.Status.PENDING_VERIFICATION
            instance.save(update_fields=["encrypted_credentials", "status"])
        return instance


class ProductMediaSerializer(serializers.ModelSerializer):
    can_use_in_render = serializers.BooleanField(read_only=True)

    class Meta:
        model = ProductMedia
        fields = ["id", "image_url", "rights_status", "rights_source", "allow_modification", "is_primary", "can_use_in_render"]


class ProductPriceHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductPriceHistory
        fields = ["id", "price", "original_price", "currency", "availability", "source", "recorded_at"]


class ProductSerializer(serializers.ModelSerializer):
    network = serializers.PrimaryKeyRelatedField(
        queryset=AffiliateNetwork.objects.all(),
        required=False,
        allow_null=True,
    )
    network_slug = serializers.CharField(write_only=True, required=False, allow_blank=True)
    network_name = serializers.CharField(source="network.name", read_only=True)
    network_slug_display = serializers.CharField(source="network.slug", read_only=True)
    media_items = ProductMediaSerializer(many=True, read_only=True)
    is_offer_expired = serializers.BooleanField(read_only=True)
    is_amazon_product = serializers.BooleanField(read_only=True)
    is_price_authorized = serializers.BooleanField(read_only=True)
    public_price_display = serializers.CharField(read_only=True)
    has_authorized_media = serializers.SerializerMethodField(read_only=True)
    media_required = serializers.SerializerMethodField(read_only=True)

    def get_has_authorized_media(self, obj) -> bool:
        items = list(obj.media_items.all()) if hasattr(obj, "media_items") else []
        return any(bool(m.can_use_in_render and (m.image_url or "").strip()) for m in items)

    def get_media_required(self, obj) -> bool:
        return not self.get_has_authorized_media(obj)


    class Meta:
        model = Product
        fields = [
            "id",
            "workspace",
            "network",
            "network_slug",
            "network_slug_display",
            "network_name",
            "account",
            "external_sku",
            "title",
            "merchant",
            "category",
            "description",
            "current_price",
            "original_price",
            "original_price_verified",
            "currency",
            "availability",
            "source_url",
            "affiliate_url",
            "is_favorite",
            "status",
            "verified_at",
            "offer_expires_at",
            "merchant_restricted",
            "last_promoted_at",
            "is_offer_expired",
            "is_amazon_product",
            "is_price_authorized",
            "public_price_display",
            "has_authorized_media",
            "media_required",
            "is_preview_fixture",
            "media_items",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "last_promoted_at",
            "is_offer_expired",
            "is_amazon_product",
            "is_price_authorized",
            "public_price_display",
            "has_authorized_media",
            "media_required",
            "is_preview_fixture",
            "created_at",
            "updated_at",
        ]

    def validate_title(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Product title is required.")
        return cleaned

    def validate_merchant(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Merchant name is required.")
        return cleaned

    def validate_current_price(self, value):
        if value is None or value <= 0:
            raise serializers.ValidationError("Current price must be greater than zero.")
        return value

    def validate_source_url(self, value):
        return validate_safe_external_url(value, resolve_dns=False)

    def validate_affiliate_url(self, value):
        try:
            return validate_safe_external_url(value, resolve_dns=False)
        except ValueError as exc:
            raise serializers.ValidationError(
                "Enter a valid public HTTP or HTTPS affiliate URL."
            ) from exc

    def validate(self, attrs):
        current_price = attrs.get("current_price")
        if current_price is None and self.instance is not None:
            current_price = self.instance.current_price
        original_price = attrs.get("original_price")
        if original_price is not None and current_price is not None and original_price < current_price:
            raise serializers.ValidationError(
                {"original_price": "Original price cannot be lower than the current price."}
            )
        # Disallow attaching an AffiliateAccount that belongs to a different workspace.
        account = attrs.get("account")
        workspace = attrs.get("workspace") or (self.instance.workspace if self.instance else None)
        if account and workspace and account.workspace_id != workspace.id:
            raise serializers.ValidationError(
                {"account": "Selected affiliate account does not belong to this workspace."}
            )
        return attrs

    def _resolve_network(self, validated_data):
        raw_slug = (validated_data.pop("network_slug", "") or "").strip().lower()
        network = validated_data.get("network")
        if network is not None:
            return network
        slug = raw_slug or "custom"
        default_names = {
            "custom": "Manual Entry",
            "amazon": "Amazon Associates",
            "flipkart": "Flipkart Affiliate",
            "cuelinks": "Cuelinks",
            "vcommission": "vCommission",
            "earnkart": "EarnKaro",
        }
        # Only create safe slug values
        import re

        safe_slug = re.sub(r"[^a-z0-9_-]", "", slug)[:64] or "custom"
        network, _ = AffiliateNetwork.objects.get_or_create(
            slug=safe_slug,
            defaults={"name": default_names.get(safe_slug, safe_slug.replace("_", " ").title())},
        )
        return network

    def create(self, validated_data):
        validated_data["network"] = self._resolve_network(validated_data)
        validated_data["is_preview_fixture"] = False
        validated_data.setdefault("status", Product.Status.DRAFT)
        # Never mark manual original_price as verified automatically on create.
        validated_data["original_price_verified"] = False
        return super().create(validated_data)

    def update(self, instance, validated_data):
        if "network_slug" in validated_data or ("network" in validated_data and validated_data["network"] is None):
            validated_data["network"] = self._resolve_network(validated_data)
        validated_data.pop("is_preview_fixture", None)
        return super().update(instance, validated_data)


class AffiliateLinkSerializer(serializers.ModelSerializer):
    product_title = serializers.CharField(source="product.title", read_only=True)

    class Meta:
        model = AffiliateLink
        fields = [
            "id",
            "workspace",
            "product",
            "product_title",
            "network",
            "short_code",
            "destination_url",
            "preserves_tracking_params",
            "is_active",
            "click_count_local",
            "last_checked_at",
        ]
        read_only_fields = ["id", "click_count_local", "last_checked_at"]
