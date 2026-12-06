from django.urls import path

from previews.views import health_view, preview_view

urlpatterns = [
    path("health", health_view, name="health"),
    path("api/v1/preview/", preview_view, name="preview"),
]
