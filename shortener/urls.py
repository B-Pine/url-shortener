from django.urls import path
from rest_framework.routers import DefaultRouter

from shortener.views.analytics import URLAnalyticsView

from .views import ShortURLViewSet

router = DefaultRouter()
router.register("urls", ShortURLViewSet, basename="shorturl")

urlpatterns = [
    path("analytics/<str:short_code>/", URLAnalyticsView.as_view(), name="url-analytics"),
    *router.urls,
]
