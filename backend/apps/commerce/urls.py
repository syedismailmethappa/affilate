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
    DiscoveryV2ConfigView,
    DiscoveryV2GoogleTrendsSyncView,
    DiscoveryV2OverviewView,
    DiscoveryV2RejectProductView,
    DiscoveryV2RequestAffiliateLinkView,
    DiscoveryV2ResearchNowView,
    DiscoveryV2SubmitAffiliateLinkView,
    DiscoveryV2SubmitUrlCandidateView,
    DiscoveryV2TelegramWebhookView,
    DiscoveryV3CalendarView,
    DiscoveryV3OverviewView,
    DiscoveryV3TelegramSendView,
    IntakeV4ApproveProductView,
    IntakeV4MediaUploadView,
    IntakeV4PipelineView,
    IntakeV4PrepareContentView,
    IntakeV4RejectProductView,
    IntakeV4SubmitLinkView,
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
    path("discovery/v2/overview/", DiscoveryV2OverviewView.as_view(), name="discovery-v2-overview"),
    path("discovery/v2/config/", DiscoveryV2ConfigView.as_view(), name="discovery-v2-config"),
    path("discovery/v2/research-now/", DiscoveryV2ResearchNowView.as_view(), name="discovery-v2-research-now"),
    path("discovery/v2/google-trends/sync/", DiscoveryV2GoogleTrendsSyncView.as_view(), name="discovery-v2-google-trends-sync"),
    path("discovery/v2/url-candidate/", DiscoveryV2SubmitUrlCandidateView.as_view(), name="discovery-v2-url-candidate"),
    path("discovery/v2/products/<uuid:pk>/submit-affiliate-link/", DiscoveryV2SubmitAffiliateLinkView.as_view(), name="discovery-v2-submit-link"),
    path("discovery/v2/products/<uuid:pk>/request-affiliate-link/", DiscoveryV2RequestAffiliateLinkView.as_view(), name="discovery-v2-request-link"),
    path("discovery/v2/products/<uuid:pk>/reject/", DiscoveryV2RejectProductView.as_view(), name="discovery-v2-reject"),
    path("discovery/v2/telegram-webhook/", DiscoveryV2TelegramWebhookView.as_view(), name="discovery-v2-telegram-webhook"),
    path("discovery/v3/overview/", DiscoveryV3OverviewView.as_view(), name="discovery-v3-overview"),
    path("discovery/v3/calendar/", DiscoveryV3CalendarView.as_view(), name="discovery-v3-calendar"),
    path("discovery/v3/telegram-send/", DiscoveryV3TelegramSendView.as_view(), name="discovery-v3-telegram-send"),
    path("intake/v4/pipeline/", IntakeV4PipelineView.as_view(), name="intake-v4-pipeline"),
    path("intake/v4/link/", IntakeV4SubmitLinkView.as_view(), name="intake-v4-link"),
    path("intake/v4/products/<uuid:pk>/media/", IntakeV4MediaUploadView.as_view(), name="intake-v4-media"),
    path("intake/v4/products/<uuid:pk>/prepare-content/", IntakeV4PrepareContentView.as_view(), name="intake-v4-prepare-content"),
    path("intake/v4/products/<uuid:pk>/approve/", IntakeV4ApproveProductView.as_view(), name="intake-v4-approve"),
    path("intake/v4/products/<uuid:pk>/reject/", IntakeV4RejectProductView.as_view(), name="intake-v4-reject"),
    path("r/<slug:short_code>/", TrackableAffiliateRedirectView.as_view(), name="affiliate-redirect"),
    path("links/<slug:short_code>/click/", RecordAffiliateClickView.as_view(), name="affiliate-link-click"),
    path("", include(router.urls)),
]
