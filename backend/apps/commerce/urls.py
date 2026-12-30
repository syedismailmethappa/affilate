from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import (
    AffiliateAccountViewSet,
    AffiliateLinkViewSet,
    AffiliateNetworkViewSet,
    ProductViewSet,
    PublicStorefrontView,
)

router = DefaultRouter()
router.register("networks", AffiliateNetworkViewSet, basename="affiliate-network")
router.register("accounts", AffiliateAccountViewSet, basename="affiliate-account")
router.register("products", ProductViewSet, basename="product")
router.register("links", AffiliateLinkViewSet, basename="affiliate-link")

urlpatterns = [
    path("storefront/<slug:slug>/", PublicStorefrontView.as_view(), name="public-storefront"),
    path("", include(router.urls)),
]
