from rest_framework.exceptions import AuthenticationFailed
from rest_framework.throttling import AnonRateThrottle
from rest_framework_simplejwt.views import TokenObtainPairView

from accounts.throttles import LoginIPThrottle, LoginUsernameThrottle
from core.observability.security_logs import hash_username, log_security_event

LOGIN_THROTTLES = [LoginIPThrottle, LoginUsernameThrottle]


class LoginView(TokenObtainPairView):
    """SimpleJWT's login with three limits.

    The general anonymous limit (60/min per IP) counts every attempt. The
    login limits count failed attempts only (5/min per IP, 10/hour per
    username): the throttles check before the view runs, and a rejected
    password is recorded here. Counts live in Redis, shared by every process.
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
