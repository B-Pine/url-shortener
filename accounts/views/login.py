from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.views import TokenObtainPairView


class LoginView(TokenObtainPairView):
    """SimpleJWT's login, limited to 5 attempts per minute per client IP.

    Slows down password guessing; failed and successful attempts both count.
    Counts live in Django's cache: today the per-process memory cache, so
    with several Gunicorn workers each keeps its own count. Moving the cache
    to Redis in Module 8 makes the limit shared across processes.
    """

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"
