from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.views import TokenObtainPairView

from accounts.throttles import LoginIPThrottle, LoginUsernameThrottle
from core.observability.security_logs import hash_username, log_security_event

LOGIN_THROTTLES = [LoginIPThrottle, LoginUsernameThrottle]


class LoginView(TokenObtainPairView):
    """SimpleJWT's login, limited by failed attempts only: 5/min per IP and
    10/hour per username.

    The throttles check before the view runs, and a rejected password is
    recorded here. Successful logins aren't counted, so many people behind one
    IP can all log in; spamming successful logins requires a valid password.
    Counts live in Redis, shared by every process.
    """

    throttle_classes = LOGIN_THROTTLES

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
