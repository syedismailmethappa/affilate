from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import (
    AutomationJobViewSet,
    PublishedPostViewSet,
    PublishingSlotViewSet,
    ScheduledPostViewSet,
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
    path("worker/tick/", WorkerTickView.as_view(), name="worker-tick"),
    path("worker/claim/", WorkerClaimView.as_view(), name="worker-claim"),
    path("worker/heartbeat/", WorkerHeartbeatView.as_view(), name="worker-heartbeat"),
    path("worker/complete/", WorkerCompleteView.as_view(), name="worker-complete"),
    path("worker/fail/", WorkerFailView.as_view(), name="worker-fail"),
    path("worker/mark-dispatched/", WorkerMarkDispatchedView.as_view(), name="worker-mark-dispatched"),
    path("", include(router.urls)),
]
