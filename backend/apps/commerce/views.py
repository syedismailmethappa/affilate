import json
from django.utils import timezone
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import BrandKit, Workspace
from apps.core.permissions import IsWorkspaceMember
from .connectors.registry import get_connector
from .models import AffiliateAccount, AffiliateLink, AffiliateNetwork, Product, ProductPriceHistory
from .serializers import (
    AffiliateAccountSerializer,
    AffiliateLinkSerializer,
    AffiliateNetworkSerializer,
    ProductSerializer,
)
from .services import import_products_from_csv


class AffiliateNetworkViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AffiliateNetwork.objects.all()
    serializer_class = AffiliateNetworkSerializer
    permission_classes = [permissions.IsAuthenticated]


class AffiliateAccountViewSet(viewsets.ModelViewSet):
    serializer_class = AffiliateAccountSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def get_queryset(self):
        return AffiliateAccount.objects.filter(
            workspace__memberships__user=self.request.user,
            workspace__memberships__is_active=True,
        ).select_related("network", "workspace").distinct()

    @action(detail=True, methods=["post"], url_path="test-connection")
    def test_connection(self, request, pk=None):
        account = self.get_object()
        connector = get_connector(account.network.slug)
        raw_creds = account.get_credentials()
        creds_dict = json.loads(raw_creds) if raw_creds else {}
        result = connector.verify_credentials(creds_dict)
        account.status = result.status
        if result.connected:
            account.last_verified_at = timezone.now()
            account.last_error = ""
        else:
            account.last_error = result.message[:400]
        account.save(update_fields=["status", "last_verified_at", "last_error"])
        return Response(
            {
                "connected": result.connected,
                "status": result.status,
                "message": result.message,
                "capabilities": result.capabilities,
            }
        )


class ProductViewSet(viewsets.ModelViewSet):
    serializer_class = ProductSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    MAX_UPLOAD_BYTES = 10 * 1024 * 1024
    ALLOWED_MIME_TYPES = {"image/jpeg", "image/png", "image/webp"}
    ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}

    def get_queryset(self):
        from django.db.models import Q

        qs = (
            Product.objects.filter(
                workspace__memberships__user=self.request.user,
                workspace__memberships__is_active=True,
            )
            .select_related("network", "account", "workspace")
            .prefetch_related("media_items", "price_history")
            .distinct()
        )
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        category = self.request.query_params.get("category")
        if category:
            qs = qs.filter(category=category)
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        search = (self.request.query_params.get("q") or "").strip()
        if search:
            qs = qs.filter(Q(title__icontains=search) | Q(merchant__icontains=search))
        return qs.order_by("-created_at")

    def _require_editor(self, request, workspace_id: str, message: str | None = None):
        from apps.core.permissions import ROLE_RANK, get_workspace_role

        role = get_workspace_role(request.user, workspace_id)
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            return Response(
                {"detail": message or "Editor, admin, or owner role is required to manage products."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def perform_create(self, serializer):
        from rest_framework.exceptions import PermissionDenied, ValidationError
        from apps.core.permissions import ROLE_RANK, get_workspace_role

        workspace = serializer.validated_data.get("workspace")
        if not workspace:
            raise ValidationError({"workspace": "Active workspace ID is required."})
        role = get_workspace_role(self.request.user, str(workspace.id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            raise PermissionDenied("Editor, admin, or owner role is required to create products.")
        # Allowed regardless of DRY_RUN or workspace.global_pause (publishing safeguards do not block catalog CRUD).
        serializer.save()

    def perform_update(self, serializer):
        from rest_framework.exceptions import PermissionDenied
        from apps.core.permissions import ROLE_RANK, get_workspace_role

        instance = serializer.instance
        target_workspace = serializer.validated_data.get("workspace") or instance.workspace
        if str(target_workspace.id) != str(instance.workspace_id):
            raise PermissionDenied("Moving a product to another workspace is not permitted.")
        role = get_workspace_role(self.request.user, str(instance.workspace_id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            raise PermissionDenied("Editor, admin, or owner role is required to update products.")
        serializer.save()

    def perform_destroy(self, instance):
        from rest_framework.exceptions import PermissionDenied
        from apps.core.permissions import ROLE_RANK, get_workspace_role

        role = get_workspace_role(self.request.user, str(instance.workspace_id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            raise PermissionDenied("Editor, admin, or owner role is required to delete products.")
        instance.delete()

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        product = self.get_object()
        perm_err = self._require_editor(request, str(product.workspace_id))
        if perm_err:
            return perm_err
        product.verified_at = timezone.now()
        product.save(update_fields=["verified_at"])
        ProductPriceHistory.objects.create(
            product=product,
            price=product.current_price,
            original_price=product.original_price,
            currency=product.currency,
            availability=product.availability,
            source="manual_verification",
        )
        return Response(ProductSerializer(product).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        product = self.get_object()
        perm_err = self._require_editor(request, str(product.workspace_id))
        if perm_err:
            return perm_err
        product.status = Product.Status.APPROVED
        if not product.verified_at:
            product.verified_at = timezone.now()
        product.save(update_fields=["status", "verified_at", "updated_at"])
        return Response(ProductSerializer(product).data)

    @action(detail=True, methods=["post"], url_path="upload-media")
    def upload_media(self, request, pk=None):
        import os
        import tempfile
        from pathlib import Path
        from PIL import Image
        from apps.accounts.models import AuditLog
        from apps.content.models import MediaAsset
        from apps.core.security import sanitize_error_message
        from apps.media_pipeline.cloudinary_storage import upload_media_asset
        from .models import ProductMedia
        from .serializers import ProductMediaSerializer

        product = self.get_object()
        perm_err = self._require_editor(request, str(product.workspace_id))
        if perm_err:
            return perm_err

        upload = request.FILES.get("file")
        if not upload:
            return Response({"detail": "Image file is required."}, status=status.HTTP_400_BAD_REQUEST)
        if upload.size <= 0 or upload.size > self.MAX_UPLOAD_BYTES:
            return Response(
                {"detail": "Image file must be between 1 byte and 10 MB."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        ext = Path(upload.name or "").suffix.lower()
        if ext not in self.ALLOWED_EXTENSIONS:
            return Response(
                {"detail": "Only PNG, JPEG, and WEBP images are permitted."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        content_type = (getattr(upload, "content_type", "") or "").lower().split(";", 1)[0].strip()
        if content_type and content_type not in self.ALLOWED_MIME_TYPES:
            return Response(
                {"detail": "Unsupported image MIME type. Use PNG, JPEG, or WEBP."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        rights_status = str(request.data.get("rights_status", ProductMedia.RightsStatus.UNVERIFIED)).strip().lower()
        valid_rights = {c[0] for c in ProductMedia.RightsStatus.choices}
        if rights_status not in valid_rights:
            return Response({"detail": "Invalid rights_status."}, status=status.HTTP_400_BAD_REQUEST)

        media_source = str(request.data.get("media_source", "")).strip()
        license_type = str(request.data.get("license_type", "")).strip()
        permission_evidence = str(request.data.get("permission_evidence", "")).strip()
        allow_modification = str(request.data.get("allow_modification", "false")).strip().lower() in ("1", "true", "yes")
        is_primary = str(request.data.get("is_primary", "true")).strip().lower() in ("1", "true", "yes")

        if rights_status in (
            ProductMedia.RightsStatus.AUTHORIZED,
            ProductMedia.RightsStatus.LICENSED,
            ProductMedia.RightsStatus.USER_OWNED,
        ) and not (media_source or license_type or permission_evidence):
            return Response(
                {
                    "detail": (
                        "Provide media_source, license_type, or permission_evidence when marking "
                        "media as authorized, licensed, or user-owned."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        tmp_path: str | None = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix="affiliatepilot_upload_", suffix=ext)
            with os.fdopen(fd, "wb") as out_f:
                for chunk in upload.chunks():
                    out_f.write(chunk)

            # Verify actual image integrity and capture dimensions via Pillow
            with Image.open(tmp_path) as img:
                img.verify()
            with Image.open(tmp_path) as img:
                width, height = img.size

            folder = f"affiliatepilot/{product.workspace.slug}/products"
            cloud_res = upload_media_asset(tmp_path, resource_type="image", folder=folder)
        except RuntimeError as exc:
            return Response(
                {"detail": sanitize_error_message(str(exc))},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except Exception as exc:
            return Response(
                {"detail": sanitize_error_message(f"Invalid or corrupted image file: {exc}")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

        summary_parts = [p for p in [media_source, f"License: {license_type}" if license_type else "", f"Evidence: {permission_evidence}" if permission_evidence else ""] if p]
        rights_source_summary = " | ".join(summary_parts)[:240]

        if is_primary or not product.media_items.exists():
            product.media_items.update(is_primary=False)
            is_primary = True

        media_item = ProductMedia.objects.create(
            product=product,
            image_url=cloud_res["secure_url"],
            rights_status=rights_status,
            rights_source=rights_source_summary,
            allow_modification=allow_modification,
            is_primary=is_primary,
        )
        asset = MediaAsset.objects.create(
            workspace=product.workspace,
            product=product,
            asset_type=MediaAsset.AssetType.IMAGE,
            storage_url=cloud_res["secure_url"],
            cloudinary_public_id=cloud_res["public_id"],
            width=width,
            height=height,
            codec_info={
                "kind": "product_media",
                "product_media_id": str(media_item.id),
                "format": cloud_res.get("format") or ext.lstrip("."),
                "bytes": cloud_res.get("bytes"),
                "rights_status": rights_status,
                "media_source": media_source[:240],
                "license_type": license_type[:120],
                "permission_evidence": permission_evidence[:400],
                "allow_modification": allow_modification,
            },
            used_text_only_fallback=False,
            verified_by_ffprobe=False,
        )
        AuditLog.objects.create(
            workspace=product.workspace,
            actor=request.user,
            action="product.media.uploaded",
            resource_type="ProductMedia",
            resource_id=str(media_item.id),
            summary=f"Uploaded product media for '{product.title[:60]}' (rights={rights_status}).",
        )
        product.refresh_from_db()
        return Response(
            {
                "media_item": ProductMediaSerializer(media_item).data,
                "media_asset_id": str(asset.id),
                "product": ProductSerializer(product).data,
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"], url_path=r"media/(?P<media_id>[^/.]+)/set-primary")
    def set_primary_media(self, request, pk=None, media_id=None):
        from .models import ProductMedia

        product = self.get_object()
        perm_err = self._require_editor(request, str(product.workspace_id))
        if perm_err:
            return perm_err
        target = ProductMedia.objects.filter(id=media_id, product=product).first()
        if not target:
            return Response({"detail": "Media item not found."}, status=status.HTTP_404_NOT_FOUND)
        product.media_items.update(is_primary=False)
        target.is_primary = True
        target.save(update_fields=["is_primary", "updated_at"])
        product.refresh_from_db()
        return Response(ProductSerializer(product).data)

    @action(detail=True, methods=["delete"], url_path=r"media/(?P<media_id>[^/.]+)")
    def delete_media(self, request, pk=None, media_id=None):
        from .models import ProductMedia

        product = self.get_object()
        perm_err = self._require_editor(request, str(product.workspace_id))
        if perm_err:
            return perm_err
        target = ProductMedia.objects.filter(id=media_id, product=product).first()
        if not target:
            return Response({"detail": "Media item not found."}, status=status.HTTP_404_NOT_FOUND)
        was_primary = target.is_primary
        target.delete()
        if was_primary:
            replacement = product.media_items.first()
            if replacement:
                replacement.is_primary = True
                replacement.save(update_fields=["is_primary", "updated_at"])
        product.refresh_from_db()
        return Response(ProductSerializer(product).data)

    @action(detail=False, methods=["post"], url_path="import-csv")
    def import_csv(self, request):
        workspace_id = request.data.get("workspace")
        csv_file = request.FILES.get("file")
        network_slug = request.data.get("network_slug", "custom")
        if not workspace_id or not csv_file:
            return Response(
                {"detail": "Both workspace and CSV file are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        workspace = Workspace.objects.filter(
            id=workspace_id,
            memberships__user=request.user,
            memberships__is_active=True,
        ).first()
        if not workspace:
            return Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
        perm_err = self._require_editor(request, str(workspace.id))
        if perm_err:
            return perm_err
        network, _ = AffiliateNetwork.objects.get_or_create(
            slug=network_slug, defaults={"name": network_slug.title()}
        )
        try:
            summary = import_products_from_csv(workspace, csv_file, network)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(summary, status=status.HTTP_201_CREATED)


class AffiliateLinkViewSet(viewsets.ModelViewSet):
    serializer_class = AffiliateLinkSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        return AffiliateLink.objects.filter(
            workspace__memberships__user=self.request.user,
            workspace__memberships__is_active=True,
        ).select_related("product", "network").distinct()


class PublicStorefrontView(APIView):
    """Public read-only product discovery storefront preserving full affiliate disclosures."""

    permission_classes = [permissions.AllowAny]

    def get(self, request, slug: str):
        workspace = Workspace.objects.filter(slug=slug).first()
        if not workspace:
            return Response({"detail": "Storefront not found."}, status=status.HTTP_404_NOT_FOUND)
        brand = BrandKit.objects.filter(workspace=workspace, storefront_enabled=True).first()
        if not brand:
            return Response({"detail": "Storefront is disabled."}, status=status.HTTP_404_NOT_FOUND)
        products = (
            Product.objects.filter(workspace=workspace, status=Product.Status.APPROVED)
            .select_related("network", "account")
            .prefetch_related("media_items", "price_history")[:60]
        )
        serialized_products = []
        for p in products:
            price_restricted = p.is_amazon_product and not p.is_price_authorized
            serialized_products.append(
                {
                    "id": str(p.id),
                    "title": p.title,
                    "merchant": p.merchant,
                    "category": p.category,
                    "description": p.description,
                    "current_price": None if price_restricted else str(p.current_price),
                    "original_price": (
                        None
                        if price_restricted
                        else (
                            str(p.original_price)
                            if (p.original_price and p.original_price_verified)
                            else None
                        )
                    ),
                    "price_display": "Check price on Amazon" if price_restricted else str(p.current_price),
                    "price_restricted": price_restricted,
                    "currency": p.currency,
                    "availability": p.availability,
                    "affiliate_url": p.affiliate_url,
                    "verified_at": p.verified_at.isoformat() if p.verified_at else None,
                    "offer_expires_at": p.offer_expires_at.isoformat() if p.offer_expires_at else None,
                    "image_url": next(
                        (m.image_url for m in p.media_items.all() if m.can_use_in_render),
                        None,
                    ),
                }
            )
        return Response(
            {
                "store": {
                    "name": brand.store_name,
                    "tagline": brand.tagline,
                    "slug": workspace.slug,
                    "primary_color": brand.primary_color,
                    "secondary_color": brand.secondary_color,
                    "social_links": brand.social_links,
                    "disclosure_en": workspace.affiliate_disclosure_en,
                    "disclosure_ta": workspace.affiliate_disclosure_ta,
                },
                "products": serialized_products,
            }
        )
