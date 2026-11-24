from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from accounts.serializers import PasswordChangeSerializer
from accounts.services.passwords import change_password


class PasswordChangeView(generics.GenericAPIView):
    """Change your password and sign out everywhere (all tokens stop working).

    Requires the current password, so a stolen access token alone can't lock
    the owner out; limited to 5 attempts per hour per user against guessing it.
    """

    serializer_class = PasswordChangeSerializer
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "password_change"

    @extend_schema(responses={204: None})
    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        change_password(request.user, serializer.validated_data["new_password"])
        return Response(status=status.HTTP_204_NO_CONTENT)
