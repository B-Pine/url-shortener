from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated

from accounts.models import User
from accounts.permissions import IsAdminTier
from accounts.serializers import UserTierSerializer
from core.observability.security_logs import log_security_event


@extend_schema(tags=["moderation"])
class UserModerationViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Admin tier: list users and move them between Free and Premium."""

    serializer_class = UserTierSerializer
    permission_classes = [IsAuthenticated, IsAdminTier]
    http_method_names = ["get", "patch", "head", "options"]
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["tier"]
    queryset = User.objects.order_by("id")

    def perform_update(self, serializer):
        old_tier = serializer.instance.tier
        user = serializer.save()
        log_security_event(
            "user_tier_changed",
            self.request,
            target_user_id=user.pk,
            old_tier=old_tier,
            new_tier=user.tier,
        )
