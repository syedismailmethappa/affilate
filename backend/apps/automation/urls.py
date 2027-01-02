from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import (
    AuthorizedMediaLibraryView,
    AuthorizedMediaToggleView,
    AutomationHealthTestView,
    AutomationHealthView,
    AutomationJobViewSet,
    AutopilotV6AuthorizeLiveView,
    AutopilotV6ConfigureView,
    AutopilotV6RunCycleView,
    AutopilotV6StatusView,
    DailyCampaignStatusView,
    FreeTierStatusView,
    PublishedPostViewSet,
    PublishingSlotViewSet,
    RunDailyPreparationView,
    ScheduledPostViewSet,
    SendDailyReportView,
    WorkerClaimView,
    WorkerCompleteView,
    WorkerFailView,
    WorkerHeartbeatView,
    WorkerMarkDispatchedView,
    WorkerTickView,
)

from .organic_views import (
    OrganicAnalyticsView,
    OrganicConfigureView,
    OrganicGenerateView,
    OrganicPostDetailView,
    OrganicPostDryRunView,
    OrganicPostRegenerateView,
    OrganicPostRetryView,
    OrganicPostSkipView,
    OrganicQueueView,
    OrganicRunCycleView,
    OrganicStatusView,
)

router = DefaultRouter()
router.register("slots", PublishingSlotViewSet, basename="publishing-slot")
router.register("jobs", AutomationJobViewSet, basename="automation-job")
router.register("scheduled-posts", ScheduledPostViewSet, basename="scheduled-post")
router.register("published-posts", PublishedPostViewSet, basename="published-post")

urlpatterns = [
    path("health/", AutomationHealthView.as_view(), name="automation-health"),
    path("health/test/", AutomationHealthTestView.as_view(), name="automation-health-test"),
    path("media-library/", AuthorizedMediaLibraryView.as_view(), name="authorized-media-library"),
    path("media-library/<str:asset_id>/toggle/", AuthorizedMediaToggleView.as_view(), name="authorized-media-toggle"),
    path("free-tier/", FreeTierStatusView.as_view(), name="free-tier-status"),
    path("autopilot-v6/", AutopilotV6StatusView.as_view(), name="autopilot-v6-status"),
    path("autopilot-v6/configure/", AutopilotV6ConfigureView.as_view(), name="autopilot-v6-configure"),
    path("autopilot-v6/authorize-live/", AutopilotV6AuthorizeLiveView.as_view(), name="autopilot-v6-authorize-live"),
    path("autopilot-v6/run-cycle/", AutopilotV6RunCycleView.as_view(), name="autopilot-v6-run-cycle"),
    path("organic/status/", OrganicStatusView.as_view(), name="organic-status"),
    path("organic/configure/", OrganicConfigureView.as_view(), name="organic-configure"),
    path("organic/generate/", OrganicGenerateView.as_view(), name="organic-generate"),
    path("organic/run-cycle/", OrganicRunCycleView.as_view(), name="organic-run-cycle"),
    path("organic/queue/", OrganicQueueView.as_view(), name="organic-queue"),
    path("organic/analytics/", OrganicAnalyticsView.as_view(), name="organic-analytics"),
    path("organic/posts/<str:post_id>/preview/", OrganicPostDetailView.as_view(), name="organic-post-preview"),
    path("organic/posts/<str:post_id>/dry-run/", OrganicPostDryRunView.as_view(), name="organic-post-dry-run"),
    path("organic/posts/<str:post_id>/retry/", OrganicPostRetryView.as_view(), name="organic-post-retry"),
    path("organic/posts/<str:post_id>/regenerate/", OrganicPostRegenerateView.as_view(), name="organic-post-regenerate"),
    path("organic/posts/<str:post_id>/skip/", OrganicPostSkipView.as_view(), name="organic-post-skip"),
    path("campaign/", DailyCampaignStatusView.as_view(), name="daily-campaign-status"),
    path("campaign/prepare/", RunDailyPreparationView.as_view(), name="daily-campaign-prepare"),
    path("campaign/daily-report/", SendDailyReportView.as_view(), name="daily-campaign-report"),
    path("worker/tick/", WorkerTickView.as_view(), name="worker-tick"),
    path("worker/claim/", WorkerClaimView.as_view(), name="worker-claim"),
    path("worker/heartbeat/", WorkerHeartbeatView.as_view(), name="worker-heartbeat"),
    path("worker/complete/", WorkerCompleteView.as_view(), name="worker-complete"),
    path("worker/fail/", WorkerFailView.as_view(), name="worker-fail"),
    path("worker/mark-dispatched/", WorkerMarkDispatchedView.as_view(), name="worker-mark-dispatched"),
    path("", include(router.urls)),
]
