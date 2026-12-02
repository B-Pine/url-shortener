from rest_framework_simplejwt.views import TokenBlacklistView, TokenRefreshView

from accounts.throttles import RefreshThrottle


class RefreshView(TokenRefreshView):
    """SimpleJWT's refresh, limited per user (see RefreshThrottle)."""

    throttle_classes = [RefreshThrottle]


class LogoutView(TokenBlacklistView):
    """SimpleJWT's logout (blacklists the refresh token), limited per user."""

    throttle_classes = [RefreshThrottle]
