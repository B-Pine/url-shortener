import logging

from rest_framework.exceptions import APIException, PermissionDenied, Throttled
from rest_framework.views import exception_handler
from rest_framework_simplejwt.exceptions import InvalidToken

from core.dependencies import REDIS_ERRORS
from core.observability.security_logs import log_security_event

logger = logging.getLogger(__name__)


class DependencyUnavailable(APIException):
    status_code = 503
    default_detail = "A required service is temporarily unavailable. Please retry shortly."
    default_code = "service_unavailable"


def _log_security_event(exc, context):
    request = context.get("request")
    if request is None:
        return
    if isinstance(exc, Throttled):
        log_security_event("rate_limited", request, status=429, retry_after=exc.wait)
    elif isinstance(exc, InvalidToken):
        log_security_event("invalid_token", request, status=401)
    elif isinstance(exc, PermissionDenied):
        log_security_event("permission_denied", request, status=403, code=exc.default_code)


def custom_exception_handler(exc, context):
    if isinstance(exc, REDIS_ERRORS):
        # Fail closed: rate limits live in Redis, so throttled endpoints refuse
        # with 503 rather than run without limits (or crash with a 500).
        logger.error("Redis unavailable during an API request.", exc_info=exc)
        exc = DependencyUnavailable()

    _log_security_event(exc, context)
    response = exception_handler(exc, context)
    if response is None:
        return None

    if isinstance(response.data, dict) and "detail" in response.data:
        message, errors = response.data["detail"], None
    else:
        message, errors = "Validation failed.", response.data

    response.data = {"status_code": response.status_code, "message": message, "errors": errors}
    return response
