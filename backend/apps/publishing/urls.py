from django.urls import path
from .views import InstagramOAuthCallbackView, InstagramOAuthStartView, PublishingSafeguardsView

urlpatterns = [
    path("oauth/instagram/start/", InstagramOAuthStartView.as_view(), name="ig-oauth-start"),
    path("oauth/instagram/callback/", InstagramOAuthCallbackView.as_view(), name="ig-oauth-callback"),
    path("safeguards/", PublishingSafeguardsView.as_view(), name="publishing-safeguards"),
]
