import logging
import time

from core.client_ip import get_client_ip
from core.observability.metrics import HTTP_LATENCY, HTTP_REQUESTS, method_label

logger = logging.getLogger(__name__)

# Docker probes /health every few seconds and Prometheus scrapes /metrics:
# logging or counting them would burry real traffics.
QUIET_PATHS = {"/health", "/health/", "/metrics"}


class RequestLoggingMiddleware:
    """Logs and counts each request: method, view, status, duration, client IP.

    Logs request.path, never the query string, headers or body: those can carry
    tokens, passwords or personal data. Metrics use the view's name instead of
    the path, so they don't grow one series per short code.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start = time.perf_counter()
        response = self.get_response(request)
        if request.path in QUIET_PATHS:
            return response

        duration = time.perf_counter() - start
        match = request.resolver_match
        view = match.view_name if match and match.view_name else "unmatched"
        method = method_label(request.method)
        HTTP_REQUESTS.labels(method, view, str(response.status_code)).inc()
        HTTP_LATENCY.labels(method, view).observe(duration)

        duration_ms = round(duration * 1000, 1)
        logger.info(
            "%s %s %s %.1fms",
            request.method,
            request.path,
            response.status_code,
            duration_ms,
            extra={
                "method": request.method,
                "path": request.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
                "client_ip": get_client_ip(request),
            },
        )
        return response
