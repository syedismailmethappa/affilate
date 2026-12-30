from django.utils.text import slugify
from rest_framework import serializers
from .models import AuditLog, BrandKit, User, Workspace, WorkspaceMember


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "full_name",
            "preferred_language",
            "timezone",
            "theme_preference",
            "date_joined",
        ]
        read_only_fields = ["id", "date_joined"]


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=10)
    workspace_name = serializers.CharField(write_only=True, max_length=120, required=False)

    class Meta:
        model = User
        fields = ["email", "full_name", "password", "preferred_language", "workspace_name"]

    def create(self, validated_data):
        workspace_name = validated_data.pop("workspace_name", None) or "My Affiliate Studio"
        password = validated_data.pop("password")
        user = User.objects.create_user(password=password, **validated_data)

        base_slug = slugify(workspace_name) or "workspace"
        slug = base_slug
        counter = 1
        while Workspace.objects.filter(slug=slug).exists():
            counter += 1
            slug = f"{base_slug}-{counter}"

        workspace = Workspace.objects.create(
            name=workspace_name,
            slug=slug,
            owner=user,
            preview_mode=True,
            automation_enabled=False,
            global_pause=True,
        )
        WorkspaceMember.objects.create(
            workspace=workspace, user=user, role=WorkspaceMember.Role.OWNER
        )
        BrandKit.objects.create(workspace=workspace, store_name=workspace_name)
        AuditLog.objects.create(
            workspace=workspace,
            actor=user,
            action="workspace.created",
            resource_type="Workspace",
            resource_id=str(workspace.id),
            summary="Workspace initialized in safe preview mode.",
        )
        return user


class BrandKitSerializer(serializers.ModelSerializer):
    class Meta:
        model = BrandKit
        fields = [
            "id",
            "store_name",
            "tagline",
            "logo_url",
            "primary_color",
            "secondary_color",
            "background_color",
            "social_links",
            "storefront_enabled",
            "updated_at",
        ]
        read_only_fields = ["id", "updated_at"]


class WorkspaceSerializer(serializers.ModelSerializer):
    brand_kit = BrandKitSerializer(read_only=True)
    role = serializers.SerializerMethodField(read_only=True)
    publishing_safeguards = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Workspace
        fields = [
            "id",
            "name",
            "slug",
            "timezone",
            "currency",
            "preview_mode",
            "automation_enabled",
            "global_pause",
            "max_images_per_day",
            "max_reels_per_day",
            "prep_lead_minutes",
            "block_render_without_media_rights",
            "affiliate_disclosure_en",
            "affiliate_disclosure_ta",
            "preferred_categories",
            "role",
            "publishing_safeguards",
            "brand_kit",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "role", "publishing_safeguards", "created_at", "updated_at"]

    def get_role(self, obj):
        request = self.context.get("request")
        if not request or not getattr(request, "user", None) or not request.user.is_authenticated:
            return None
        from apps.core.permissions import get_workspace_role

        return get_workspace_role(request.user, str(obj.id))

    def get_publishing_safeguards(self, obj):
        from apps.automation.queue import get_workspace_publishing_safeguards

        return get_workspace_publishing_safeguards(obj)


class PublishingControlsSerializer(serializers.Serializer):
    preview_mode = serializers.BooleanField(required=False)
    automation_enabled = serializers.BooleanField(required=False)
    global_pause = serializers.BooleanField(required=False)
    confirm_live_controls = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if not any(k in attrs for k in ("preview_mode", "automation_enabled", "global_pause")):
            raise serializers.ValidationError(
                "Provide at least one control field: preview_mode, automation_enabled, or global_pause."
            )
        return attrs


class WorkspaceMemberSerializer(serializers.ModelSerializer):
    user_email = serializers.EmailField(source="user.email", read_only=True)
    user_name = serializers.CharField(source="user.full_name", read_only=True)

    class Meta:
        model = WorkspaceMember
        fields = ["id", "workspace", "user", "user_email", "user_name", "role", "is_active"]
        read_only_fields = ["id"]
