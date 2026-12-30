from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import (
    AutomationJobViewSet,
    PublishedPostViewSet,
    PublishingSlotViewSet,
    ScheduledPostViewSet,
    WorkerTickView,
)

router = DefaultRouter()
router.register("slots", PublishingSlotViewSet, basename="publishing-slot")
router.register("jobs", AutomationJobViewSet, basename="automation-job")
router.register("scheduled-posts", ScheduledPostViewSet, basename="scheduled-post")
router.register("published-posts", PublishedPostViewSet, basename="published-post")

urlpatterns = [
    path("worker/tick/", WorkerTickView.as_view(), name="worker-tick"),
    path("", include(router.urls)),
]
