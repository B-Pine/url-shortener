from rest_framework.exceptions import AuthenticationFailed
from rest_framework.throttling import AnonRateThrottle
from rest_framework_simplejwt.views import TokenObtainPairView

from accounts.throttles import LoginIPThrottle, LoginUsernameThrottle
from core.observability.security_logs import hash_username, log_security_event

LOGIN_THROTTLES = [LoginIPThrottle, LoginUsernameThrottle]


class LoginView(TokenObtainPairView):
    """SimpleJWT's login.

    Slows down password guessing; failed and successful attempts both count.
    Counts live in Django's cache: today the per-process memory cache, so
    with several Gunicorn workers each keeps its own count. Moving the cache
    to Redis in Module 8 makes the limit shared across processes.
    """

    throttle_classes = [AnonRateThrottle, *LOGIN_THROTTLES]

    def post(self, request, *args, **kwargs):
        try:
            return super().post(request, *args, **kwargs)
        except AuthenticationFailed:
            for throttle_class in LOGIN_THROTTLES:
                throttle_class().record_failure(request, self)
            username = request.data.get("username") if hasattr(request.data, "get") else None
            log_security_event(
                "login_failed",
                request,
                status=401,
                username_hash=hash_username(username) if isinstance(username, str) else None,
            )
            raise
