import logging
import time

from config.client_ip import get_client_ip

logger = logging.getLogger(__name__)

# Probed every few seconds by Docker; logging them would bury real traffic.
QUIET_PATHS = {"/health", "/health/"}


class RequestLoggingMiddleware:
    """Logs one line per request: method, path, status, duration and client IP.

    Logs request.path, never the query string, headers or body: those can carry
    tokens, passwords or personal data.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start = time.perf_counter()
        response = self.get_response(request)
        if request.path not in QUIET_PATHS:
            duration_ms = round((time.perf_counter() - start) * 1000, 1)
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
