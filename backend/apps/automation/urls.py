from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import (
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

router = DefaultRouter()
router.register("slots", PublishingSlotViewSet, basename="publishing-slot")
router.register("jobs", AutomationJobViewSet, basename="automation-job")
router.register("scheduled-posts", ScheduledPostViewSet, basename="scheduled-post")
router.register("published-posts", PublishedPostViewSet, basename="published-post")

urlpatterns = [
    path("free-tier/", FreeTierStatusView.as_view(), name="free-tier-status"),
    path("autopilot-v6/", AutopilotV6StatusView.as_view(), name="autopilot-v6-status"),
    path("autopilot-v6/configure/", AutopilotV6ConfigureView.as_view(), name="autopilot-v6-configure"),
    path("autopilot-v6/authorize-live/", AutopilotV6AuthorizeLiveView.as_view(), name="autopilot-v6-authorize-live"),
    path("autopilot-v6/run-cycle/", AutopilotV6RunCycleView.as_view(), name="autopilot-v6-run-cycle"),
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
