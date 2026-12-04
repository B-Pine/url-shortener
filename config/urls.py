from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import SimpleRouter

from accounts.views import UserModerationViewSet
from core.health import health_view
from core.observability.metrics_view import metrics_view
from shortener.views import ModerationURLViewSet, redirect_view

moderation = SimpleRouter()
moderation.register("urls", ModerationURLViewSet, basename="moderation-url")
moderation.register("users", UserModerationViewSet, basename="moderation-user")

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/auth/", include("accounts.urls")),
    path("api/v1/moderation/", include(moderation.urls)),
    path("api/v1/", include("shortener.urls")),
    path("api/v1/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/v1/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("health", health_view, name="health"),
    path("health/", health_view),
    path("metrics", metrics_view, name="metrics"),
    path("<str:short_code>/", redirect_view, name="redirect"),
]
