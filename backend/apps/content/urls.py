from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import (
    ContentDraftViewSet,
    ContentTemplateViewSet,
    MediaAssetViewSet,
    ValidateTamilView,
    VideoProjectViewSet,
)

router = DefaultRouter()
router.register("templates", ContentTemplateViewSet, basename="content-template")
router.register("drafts", ContentDraftViewSet, basename="content-draft")
router.register("video-projects", VideoProjectViewSet, basename="video-project")
router.register("assets", MediaAssetViewSet, basename="media-asset")

urlpatterns = [
    path("validate-tamil/", ValidateTamilView.as_view(), name="validate-tamil"),
    path("", include(router.urls)),
]
