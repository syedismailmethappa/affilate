from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import (
    AffiliateAccountViewSet,
    AffiliateLinkViewSet,
    AffiliateNetworkViewSet,
    DailySelectionPlanView,
    DiscoveryOverviewView,
    DiscoveryRunView,
    DiscoveryScoringConfigView,
    ProductViewSet,
    PublicStorefrontView,
    RecordAffiliateClickView,
    TrackableAffiliateRedirectView,
)

router = DefaultRouter()
router.register("networks", AffiliateNetworkViewSet, basename="affiliate-network")
router.register("accounts", AffiliateAccountViewSet, basename="affiliate-account")
router.register("products", ProductViewSet, basename="product")
router.register("links", AffiliateLinkViewSet, basename="affiliate-link")

urlpatterns = [
    path("storefront/<slug:slug>/", PublicStorefrontView.as_view(), name="public-storefront"),
    path("discovery/overview/", DiscoveryOverviewView.as_view(), name="discovery-overview"),
    path("discovery/scoring/", DiscoveryScoringConfigView.as_view(), name="discovery-scoring"),
    path("discovery/run/", DiscoveryRunView.as_view(), name="discovery-run"),
    path("discovery/daily-plan/", DailySelectionPlanView.as_view(), name="discovery-daily-plan"),
    path("r/<slug:short_code>/", TrackableAffiliateRedirectView.as_view(), name="affiliate-redirect"),
    path("links/<slug:short_code>/click/", RecordAffiliateClickView.as_view(), name="affiliate-link-click"),
    path("", include(router.urls)),
]
