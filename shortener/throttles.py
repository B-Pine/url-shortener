import logging

from rest_framework.throttling import SimpleRateThrottle

from config.dependencies import REDIS_ERRORS

logger = logging.getLogger(__name__)


class RedirectRateThrottle(SimpleRateThrottle):
    """Per-IP limit on the public redirect (300/min): stops code scanning and
    click inflation. High enough for a link shared across one campus NAT."""

    scope = "redirect"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


def redirect_wait(request):
    """None if this visit is allowed, otherwise the seconds to wait.

    Fails open: if Redis is down the visit is allowed, because the redirect
    keeps working without Redis (cache and click queue fall back to Postgres).
    """
    throttle = RedirectRateThrottle()
    try:
        if throttle.allow_request(request, None):
            return None
    except REDIS_ERRORS:
        logger.warning("Redirect rate limit unavailable; allowing the visit.", exc_info=True)
        return None
    return throttle.wait() or 1
