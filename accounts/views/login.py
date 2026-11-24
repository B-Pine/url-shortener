from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.views import TokenObtainPairView

from accounts.throttles import LoginIPThrottle, LoginUsernameThrottle

LOGIN_THROTTLES = [LoginIPThrottle, LoginUsernameThrottle]


class LoginView(TokenObtainPairView):
    """SimpleJWT's login, limited to 5 attempts per minute per client IP.

    Slows down password guessing; failed and successful attempts both count.
    Counts live in Django's cache: today the per-process memory cache, so
    with several Gunicorn workers each keeps its own count. Moving the cache
    to Redis in Module 8 makes the limit shared across processes.
    """

    throttle_classes = LOGIN_THROTTLES

    def post(self, request, *args, **kwargs):
        try:
            return super().post(request, *args, **kwargs)
        except AuthenticationFailed:
            for throttle_class in LOGIN_THROTTLES:
                throttle_class().record_failure(request, self)
            raise
