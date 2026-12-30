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
    network_name = serializers.CharField(source="network.name", read_only=True)
    media_items = ProductMediaSerializer(many=True, read_only=True)
    is_offer_expired = serializers.BooleanField(read_only=True)
    is_amazon_product = serializers.BooleanField(read_only=True)
    is_price_authorized = serializers.BooleanField(read_only=True)
    public_price_display = serializers.CharField(read_only=True)

    class Meta:
        model = Product
        fields = [
            "id",
            "workspace",
            "network",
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
            "created_at",
            "updated_at",
        ]

    def validate_source_url(self, value):
        return validate_safe_external_url(value, resolve_dns=False)

    def validate_affiliate_url(self, value):
        return validate_safe_external_url(value, resolve_dns=False)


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
