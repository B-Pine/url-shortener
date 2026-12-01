from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated

from accounts.permissions import IsAdminTier
from core.observability.security_logs import log_security_event
from shortener.filters import ModerationURLFilter
from shortener.models import ShortURL
from shortener.serializers import ModerationURLSerializer


@extend_schema(tags=["moderation"])
class ModerationURLViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Admin tier: every user's URLs; switch abusive links off or back on.

    No delete (deactivating is reversible) and no PUT (only is_active changes).
    """

    serializer_class = ModerationURLSerializer
    permission_classes = [IsAuthenticated, IsAdminTier]
    lookup_field = "short_code"
    http_method_names = ["get", "patch", "head", "options"]
    filter_backends = [DjangoFilterBackend]
    filterset_class = ModerationURLFilter

    def get_queryset(self):
        return ShortURL.objects.with_relations().order_by("-created_at", "-id")

    def perform_update(self, serializer):
        url = serializer.save()
        log_security_event(
            "url_moderated",
            self.request,
            short_code=url.short_code,
            owner_id=url.owner_id,
            is_active=url.is_active,
        )
