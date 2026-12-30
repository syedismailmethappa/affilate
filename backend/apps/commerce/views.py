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

    def get_queryset(self):
        qs = Product.objects.filter(
            workspace__memberships__user=self.request.user,
            workspace__memberships__is_active=True,
        ).select_related("network").prefetch_related("media_items").distinct()
        workspace_id = self.request.query_params.get("workspace")
        if workspace_id:
            qs = qs.filter(workspace_id=workspace_id)
        category = self.request.query_params.get("category")
        if category:
            qs = qs.filter(category=category)
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        search = self.request.query_params.get("q")
        if search:
            qs = qs.filter(title__icontains=search) | qs.filter(merchant__icontains=search)
        return qs

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        product = self.get_object()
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
