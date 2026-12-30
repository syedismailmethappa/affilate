from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path
from django.conf import settings


def health_check(_request):
    return JsonResponse(
        {
            "status": "ok",
            "service": "affiliatepilot-api",
            "timezone": settings.TIME_ZONE,
            "safeguards": {
                "dry_run": settings.DRY_RUN,
                "allow_live_publishing": settings.ALLOW_LIVE_PUBLISHING,
                "enable_scheduled_live_publishing": settings.ENABLE_SCHEDULED_LIVE_PUBLISHING,
                "automation_enabled": settings.AUTOMATION_ENABLED,
            },
        }
    )


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/health/", health_check, name="health-check"),
    path("api/v1/auth/", include("apps.accounts.urls")),
    path("api/v1/commerce/", include("apps.commerce.urls")),
    path("api/v1/content/", include("apps.content.urls")),
    path("api/v1/automation/", include("apps.automation.urls")),
    path("api/v1/publishing/", include("apps.publishing.urls")),
    path("api/v1/analytics/", include("apps.analytics.urls")),
]
