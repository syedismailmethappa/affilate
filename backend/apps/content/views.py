from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.commerce.models import Product
from apps.core.permissions import IsWorkspaceMember
from .models import ContentDraft, ContentTemplate, MediaAsset, VideoProject
from .serializers import (
    ContentDraftSerializer,
    ContentTemplateSerializer,
    MediaAssetSerializer,
    VideoProjectSerializer,
)
from .services.gemini_service import generate_marketing_content
from .services.tamil_validator import ensure_voice_matches_language, validate_tamil_script


class ContentTemplateViewSet(viewsets.ModelViewSet):
    serializer_class = ContentTemplateSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        return ContentTemplate.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).distinct()


class ContentDraftViewSet(viewsets.ModelViewSet):
    serializer_class = ContentDraftSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        return ContentDraft.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).select_related("product").distinct()

    @action(detail=False, methods=["post"], url_path="generate")
    def generate(self, request):
        product_id = request.data.get("product")
        language = request.data.get("language", "en")
        product = Product.objects.filter(
            id=product_id,
            workspace__memberships__user=request.user,
            workspace__memberships__is_active=True,
        ).select_related("workspace", "network").first()
        if not product:
            return Response({"detail": "Product not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            generated = generate_marketing_content(product, language=language)
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        draft = ContentDraft.objects.create(
            workspace=product.workspace,
            product=product,
            language=language,
            recommendation=generated.get("recommendation", ""),
            short_caption=generated.get("short_caption", ""),
            features_summary=generated.get("features_summary", []),
            comparison_notes=generated.get("comparison_notes", ""),
            advantages_limitations=generated.get("advantages_limitations", {}),
            call_to_action=generated.get("call_to_action", ""),
            hashtags=generated.get("hashtags", []),
            reel_narration=generated.get("reel_narration", ""),
            story_content=generated.get("story_content", ""),
            affiliate_disclosure=generated.get("affiliate_disclosure", ""),
            script_validation_passed=generated.get("script_validation_passed", True),
            script_validation_errors=generated.get("script_validation_errors", []),
            model_used=generated.get("model_used", ""),
            approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        )
        return Response(ContentDraftSerializer(draft).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        draft = self.get_object()
        if draft.language == "ta" and not draft.script_validation_passed:
            return Response(
                {"detail": "Tamil script validation failed. Resolve script errors before approving."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        draft.approval_status = ContentDraft.ApprovalStatus.APPROVED
        draft.approved_by = request.user
        draft.save(update_fields=["approval_status", "approved_by"])
        return Response(ContentDraftSerializer(draft).data)


class ValidateTamilView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        text = request.data.get("text", "")
        result = validate_tamil_script(text)
        return Response(
            {
                "valid": result.valid,
                "errors": result.errors,
                "tamil_ratio": result.tamil_ratio,
                "normalized_text": result.normalized_text,
            }
        )


class VideoProjectViewSet(viewsets.ModelViewSet):
    serializer_class = VideoProjectSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        return VideoProject.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).select_related("product").distinct()

    def perform_create(self, serializer):
        lang = serializer.validated_data.get("language", "ta")
        voice = serializer.validated_data.get("voice_name", VideoProject.Voice.TA_VALLUVAR)
        script = serializer.validated_data.get("narration_script", "")
        ensure_voice_matches_language(lang, voice)
        normalized = script
        if lang == "ta":
            validation = validate_tamil_script(script)
            if not validation.valid:
                from rest_framework.exceptions import ValidationError
                raise ValidationError({"narration_script": validation.errors})
            normalized = validation.normalized_text
        serializer.save(normalized_script=normalized)


class MediaAssetViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = MediaAssetSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        return MediaAsset.objects.filter(
            workspace__memberships__user=self.request.user, workspace__memberships__is_active=True
        ).distinct()
