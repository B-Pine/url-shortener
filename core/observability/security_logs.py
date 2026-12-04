import hashlib
import logging

from core.client_ip import get_client_ip
from core.observability.metrics import SECURITY_EVENTS

security_logger = logging.getLogger("security")


def hash_username(username):
    """Same account, same hash, so attacks on one account can be grouped without
    writing usernames (personal data) into the logs."""
    return hashlib.sha256(username.strip().lower().encode()).hexdigest()


def log_security_event(event, request, **fields):
    """A WARNING on the "security" logger with who/where context.

    Never pass passwords, tokens, cookies, headers or request bodies.
    """
    SECURITY_EVENTS.labels(event).inc()
    user = getattr(request, "user", None)
    security_logger.warning(
        event,
        extra={
            "event": event,
            "client_ip": get_client_ip(request),
            "method": request.method,
            "path": request.path,
            "user_id": user.pk if user is not None and user.is_authenticated else None,
            **fields,
        },
    )
