from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import (
    BackgroundPresetListView,
    ContentDraftViewSet,
    ContentTemplateViewSet,
    MediaAssetViewSet,
    MotionStyleListView,
    MusicTrackDeleteView,
    MusicTrackListView,
    MusicTrackUploadView,
    StudioRecoverPendingReelsView,
    StudioRenderImageView,
    StudioRenderReelView,
    StudioSchedulePostView,
    StudioUgcPromptView,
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
    path("studio/render-image/", StudioRenderImageView.as_view(), name="studio-render-image"),
    path("studio/render-reel/", StudioRenderReelView.as_view(), name="studio-render-reel"),
    path("studio/recover-pending-reels/", StudioRecoverPendingReelsView.as_view(), name="studio-recover-pending-reels"),
    path("studio/ugc-prompt/", StudioUgcPromptView.as_view(), name="studio-ugc-prompt"),
    path("studio/schedule-post/", StudioSchedulePostView.as_view(), name="studio-schedule-post"),
    path("music-tracks/", MusicTrackListView.as_view(), name="music-track-list"),
    path("music-tracks/upload/", MusicTrackUploadView.as_view(), name="music-track-upload"),
    path("music-tracks/<uuid:pk>/", MusicTrackDeleteView.as_view(), name="music-track-delete"),
    path("backgrounds/", BackgroundPresetListView.as_view(), name="background-preset-list"),
    path("motions/", MotionStyleListView.as_view(), name="motion-style-list"),
    path("", include(router.urls)),
]
