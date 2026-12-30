from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import (
    CommissionViewSet,
    DashboardSummaryView,
    NotificationChannelViewSet,
    NotificationViewSet,
)

router = DefaultRouter()
router.register("commissions", CommissionViewSet, basename="commission")
router.register("notifications", NotificationViewSet, basename="notification")
router.register("notification-channels", NotificationChannelViewSet, basename="notification-channel")

urlpatterns = [
    path("summary/", DashboardSummaryView.as_view(), name="dashboard-summary"),
    path("", include(router.urls)),
]
