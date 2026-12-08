from rest_framework import generics
from rest_framework.permissions import AllowAny
from rest_framework.throttling import ScopedRateThrottle

from accounts.serializers import RegisterSerializer
from accounts.services.hashing import password_hash_slot


class RegisterView(generics.CreateAPIView):
    """Public sign-up.

    Limited to 10 sign-ups per hour per IP,
    so scripts can't multiply the Free quota by creating accounts.
    """

    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "register"

    def perform_create(self, serializer):
        # Sign-up hashes the new password: same per-process cap as login, so
        # a sign-up flood from many IPs can't starve redirects either.
        with password_hash_slot(self.request):
            serializer.save()
