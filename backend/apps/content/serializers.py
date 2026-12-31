from rest_framework import serializers
from .models import ContentDraft, ContentTemplate, MediaAsset, VideoProject


class ContentTemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContentTemplate
        fields = ["id", "workspace", "name", "preset_key", "format_type", "layout_config", "is_default"]


class ContentDraftSerializer(serializers.ModelSerializer):
    product_title = serializers.CharField(source="product.title", read_only=True)
    approved_by_email = serializers.CharField(source="approved_by.email", read_only=True, default=None)
    media_asset_id = serializers.SerializerMethodField(read_only=True)
    media_asset_detail = serializers.SerializerMethodField(read_only=True)
    review_metadata = serializers.SerializerMethodField(read_only=True)
    scheduled_posts_count = serializers.SerializerMethodField(read_only=True)
    media_asset = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    platform = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=48)
    content_type = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=48)
    tone = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=48)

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
            "approved_by",
            "approved_by_email",
            "media_asset",
            "media_asset_id",
            "media_asset_detail",
            "platform",
            "content_type",
            "tone",
            "review_metadata",
            "scheduled_posts_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "script_validation_passed",
            "script_validation_errors",
            "model_used",
            "approved_by",
            "approved_by_email",
            "media_asset_id",
            "media_asset_detail",
            "review_metadata",
            "scheduled_posts_count",
            "created_at",
            "updated_at",
        ]

    def _get_meta_dict(self, obj) -> dict:
        raw = obj.advantages_limitations
        return raw if isinstance(raw, dict) else {}

    def _resolve_media_asset(self, obj):
        cached = getattr(obj, "_resolved_media_asset", None)
        if cached is not None:
            return cached if cached else None

        meta = self._get_meta_dict(obj)
        asset_id = meta.get("media_asset_id")
        asset = None
        if asset_id:
            asset = MediaAsset.objects.filter(id=asset_id, workspace_id=obj.workspace_id).first()
        if not asset:
            vp = (
                VideoProject.objects.filter(
                    draft_id=obj.id,
                    workspace_id=obj.workspace_id,
                    video_asset__isnull=False,
                )
                .select_related("video_asset")
                .order_by("-created_at")
                .first()
            )
            if vp and vp.video_asset:
                asset = vp.video_asset
        obj._resolved_media_asset = asset if asset else False
        return asset

    def get_media_asset_id(self, obj):
        asset = self._resolve_media_asset(obj)
        return str(asset.id) if asset else None

    def get_media_asset_detail(self, obj):
        asset = self._resolve_media_asset(obj)
        if not asset:
            return None
        return {
            "id": str(asset.id),
            "asset_type": asset.asset_type,
            "storage_url": asset.storage_url,
            "cloudinary_public_id": asset.cloudinary_public_id,
            "width": asset.width,
            "height": asset.height,
            "duration_seconds": asset.duration_seconds,
            "used_text_only_fallback": asset.used_text_only_fallback,
            "verified_by_ffprobe": asset.verified_by_ffprobe,
        }

    def get_review_metadata(self, obj):
        meta = self._get_meta_dict(obj)
        is_auto_validated = bool(
            obj.approval_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW
            and meta.get("automated_quality_gate_passed") is True
            and meta.get("approval_basis") == "autopilot_v6_policy"
        )
        review_state = meta.get("review_state") or (
            "auto_validated" if is_auto_validated else obj.approval_status
        )
        display_status = (
            "Auto-Validated" if is_auto_validated else obj.get_approval_status_display()
        )
        return {
            "review_state": review_state,
            "display_status": display_status,
            "is_auto_validated": is_auto_validated,
            "automated_quality_gate_passed": bool(meta.get("automated_quality_gate_passed", False)),
            "quality_gate_checked_at": meta.get("quality_gate_checked_at") or None,
            "quality_gate_errors": meta.get("quality_gate_errors") or [],
            "approval_basis": meta.get("approval_basis") or None,
            "autopilot_v6": bool(meta.get("autopilot_v6", False)),
            "scheduled_post_id": meta.get("scheduled_post_id") or None,
            "campaign_date_ist": meta.get("campaign_date_ist") or None,
            "campaign_time_ist": meta.get("campaign_time_ist") or None,
            "review_note": meta.get("review_note") or "",
            "reviewed_at": meta.get("reviewed_at") or None,
            "reviewed_by_email": meta.get("reviewed_by_email") or None,
            "submitted_for_review_at": meta.get("submitted_for_review_at") or None,
            "platform": meta.get("platform") or "",
            "content_type": meta.get("content_type") or "",
            "tone": meta.get("tone") or "",
        }

    def get_scheduled_posts_count(self, obj):
        if hasattr(obj, "scheduled_posts_count_annotated"):
            return int(obj.scheduled_posts_count_annotated or 0)
        return obj.scheduledpost_set.exclude(status="skipped").count()

    def validate_approval_status(self, value):
        # Approval and rejection must happen via dedicated owner/admin review actions.
        if value not in (
            ContentDraft.ApprovalStatus.DRAFT,
            ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        ):
            raise serializers.ValidationError(
                "Drafts can only be saved as 'draft' or 'awaiting_review'. "
                "Use the owner/admin Approve or Reject review actions to finalize."
            )
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        workspace = attrs.get("workspace") or (self.instance.workspace if self.instance else None)
        product = attrs.get("product") or (self.instance.product if self.instance else None)
        if workspace and product and product.workspace_id != workspace.id:
            raise serializers.ValidationError(
                {"product": "Selected product does not belong to this workspace."}
            )
        media_asset_id = attrs.get("media_asset")
        if media_asset_id and workspace:
            asset = MediaAsset.objects.filter(id=media_asset_id, workspace_id=workspace.id).first()
            if not asset:
                raise serializers.ValidationError(
                    {"media_asset": "Selected media asset was not found in this workspace."}
                )
            if product and asset.product_id and asset.product_id != product.id:
                raise serializers.ValidationError(
                    {"media_asset": "Selected media asset belongs to a different product."}
                )
        short_caption = attrs.get("short_caption")
        if self.instance is None and not str(short_caption or "").strip():
            reel_narration = str(attrs.get("reel_narration") or "").strip()
            recommendation = str(attrs.get("recommendation") or "").strip()
            if not reel_narration and not recommendation:
                raise serializers.ValidationError(
                    {"short_caption": "Enter caption copy or narration before saving a draft."}
                )
        return attrs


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
