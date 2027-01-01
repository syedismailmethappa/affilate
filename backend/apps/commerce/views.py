import json
from django.http import HttpResponseRedirect
from django.utils import timezone
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import AuditLog, BrandKit, Workspace
from apps.core.permissions import IsWorkspaceMember, ROLE_RANK, get_workspace_role
from apps.core.security import validate_safe_external_url
from .connectors.registry import get_connector
from .discovery import (
    compute_next_discovery_ist,
    ensure_trackable_affiliate_link,
    exclude_expired_and_unavailable,
    find_workspace_duplicate_groups,
    get_discovery_sources_status,
    get_import_history,
    get_workspace_scoring_config,
    record_outbound_click,
    save_workspace_scoring_config,
    score_product_eligibility,
    select_daily_content_plan,
)
from .models import AffiliateAccount, AffiliateLink, AffiliateNetwork, Product, ProductPriceHistory
from .serializers import (
    AffiliateAccountSerializer,
    AffiliateLinkSerializer,
    AffiliateNetworkSerializer,
    ProductSerializer,
)
from .services import import_products_from_csv


def _resolve_member_workspace(request, workspace_id: str | None, *, min_role: str = "viewer"):
    if not workspace_id:
        return None, Response({"detail": "Active workspace ID is required."}, status=status.HTTP_400_BAD_REQUEST)
    workspace = Workspace.objects.filter(
        id=workspace_id,
        memberships__user=request.user,
        memberships__is_active=True,
    ).first()
    if not workspace:
        return None, Response({"detail": "Workspace not found."}, status=status.HTTP_404_NOT_FOUND)
    role = get_workspace_role(request.user, str(workspace.id))
    if not role or ROLE_RANK.get(role, 0) < ROLE_RANK[min_role]:
        return None, Response(
            {"detail": f"{min_role.title()} role or higher is required for this action."},
            status=status.HTTP_403_FORBIDDEN,
        )
    return workspace, None


class AffiliateNetworkViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AffiliateNetwork.objects.all()
    serializer_class = AffiliateNetworkSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        standard_networks = [
            {
                "slug": "amazon",
                "name": "Amazon Associates India",
                "supports_api": False,
                "supports_csv_import": True,
                "supports_reporting_api": False,
                "rate_limit_per_minute": 30,
                "documentation_url": "https://affiliate-program.amazon.in/",
                "disclosure_note": "Manual affiliate links and CSV import supported. PA-API requires separate approval.",
            },
            {
                "slug": "cuelinks",
                "name": "Cuelinks",
                "supports_api": True,
                "supports_csv_import": True,
                "supports_reporting_api": True,
                "rate_limit_per_minute": 40,
                "documentation_url": "https://developers.cuelinks.com/",
                "disclosure_note": (
                    "Official Cuelinks Publisher API v3 is free for registered publishers. "
                    "Product feeds and individual product photographs are not provided via API."
                ),
            },
            {
                "slug": "admitad",
                "name": "Admitad",
                "supports_api": True,
                "supports_csv_import": True,
                "supports_reporting_api": True,
                "rate_limit_per_minute": 60,
                "documentation_url": "https://developers.admitad.com/",
                "disclosure_note": "Optional integration; pricing unverified in Strict Free Mode.",
            },
            {
                "slug": "vcommission",
                "name": "vCommission",
                "supports_api": True,
                "supports_csv_import": True,
                "supports_reporting_api": True,
                "rate_limit_per_minute": 30,
                "documentation_url": "",
                "disclosure_note": "Optional integration; pricing unverified in Strict Free Mode.",
            },
            {
                "slug": "earnkaro",
                "name": "EarnKaro",
                "supports_api": False,
                "supports_csv_import": True,
                "supports_reporting_api": False,
                "rate_limit_per_minute": 20,
                "documentation_url": "",
                "disclosure_note": "Manual CSV/link import only.",
            },
            {
                "slug": "amazon-creators-india",
                "name": "Amazon Creators API India",
                "supports_api": True,
                "supports_csv_import": True,
                "supports_reporting_api": False,
                "rate_limit_per_minute": 60,
                "documentation_url": "",
                "disclosure_note": "Optional integration disabled by default in Strict Free Mode.",
            },
        ]
        for spec in standard_networks:
            slug = spec["slug"]
            defaults = {k: v for k, v in spec.items() if k != "slug"}
            defaults["region"] = "India"
            obj, created = AffiliateNetwork.objects.get_or_create(slug=slug, defaults=defaults)
            if not created and slug == "cuelinks":
                changed = []
                for field in ("supports_api", "supports_reporting_api", "documentation_url"):
                    if getattr(obj, field) != defaults[field]:
                        setattr(obj, field, defaults[field])
                        changed.append(field)
                if changed:
                    obj.save(update_fields=changed)
        return AffiliateNetwork.objects.all().order_by("name")


class AffiliateAccountViewSet(viewsets.ModelViewSet):
    serializer_class = AffiliateAccountSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]
    required_role = "admin"

    def get_queryset(self):
        qs = AffiliateAccount.objects.filter(
            workspace__memberships__user=self.request.user,
            workspace__memberships__is_active=True,
        ).select_related("network", "workspace").distinct()
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        return qs.order_by("network__name", "created_at")

    def create(self, request, *args, **kwargs):
        """Idempotently create or update the workspace account for a given network (prevents duplicates)."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        workspace = serializer.validated_data["workspace"]
        network = serializer.validated_data["network"]
        existing = (
            AffiliateAccount.objects.filter(workspace=workspace, network=network)
            .order_by("-last_verified_at", "-created_at")
            .first()
        )
        if existing is not None:
            upd_data = {
                k: v for k, v in request.data.items() if k not in ("workspace", "network")
            }
            upd_ser = self.get_serializer(existing, data=upd_data, partial=True)
            upd_ser.is_valid(raise_exception=True)
            self.perform_update(upd_ser)
            return Response(upd_ser.data, status=status.HTTP_200_OK)
        self.perform_create(serializer)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def _run_cuelinks_op(self, request, account: AffiliateAccount, operation: str, fn):
        from apps.automation.free_tier import check_connector_operation_free_mode
        from .connectors.cuelinks import CuelinksApiClient, CuelinksConfig

        connector = get_connector(account.network.slug)
        if account.network.slug != "cuelinks":
            return Response(
                {"ok": False, "detail": "This endpoint is only available for Cuelinks accounts."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        gate = check_connector_operation_free_mode(connector, operation, account.workspace)
        if not gate["allowed"]:
            return Response(
                {
                    "ok": False,
                    "status": gate["status"],
                    "detail_status": gate["detail_status"],
                    "pricing_tier": gate["pricing_tier"],
                    "free_operation_available": gate["free_operation_available"],
                    "message": gate["reason"],
                },
                status=status.HTTP_403_FORBIDDEN if gate["status"] == "paid_operation_blocked" else status.HTTP_200_OK,
            )
        raw_creds = account.get_credentials()
        creds_dict = json.loads(raw_creds) if raw_creds else {}
        if account.partner_tag and not creds_dict.get("tracking_tag"):
            creds_dict["tracking_tag"] = account.partner_tag
        cfg = CuelinksConfig.from_credentials(creds_dict)
        client = CuelinksApiClient(cfg)
        result = fn(client)
        if result.get("rate_limit_remaining") is not None:
            account.rate_limit_remaining = result["rate_limit_remaining"]
            account.save(update_fields=["rate_limit_remaining", "updated_at"])
        if result.get("ok"):
            account.last_synced_at = timezone.now()
            account.save(update_fields=["last_synced_at", "updated_at"])
        http_status = status.HTTP_200_OK
        if result.get("status_code") == 429:
            http_status = status.HTTP_429_TOO_MANY_REQUESTS
        return Response(
            {
                **result,
                "pricing_tier": gate["pricing_tier"],
                "free_operation_available": True,
                "product_feed_available": False,
                "product_images_available": False,
            },
            status=http_status,
        )

    @action(detail=True, methods=["post"], url_path="test-connection")
    def test_connection(self, request, pk=None):
        from apps.automation.free_tier import check_connector_operation_free_mode

        account = self.get_object()
        connector = get_connector(account.network.slug)
        gate = check_connector_operation_free_mode(connector, "verify_credentials", account.workspace)
        if not gate["allowed"]:
            return Response(
                {
                    "connected": False,
                    "status": gate["status"],
                    "detail_status": gate["detail_status"],
                    "optional_disabled": gate["optional_disabled"],
                    "pricing_tier": gate["pricing_tier"],
                    "free_operation_available": gate["free_operation_available"],
                    "product_feed_available": False,
                    "product_images_available": False,
                    "message": gate["reason"],
                    "capabilities": ["csv_import", "manual_entry"],
                }
            )
        raw_creds = account.get_credentials()
        creds_dict = json.loads(raw_creds) if raw_creds else {}
        if account.partner_tag and not creds_dict.get("tracking_tag"):
            creds_dict["tracking_tag"] = account.partner_tag
        result = connector.verify_credentials(creds_dict)
        account.status = result.status
        update_fields = ["status", "last_error", "updated_at"]
        if result.connected:
            account.last_verified_at = timezone.now()
            account.last_error = ""
            update_fields.append("last_verified_at")
            if result.publisher_id and not account.partner_tag:
                account.partner_tag = result.publisher_id[:120]
                update_fields.append("partner_tag")
        else:
            account.last_error = result.message[:400]
        if result.rate_limit_remaining is not None:
            account.rate_limit_remaining = result.rate_limit_remaining
            update_fields.append("rate_limit_remaining")
        account.save(update_fields=update_fields)
        return Response(
            {
                "connected": result.connected,
                "status": result.status,
                "detail_status": result.detail_status or result.status,
                "optional_disabled": False,
                "pricing_tier": result.pricing_tier,
                "free_operation_available": result.free_operation_available,
                "product_feed_available": result.product_feed_available,
                "product_images_available": result.product_images_available,
                "scopes": result.scopes,
                "publisher_id": result.publisher_id or account.partner_tag or None,
                "rate_limit_remaining": result.rate_limit_remaining,
                "last_verified_at": account.last_verified_at.isoformat() if account.last_verified_at else None,
                "message": result.message,
                "capabilities": result.capabilities,
            }
        )

    @action(detail=True, methods=["get"], url_path="cuelinks/capabilities")
    def cuelinks_capabilities(self, request, pk=None):
        account = self.get_object()
        connector = get_connector(account.network.slug)
        return Response(
            {
                "network": account.network.slug,
                "pricing_tier": getattr(connector, "pricing_tier", "unknown"),
                "pricing_note": getattr(connector, "pricing_note", ""),
                "docs_url": getattr(connector, "docs_url", ""),
                "operation_pricing": getattr(connector, "operation_pricing", {}),
                "product_feed_available": False,
                "product_images_available": False,
                "partner_tag_present": bool((account.partner_tag or "").strip()),
                "status": account.status,
                "last_verified_at": account.last_verified_at.isoformat() if account.last_verified_at else None,
                "last_synced_at": account.last_synced_at.isoformat() if account.last_synced_at else None,
                "last_error": account.last_error,
                "rate_limit_remaining": account.rate_limit_remaining,
            }
        )

    @staticmethod
    def _safe_int(raw_val, default: int, *, min_val: int = 1, max_val: int = 100) -> int:
        try:
            val = int(raw_val)
        except (TypeError, ValueError):
            val = default
        return max(min_val, min(max_val, val))

    @action(detail=True, methods=["get"], url_path="cuelinks/campaigns")
    def cuelinks_campaigns(self, request, pk=None):
        account = self.get_object()
        page = self._safe_int(request.query_params.get("page"), 1, min_val=1, max_val=1000)
        per_page = self._safe_int(request.query_params.get("per_page"), 50, min_val=1, max_val=100)
        q_val = str(request.query_params.get("q") or request.query_params.get("search") or "").strip()
        eligible_only = str(request.query_params.get("eligible_only") or "").strip().lower() in ("1", "true", "yes")
        access_status = str(request.query_params.get("access_status") or "").strip()

        def _fetch(client):
            res = client.get_campaigns(
                q=q_val,
                access_status=access_status,
                sort=str(request.query_params.get("sort") or ""),
                page=page,
                per_page=per_page,
            )
            if eligible_only and res.get("ok"):
                eligible = [
                    c
                    for c in (res.get("campaigns") or [])
                    if isinstance(c, dict)
                    and str(c.get("access_status") or c.get("status") or "open").strip().lower() in ("open", "approved")
                ]
                return {**res, "campaigns": eligible, "eligible_only": True, "campaign_count": len(eligible)}
            return res

        return self._run_cuelinks_op(request, account, "campaigns", _fetch)

    @action(detail=True, methods=["get"], url_path="cuelinks/offers")
    def cuelinks_offers(self, request, pk=None):
        account = self.get_object()
        page = self._safe_int(request.query_params.get("page"), 1, min_val=1, max_val=1000)
        per_page = self._safe_int(request.query_params.get("per_page"), 20, min_val=1, max_val=100)
        return self._run_cuelinks_op(
            request,
            account,
            "offers",
            lambda client: client.get_offers(
                search=str(request.query_params.get("search") or ""),
                campaign_id=request.query_params.get("campaign_id"),
                page=page,
                per_page=per_page,
            ),
        )

    @action(detail=True, methods=["get", "post"], url_path="cuelinks/channels")
    def cuelinks_channels(self, request, pk=None):
        account = self.get_object()
        if request.method.lower() == "post":
            name = str(request.data.get("name") or "").strip()
            url = str(request.data.get("url") or "").strip()
            channel_type = str(request.data.get("channel_type") or "social").strip()
            if not name or not url:
                return Response(
                    {"ok": False, "detail": "Both name and url are required to create a channel."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            return self._run_cuelinks_op(
                request,
                account,
                "channels",
                lambda client: client.create_channel(name, url, channel_type=channel_type),
            )
        return self._run_cuelinks_op(request, account, "channels", lambda client: client.get_channels())

    @action(detail=True, methods=["get"], url_path="cuelinks/transactions")
    def cuelinks_transactions(self, request, pk=None):
        account = self.get_object()
        page = self._safe_int(request.query_params.get("page"), 1, min_val=1, max_val=1000)
        per_page = self._safe_int(request.query_params.get("per_page"), 25, min_val=1, max_val=100)
        return self._run_cuelinks_op(
            request,
            account,
            "transactions",
            lambda client: client.get_transactions(
                start_date=str(request.query_params.get("start_date") or ""),
                end_date=str(request.query_params.get("end_date") or ""),
                page=page,
                per_page=per_page,
            ),
        )

    @action(detail=True, methods=["post"], url_path="cuelinks/convert-link")
    def cuelinks_convert_link(self, request, pk=None):
        account = self.get_object()
        raw_url = str(request.data.get("url") or "").strip()
        try:
            safe_url = validate_safe_external_url(raw_url, resolve_dns=False)
        except ValueError as exc:
            return Response({"ok": False, "detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        subid = str(request.data.get("subid") or "").strip()
        shorten = bool(request.data.get("shorten", False))
        return self._run_cuelinks_op(
            request,
            account,
            "links_convert",
            lambda client: client.convert_link(safe_url, subid=subid, shorten=shorten),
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
        role = get_workspace_role(request.user, workspace_id)
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            return Response(
                {"detail": message or "Editor, admin, or owner role is required to manage products."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def perform_create(self, serializer):
        from rest_framework.exceptions import PermissionDenied, ValidationError

        workspace = serializer.validated_data.get("workspace")
        if not workspace:
            raise ValidationError({"workspace": "Active workspace ID is required."})
        role = get_workspace_role(self.request.user, str(workspace.id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            raise PermissionDenied("Editor, admin, or owner role is required to create products.")
        # Allowed regardless of DRY_RUN or workspace.global_pause (publishing safeguards do not block catalog CRUD).
        product = serializer.save()
        # Automatically maintain a trackable storefront affiliate link with tracking param preservation
        try:
            ensure_trackable_affiliate_link(workspace, product)
        except Exception:
            pass

    def perform_update(self, serializer):
        from rest_framework.exceptions import PermissionDenied

        instance = serializer.instance
        target_workspace = serializer.validated_data.get("workspace") or instance.workspace
        if str(target_workspace.id) != str(instance.workspace_id):
            raise PermissionDenied("Moving a product to another workspace is not permitted.")
        role = get_workspace_role(self.request.user, str(instance.workspace_id))
        if not role or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
            raise PermissionDenied("Editor, admin, or owner role is required to update products.")
        product = serializer.save()
        try:
            ensure_trackable_affiliate_link(product.workspace, product)
        except Exception:
            pass

    def perform_destroy(self, instance):
        from rest_framework.exceptions import PermissionDenied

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
        skip_duplicates = str(request.data.get("skip_duplicates", "true")).strip().lower() not in (
            "0",
            "false",
            "no",
        )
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
            summary = import_products_from_csv(
                workspace,
                csv_file,
                network,
                actor=request.user,
                skip_duplicates=skip_duplicates,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(summary, status=status.HTTP_201_CREATED)


class AffiliateLinkViewSet(viewsets.ModelViewSet):
    serializer_class = AffiliateLinkSerializer
    permission_classes = [permissions.IsAuthenticated, IsWorkspaceMember]

    def get_queryset(self):
        qs = AffiliateLink.objects.filter(
            workspace__memberships__user=self.request.user,
            workspace__memberships__is_active=True,
        ).select_related("product", "network").distinct()
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        return qs.order_by("-created_at")

    @action(detail=False, methods=["post"], url_path="generate")
    def generate(self, request):
        workspace_id = request.data.get("workspace")
        product_id = request.data.get("product")
        partner_tag = request.data.get("partner_tag")
        override_url = request.data.get("destination_url")
        workspace, err = _resolve_member_workspace(request, workspace_id, min_role="editor")
        if err:
            return err
        product = Product.objects.filter(id=product_id, workspace=workspace).select_related("network").first()
        if not product:
            return Response({"detail": "Product not found in this workspace."}, status=status.HTTP_404_NOT_FOUND)
        try:
            link, meta = ensure_trackable_affiliate_link(
                workspace,
                product,
                source_url_override=override_url,
                partner_tag_override=partner_tag,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        AuditLog.objects.create(
            workspace=workspace,
            actor=request.user,
            action="affiliate_link.generated",
            resource_type="AffiliateLink",
            resource_id=str(link.id),
            summary=f"Generated trackable link '{link.short_code}' for '{product.title[:60]}'.",
            metadata={"applied_tag": meta["applied_tag"], "tracking_param": meta["tracking_param"]},
        )
        return Response(
            {
                "link": AffiliateLinkSerializer(link).data,
                "validation": meta,
                "trackable_path": f"/api/v1/commerce/r/{link.short_code}/",
            },
            status=status.HTTP_201_CREATED,
        )


class DiscoveryOverviewView(APIView):
    """Workspace-scoped discovery dashboard: sources, scores, recommendations, duplicates, import history."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        workspace_id = request.query_params.get("workspace")
        category = (request.query_params.get("category") or "").strip()
        workspace, err = _resolve_member_workspace(request, workspace_id, min_role="viewer")
        if err:
            return err

        scoring_config = get_workspace_scoring_config(workspace)
        qs = (
            Product.objects.filter(workspace=workspace)
            .select_related("network", "account")
            .prefetch_related("media_items", "price_history")
            .order_by("-created_at")
        )
        all_products = list(qs)
        active_links = {
            str(lnk.product_id): lnk
            for lnk in AffiliateLink.objects.filter(workspace=workspace, is_active=True)
        }
        filtered_products = [p for p in all_products if not category or p.category == category]

        scored_items = []
        for p in filtered_products:
            pid = str(p.id)
            link = active_links.get(pid)
            eval_res = score_product_eligibility(
                p,
                scoring_config,
                has_active_link=bool(link),
            )
            scored_items.append(
                {
                    "id": pid,
                    "title": p.title,
                    "merchant": p.merchant,
                    "category": p.category,
                    "status": p.status,
                    "availability": p.availability,
                    "network_name": p.network.name if p.network_id else "Manual Entry",
                    "public_price_display": p.public_price_display,
                    "affiliate_url": p.affiliate_url,
                    "short_code": link.short_code if link else None,
                    "click_count_local": link.click_count_local if link else 0,
                    "image_url": next(
                        (m.image_url for m in p.media_items.all() if m.can_use_in_render),
                        None,
                    ),
                    "eligibility": eval_res,
                }
            )

        scored_items.sort(key=lambda r: r["eligibility"]["score"], reverse=True)
        recommended = [item for item in scored_items if item["eligibility"]["eligible"]][:8]
        duplicates = find_workspace_duplicate_groups(all_products)
        daily_plan = select_daily_content_plan(workspace, config=scoring_config)

        sources = get_discovery_sources_status(workspace)
        unavailable_sources = [
            {
                "id": s["id"],
                "name": s["name"],
                "status": s["status"],
                "reason": s["detail"],
            }
            for s in sources
            if s.get("status") in ("unavailable", "disabled_by_default")
        ]

        return Response(
            {
                "workspace_id": str(workspace.id),
                "sources": sources,
                "unavailable_sources": unavailable_sources,
                "scoring_config": scoring_config,
                "scored_products": scored_items,
                "recommended_products": recommended,
                "duplicate_groups": duplicates,
                "duplicate_count": sum(g["count"] - 1 for g in duplicates),
                "import_history": get_import_history(workspace),
                "daily_plan": daily_plan,
                "next_discovery_at_ist": compute_next_discovery_ist(),
                "safeguards": {
                    "amazon_scraping_blocked": True,
                    "no_fabricated_data": True,
                    "no_fabricated_trending_products": True,
                    "no_auto_live_publish": True,
                    "strict_free_mode": True,
                    "monthly_paid_api_budget_inr": 0,
                    "paid_integrations_disabled_by_default": True,
                },
            }
        )


class DiscoveryScoringConfigView(APIView):
    """Read or update workspace-specific configurable product selection scoring weights."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        workspace, err = _resolve_member_workspace(request, request.query_params.get("workspace"), min_role="viewer")
        if err:
            return err
        return Response(get_workspace_scoring_config(workspace))

    def post(self, request):
        workspace, err = _resolve_member_workspace(request, request.data.get("workspace"), min_role="editor")
        if err:
            return err
        updated = save_workspace_scoring_config(workspace, request.data)
        AuditLog.objects.create(
            workspace=workspace,
            actor=request.user,
            action="product.scoring.updated",
            resource_type="Workspace",
            resource_id=str(workspace.id),
            summary="Updated configurable product discovery scoring weights.",
            metadata={"min_eligibility_score": updated["min_eligibility_score"]},
        )
        return Response(updated)


class DiscoveryRunView(APIView):
    """Run safe discovery maintenance: exclude expired/out-of-stock offers, detect duplicates, compute daily plan."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        workspace, err = _resolve_member_workspace(request, request.data.get("workspace"), min_role="editor")
        if err:
            return err

        exclusions = exclude_expired_and_unavailable(workspace, dry_run=False)
        all_products = list(Product.objects.filter(workspace=workspace))
        duplicates = find_workspace_duplicate_groups(all_products)
        plan = select_daily_content_plan(workspace)

        AuditLog.objects.create(
            workspace=workspace,
            actor=request.user,
            action="product.discovery.run",
            resource_type="Workspace",
            resource_id=str(workspace.id),
            summary=(
                f"Discovery check completed: {exclusions['expired_excluded']} expired, "
                f"{exclusions['unavailable_excluded']} unavailable excluded, "
                f"{len(plan['selected_images'])} image + {len(plan['selected_reels'])} music-only Reel candidates selected."
            ),
            metadata={
                **exclusions,
                "duplicate_groups": len(duplicates),
                "selected_images": len(plan["selected_images"]),
                "selected_reels": len(plan["selected_reels"]),
            },
        )
        return Response(
            {
                "exclusions": exclusions,
                "duplicate_groups": duplicates,
                "daily_plan": plan,
                "next_discovery_at_ist": compute_next_discovery_ist(),
            }
        )


class DailySelectionPlanView(APIView):
    """Return the automated daily 6-image + 2-music-only-Reel product selection plan."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        workspace, err = _resolve_member_workspace(request, request.query_params.get("workspace"), min_role="viewer")
        if err:
            return err
        return Response(select_daily_content_plan(workspace))


class TrackableAffiliateRedirectView(APIView):
    """Public redirect recording a real ClickEvent before forwarding to a validated affiliate URL."""

    permission_classes = [permissions.AllowAny]

    def get(self, request, short_code: str):
        channel = (request.query_params.get("ch") or "storefront")[:32]
        referrer = request.META.get("HTTP_REFERER", "")[:240]
        result = record_outbound_click(short_code, source_channel=channel, referrer=referrer)
        if not result:
            return Response({"detail": "Affiliate link not found or inactive."}, status=status.HTTP_404_NOT_FOUND)
        try:
            safe_dest = validate_safe_external_url(result["destination_url"], resolve_dns=False)
        except ValueError:
            return Response({"detail": "Destination URL failed safety validation."}, status=status.HTTP_400_BAD_REQUEST)
        return HttpResponseRedirect(safe_dest)


class RecordAffiliateClickView(APIView):
    """CORS-friendly POST endpoint recording real outbound storefront clicks without leaving SPA."""

    permission_classes = [permissions.AllowAny]

    def post(self, request, short_code: str):
        channel = str(request.data.get("source_channel") or "storefront")[:32]
        referrer = str(request.data.get("referrer") or request.META.get("HTTP_REFERER", ""))[:240]
        result = record_outbound_click(short_code, source_channel=channel, referrer=referrer)
        if not result:
            return Response({"detail": "Affiliate link not found or inactive."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"ok": True, **result})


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
        links_map = {
            str(lnk.product_id): lnk
            for lnk in AffiliateLink.objects.filter(workspace=workspace, is_active=True)
        }
        serialized_products = []
        for p in products:
            price_restricted = p.is_amazon_product and not p.is_price_authorized
            link = links_map.get(str(p.id))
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
                    "short_code": link.short_code if link else None,
                    "trackable_url": f"/api/v1/commerce/r/{link.short_code}/" if link else None,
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


# ---------------------------------------------------------------------------
# Intelligent Trending Product Discovery V2 API Views
# ---------------------------------------------------------------------------
class DiscoveryV2OverviewView(APIView):
    """Live Django Discovery V2 dashboard payload (zero preview fixtures)."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from .discovery_v2 import build_discovery_v2_overview

        workspace, err = _resolve_member_workspace(
            request, request.query_params.get("workspace"), min_role="viewer"
        )
        if err:
            return err
        category_slug = (request.query_params.get("category") or "").strip()
        status_filter = (request.query_params.get("status") or "").strip()
        resp = Response(
            build_discovery_v2_overview(
                workspace,
                category_slug=category_slug,
                status_filter=status_filter,
            )
        )
        resp["Cache-Control"] = "no-store"
        return resp


class DiscoveryV2ConfigView(APIView):
    """Read or update 11-category toggles and configurable IST research slots (06:00, 12:00, 18:00)."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from .discovery_v2 import get_workspace_discovery_v2_config

        workspace, err = _resolve_member_workspace(
            request, request.query_params.get("workspace"), min_role="viewer"
        )
        if err:
            return err
        return Response(get_workspace_discovery_v2_config(workspace))

    def patch(self, request):
        from .discovery_v2 import save_workspace_discovery_v2_config

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        updated = save_workspace_discovery_v2_config(workspace, request.data)
        AuditLog.objects.create(
            workspace=workspace,
            actor=request.user,
            action="product.discovery_v2.config_updated",
            resource_type="Workspace",
            resource_id=str(workspace.id),
            summary=(
                f"Updated Discovery V2 config ({len(updated['enabled_categories'])} categories, "
                f"slots={','.join(updated['research_slots_ist']) or 'none'} IST)."
            ),
            metadata={
                "enabled_categories": updated["enabled_categories"],
                "research_slots_ist": updated["research_slots_ist"],
                "telegram_link_requests_enabled": updated["telegram_link_requests_enabled"],
            },
        )
        return Response(updated)


class DiscoveryV2ResearchNowView(APIView):
    """Manual owner/editor trigger for Discovery V2 research (idempotent maintenance; zero auto-publish)."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from .discovery_v2 import build_discovery_v2_overview, run_product_research_v2

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        result = run_product_research_v2(
            workspace,
            slot_label="manual",
            source="dashboard_research_now",
            actor=request.user,
            force=True,
            respect_pause=False,
        )
        return Response(
            {
                "run": result,
                "overview": build_discovery_v2_overview(workspace),
            }
        )


class DiscoveryV2SubmitUrlCandidateView(APIView):
    """Add an owner-provided product URL candidate without scraping Amazon pages."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from .discovery_v2 import add_product_url_candidate

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        res = add_product_url_candidate(
            workspace,
            source_url=str(request.data.get("source_url") or ""),
            title=str(request.data.get("title") or ""),
            merchant=str(request.data.get("merchant") or ""),
            description=str(request.data.get("description") or ""),
            current_price=request.data.get("current_price") or "0.00",
            actor=request.user,
        )
        if not res.get("ok"):
            return Response({"detail": res.get("error", "Invalid URL candidate.")}, status=status.HTTP_400_BAD_REQUEST)
        return Response(res, status=status.HTTP_201_CREATED)


class DiscoveryV2SubmitAffiliateLinkView(APIView):
    """Submit and validate an owner-provided affiliate link matching the exact product."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        from .discovery_v2 import submit_owner_affiliate_link

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        product = Product.objects.filter(id=pk, workspace=workspace).select_related("network").first()
        if not product:
            return Response({"detail": "Product not found in this workspace."}, status=status.HTTP_404_NOT_FOUND)
        res = submit_owner_affiliate_link(
            workspace,
            product,
            str(request.data.get("affiliate_url") or ""),
            actor=request.user,
            source="dashboard",
        )
        if not res.get("ok"):
            return Response(
                {"detail": res.get("error", "Affiliate link rejected."), "validation": res.get("validation")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(res)


class DiscoveryV2RequestAffiliateLinkView(APIView):
    """Send a Telegram affiliate link request for a specific product."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        from .discovery_v2 import send_affiliate_link_request_telegram

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        product = (
            Product.objects.filter(id=pk, workspace=workspace)
            .select_related("network")
            .prefetch_related("media_items", "price_history")
            .first()
        )
        if not product:
            return Response({"detail": "Product not found in this workspace."}, status=status.HTTP_404_NOT_FOUND)
        force = bool(request.data.get("force", True))
        res = send_affiliate_link_request_telegram(workspace, product, actor=request.user, force=force)
        return Response(res)


class DiscoveryV2RejectProductView(APIView):
    """Reject or restore a product candidate in Discovery V2 (persisted via AuditLog)."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        product = Product.objects.filter(id=pk, workspace=workspace).first()
        if not product:
            return Response({"detail": "Product not found in this workspace."}, status=status.HTTP_404_NOT_FOUND)
        restore = bool(request.data.get("restore", False))
        reason = str(request.data.get("reason") or "Rejected from Discovery V2 review.").strip()[:240]
        if restore:
            AuditLog.objects.create(
                workspace=workspace,
                actor=request.user,
                action="product.discovery_v2.unrejected",
                resource_type="Product",
                resource_id=str(product.id),
                summary=f"Restored '{product.title[:60]}' to Discovery V2 review.",
                metadata={"restored": True},
            )
            return Response({"ok": True, "product_id": str(product.id), "rejected": False})

        AuditLog.objects.create(
            workspace=workspace,
            actor=request.user,
            action="product.discovery_v2.rejected",
            resource_type="Product",
            resource_id=str(product.id),
            summary=f"Rejected '{product.title[:60]}': {reason}",
            metadata={"reason": reason},
        )
        if product.status == Product.Status.DRAFT:
            product.status = Product.Status.PAUSED
            product.save(update_fields=["status", "updated_at"])
        return Response({"ok": True, "product_id": str(product.id), "rejected": True, "reason": reason})


class DiscoveryV2TelegramWebhookView(APIView):
    """Secret-verified Telegram webhook for V2/V4 onboarding commands and replies."""

    permission_classes = [permissions.AllowAny]

    def post(self, request):
        import hmac
        from django.conf import settings
        from .intake_v4 import handle_telegram_v4_command

        expected_secret = (getattr(settings, "TELEGRAM_WEBHOOK_SECRET", "") or "").strip()
        if not expected_secret:
            return Response(
                {"detail": "Telegram webhook secret is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        provided_secret = (request.headers.get("X-Telegram-Bot-Api-Secret-Token") or "").strip()
        if not provided_secret or not hmac.compare_digest(expected_secret, provided_secret):
            return Response({"detail": "Invalid webhook secret."}, status=status.HTTP_403_FORBIDDEN)

        message = request.data.get("message") or request.data.get("edited_message") or {}
        if not isinstance(message, dict):
            return Response({"ok": True, "handled": False})
        chat = message.get("chat") or {}
        chat_id = str(chat.get("id") or "")
        text = str(message.get("text") or message.get("caption") or "")
        reply_obj = message.get("reply_to_message") or {}
        reply_to_text = (
            str(reply_obj.get("text") or reply_obj.get("caption") or "")
            if isinstance(reply_obj, dict)
            else ""
        )
        entities = message.get("entities") if isinstance(message.get("entities"), list) else None
        caption_entities = (
            message.get("caption_entities") if isinstance(message.get("caption_entities"), list) else None
        )
        result = handle_telegram_v4_command(
            chat_id,
            text,
            entities=entities,
            caption_entities=caption_entities,
            reply_to_text=reply_to_text,
        )
        if result.get("handled") and result.get("reply"):
            from .intake_v4 import _resolve_authorized_telegram_workspace
            from apps.analytics.services import send_workspace_telegram_message

            ws = _resolve_authorized_telegram_workspace(chat_id)
            if ws:
                try:
                    send_workspace_telegram_message(ws, str(result["reply"]))
                except Exception:
                    pass
        return Response({"ok": bool(result.get("ok", True)), **result})


class DiscoveryV2GoogleTrendsSyncView(APIView):
    """Sync the free official Google Trends India RSS feed for a workspace (editor+)."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from .discovery_v2 import get_discovery_v2_sources
        from .google_trends_rss import (
            list_workspace_trend_opportunities,
            sync_google_trends_for_workspace,
        )

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        force = bool(request.data.get("force", False))
        result = sync_google_trends_for_workspace(
            workspace,
            slot_label="manual",
            source="dashboard_trends_sync",
            actor=request.user,
            force=force,
            send_telegram=True,
        )
        resp = Response(
            {
                **result,
                "sources": get_discovery_v2_sources(workspace),
                "trend_opportunities": list_workspace_trend_opportunities(workspace),
            }
        )
        resp["Cache-Control"] = "no-store"
        return resp


class DiscoveryV3OverviewView(APIView):
    """Live Intelligent Product Research V3 overview (zero fabricated products/metrics)."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from .research_v3 import build_research_v3_overview

        workspace, err = _resolve_member_workspace(
            request, request.query_params.get("workspace"), min_role="viewer"
        )
        if err:
            return err
        category_slug = (request.query_params.get("category") or "").strip()
        resp = Response(build_research_v3_overview(workspace, category_slug=category_slug))
        resp["Cache-Control"] = "no-store"
        return resp


class DiscoveryV3CalendarView(APIView):
    """Read or update configurable Indian festival & seasonal shopping calendar (editor+)."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from .research_v3 import get_workspace_seasonal_calendar_v3

        workspace, err = _resolve_member_workspace(
            request, request.query_params.get("workspace"), min_role="viewer"
        )
        if err:
            return err
        return Response({"events": get_workspace_seasonal_calendar_v3(workspace)})

    def patch(self, request):
        from .research_v3 import save_workspace_seasonal_calendar_v3

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        updated = save_workspace_seasonal_calendar_v3(workspace, request.data, actor=request.user)
        return Response({"events": updated})


class DiscoveryV3TelegramSendView(APIView):
    """Send up to 10 combined daily research opportunities via Telegram (editor+)."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from .research_v3 import send_daily_research_v3_telegram_batch

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        raw_max = request.data.get("max_to_send")
        if raw_max in (None, ""):
            max_to_send = 10
        else:
            try:
                max_to_send = int(raw_max)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "max_to_send must be an integer between 1 and 10."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        res = send_daily_research_v3_telegram_batch(
            workspace,
            actor=request.user,
            max_to_send=max_to_send,
        )
        return Response(res)


class IntakeV4PipelineView(APIView):
    """Return the live 10-stage Smart Affiliate Link Intake V4 onboarding pipeline."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from .intake_v4 import build_onboarding_pipeline_v4

        workspace, err = _resolve_member_workspace(
            request, request.query_params.get("workspace"), min_role="viewer"
        )
        if err:
            return err
        stage_filter = (request.query_params.get("stage") or "").strip()
        resp = Response(build_onboarding_pipeline_v4(workspace, stage_filter=stage_filter))
        resp["Cache-Control"] = "no-store"
        return resp


class IntakeV4SubmitLinkView(APIView):
    """Smart affiliate link intake: HTTPS + per-hop SSRF shortlink resolution + ASIN extraction."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from .intake_v4 import intake_affiliate_link_v4

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        affiliate_url = str(request.data.get("affiliate_url") or "").strip()
        result = intake_affiliate_link_v4(
            workspace,
            affiliate_url,
            title=str(request.data.get("title") or ""),
            brand=str(request.data.get("brand") or ""),
            model=str(request.data.get("model") or ""),
            category=str(request.data.get("category") or ""),
            specifications=str(request.data.get("specifications") or ""),
            source_url=str(request.data.get("source_url") or ""),
            merchant=str(request.data.get("merchant") or ""),
            opportunity_id=str(request.data.get("opportunity_id") or ""),
            product_id=str(request.data.get("product_id") or ""),
            current_price=request.data.get("current_price") or "0.00",
            actor=request.user,
            source="dashboard_intake_v4",
        )
        http_status = status.HTTP_200_OK if result.get("ok") else status.HTTP_400_BAD_REQUEST
        resp = Response(result, status=http_status)
        resp["Cache-Control"] = "no-store"
        return resp


class IntakeV4MediaUploadView(APIView):
    """Upload or attach authorized product media with usage-rights & cutout checks."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk=None):
        from .intake_v4 import intake_authorized_product_media_v4

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        product = Product.objects.filter(workspace=workspace, id=pk).first()
        if not product:
            return Response({"detail": "Product not found in workspace."}, status=status.HTTP_404_NOT_FOUND)

        uploaded_file = request.FILES.get("file")
        file_bytes = uploaded_file.read() if uploaded_file is not None else None
        filename = uploaded_file.name if uploaded_file is not None else ""
        content_type = uploaded_file.content_type if uploaded_file is not None else ""

        def _as_bool(val) -> bool:
            if isinstance(val, bool):
                return val
            return str(val or "").strip().lower() in ("1", "true", "yes", "on")

        result = intake_authorized_product_media_v4(
            workspace,
            product,
            image_url=str(request.data.get("image_url") or ""),
            file_bytes=file_bytes,
            filename=filename,
            content_type=content_type,
            rights_status=str(request.data.get("rights_status") or ""),
            rights_source=str(request.data.get("rights_source") or ""),
            allow_modification=_as_bool(request.data.get("allow_modification")),
            exact_product_confirmed=_as_bool(request.data.get("exact_product_confirmed")),
            request_cutout=_as_bool(request.data.get("request_cutout")),
            actor=request.user,
        )
        http_status = status.HTTP_200_OK if result.get("ok") else status.HTTP_400_BAD_REQUEST
        resp = Response(result, status=http_status)
        resp["Cache-Control"] = "no-store"
        return resp


class IntakeV4PrepareContentView(APIView):
    """Prepare Tamil & English drafts (awaiting_review) + image & music-only Reel jobs."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk=None):
        from .intake_v4 import prepare_verified_product_content_v4

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        product = Product.objects.filter(workspace=workspace, id=pk).first()
        if not product:
            return Response({"detail": "Product not found in workspace."}, status=status.HTTP_404_NOT_FOUND)
        result = prepare_verified_product_content_v4(workspace, product, actor=request.user)
        http_status = status.HTTP_200_OK if result.get("ok") else status.HTTP_400_BAD_REQUEST
        resp = Response(result, status=http_status)
        resp["Cache-Control"] = "no-store"
        return resp


class IntakeV4ApproveProductView(APIView):
    """Explicit owner/admin approval for a verified product (never auto-publishes)."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk=None):
        from .intake_v4 import approve_product_for_content_v4

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="admin"
        )
        if err:
            return err
        product = Product.objects.filter(workspace=workspace, id=pk).first()
        if not product:
            return Response({"detail": "Product not found in workspace."}, status=status.HTTP_404_NOT_FOUND)
        raw_confirm = request.data.get("confirm", False)
        confirmed = raw_confirm is True or str(raw_confirm).strip().lower() in ("1", "true", "yes")
        result = approve_product_for_content_v4(
            workspace,
            product,
            actor=request.user,
            confirm=confirmed,
            note=str(request.data.get("note") or ""),
        )
        http_status = status.HTTP_200_OK if result.get("ok") else status.HTTP_400_BAD_REQUEST
        resp = Response(result, status=http_status)
        resp["Cache-Control"] = "no-store"
        return resp


class IntakeV4RejectProductView(APIView):
    """Owner/admin rejection of an onboarding product with audit trail."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk=None):
        from .intake_v4 import reject_product_v4

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="admin"
        )
        if err:
            return err
        product = Product.objects.filter(workspace=workspace, id=pk).first()
        if not product:
            return Response({"detail": "Product not found in workspace."}, status=status.HTTP_404_NOT_FOUND)
        result = reject_product_v4(
            workspace,
            product,
            reason=str(request.data.get("reason") or ""),
            actor=request.user,
        )
        http_status = status.HTTP_200_OK if result.get("ok") else status.HTTP_400_BAD_REQUEST
        resp = Response(result, status=http_status)
        resp["Cache-Control"] = "no-store"
        return resp


class DiscoveryV2GoogleTrendsReclassifyView(APIView):
    """Non-destructively reclassify existing TrendOpportunity records (editor+)."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from .google_trends_rss import (
            list_workspace_trend_opportunities,
            reclassify_workspace_trend_opportunities,
        )

        workspace, err = _resolve_member_workspace(
            request, request.data.get("workspace"), min_role="editor"
        )
        if err:
            return err
        result = reclassify_workspace_trend_opportunities(workspace, actor=request.user)
        resp = Response(
            {
                **result,
                "trend_opportunities": list_workspace_trend_opportunities(workspace),
                "manual_review_trends": [
                    t
                    for t in list_workspace_trend_opportunities(
                        workspace, include_manual_review=True, include_rejected=False
                    )
                    if t.get("routing") == "manual_review"
                ],
            }
        )
        resp["Cache-Control"] = "no-store"
        return resp



