from rest_framework import generics
from rest_framework.permissions import AllowAny

from ..serializers import RegisterSerializer


class RegisterView(generics.CreateAPIView):
    """Public sign-up."""

    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]
    authentication_classes = []
