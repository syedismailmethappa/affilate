from django.urls import path
from .views import (
    CloudinaryTestView,
    FacebookPageDisconnectView,
    FacebookPagesDiscoverView,
    FacebookPageSelectView,
    InstagramAccountSelectView,
    InstagramDisconnectView,
    InstagramOAuthCallbackView,
    InstagramOAuthStartView,
    InstagramRefreshView,
    IntegrationsStatusView,
    PublishingSafeguardsView,
    TelegramTestMessageView,
)

urlpatterns = [
    path("oauth/instagram/start/", InstagramOAuthStartView.as_view(), name="ig-oauth-start"),
    path("oauth/instagram/callback/", InstagramOAuthCallbackView.as_view(), name="ig-oauth-callback"),
    path("integrations/", IntegrationsStatusView.as_view(), name="integrations-status"),
    path("instagram/select/", InstagramAccountSelectView.as_view(), name="ig-select"),
    path("instagram/refresh/", InstagramRefreshView.as_view(), name="ig-refresh"),
    path("instagram/disconnect/", InstagramDisconnectView.as_view(), name="ig-disconnect"),
    path("facebook/pages/discover/", FacebookPagesDiscoverView.as_view(), name="fb-pages-discover"),
    path("facebook/pages/select/", FacebookPageSelectView.as_view(), name="fb-pages-select"),
    path("facebook/pages/disconnect/", FacebookPageDisconnectView.as_view(), name="fb-pages-disconnect"),
    path("cloudinary/test/", CloudinaryTestView.as_view(), name="cloudinary-test"),
    path("telegram/test/", TelegramTestMessageView.as_view(), name="telegram-test"),
    path("safeguards/", PublishingSafeguardsView.as_view(), name="publishing-safeguards"),
]
