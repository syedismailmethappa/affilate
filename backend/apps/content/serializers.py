from rest_framework import serializers
from .models import ContentDraft, ContentTemplate, MediaAsset, VideoProject


class ContentTemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContentTemplate
        fields = ["id", "workspace", "name", "preset_key", "format_type", "layout_config", "is_default"]


class ContentDraftSerializer(serializers.ModelSerializer):
    product_title = serializers.CharField(source="product.title", read_only=True)

    class Meta:
        model = ContentDraft
        fields = [
            "id",
            "workspace",
            "product",
            "product_title",
            "language",
            "recommendation",
            "short_caption",
            "features_summary",
            "comparison_notes",
            "advantages_limitations",
            "call_to_action",
            "hashtags",
            "reel_narration",
            "story_content",
            "affiliate_disclosure",
            "script_validation_passed",
            "script_validation_errors",
            "model_used",
            "approval_status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "script_validation_passed",
            "script_validation_errors",
            "model_used",
            "created_at",
            "updated_at",
        ]


class MediaAssetSerializer(serializers.ModelSerializer):
    product_title = serializers.CharField(source="product.title", read_only=True)

    class Meta:
        model = MediaAsset
        fields = "__all__"
        read_only_fields = ["id", "created_at", "updated_at"]


class VideoProjectSerializer(serializers.ModelSerializer):
    product_title = serializers.CharField(source="product.title", read_only=True)
    video_asset_detail = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = VideoProject
        fields = [
            "id",
            "workspace",
            "product",
            "product_title",
            "draft",
            "language",
            "voice_name",
            "narration_script",
            "normalized_script",
            "duration_target_seconds",
            "video_asset",
            "video_asset_detail",
            "srt_content",
            "ass_content",
            "render_status",
            "error_reason",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "normalized_script",
            "video_asset",
            "video_asset_detail",
            "srt_content",
            "ass_content",
            "render_status",
            "error_reason",
            "created_at",
            "updated_at",
        ]

    def get_video_asset_detail(self, obj):
        asset = obj.video_asset
        if not asset:
            return None
        return {
            "id": str(asset.id),
            "storage_url": asset.storage_url,
            "cloudinary_public_id": asset.cloudinary_public_id,
            "width": asset.width,
            "height": asset.height,
            "duration_seconds": asset.duration_seconds,
            "used_text_only_fallback": asset.used_text_only_fallback,
            "verified_by_ffprobe": asset.verified_by_ffprobe,
        }
