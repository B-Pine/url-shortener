from rest_framework.throttling import SimpleRateThrottle
from rest_framework_simplejwt.exceptions import TokenBackendError
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.state import token_backend

from core.observability.security_logs import hash_username


class FailedLoginThrottle(SimpleRateThrottle):
    """Base for login limits that count failed attempts only, safe under concurrency.

    Each attempt reserves a slot with Redis INCR *before* the password is
    checked. INCR is one atomic command, so 200 requests arriving together get
    200 different numbers and only the first `num_requests` go on to Argon2.
    LoginView gives the slot back (release) when the password was right or the
    check never ran; a wrong password keeps it. The count is "failed checks +
    checks in progress", so it can never pass the limit.

    Fixed window: the key ends with the window number (time // duration), so
    every window starts at zero. Trade-off: up to 2x the limit across a window
    edge (5 at 10:00:59, 5 more at 10:01:00). An atomic sliding window would
    need a Redis sorted set and a Lua script.
    """

    key: str | None

    def allow_request(self, request, view):
        if self.rate is None:  # pragma: no cover  (defensive: every scope has a rate)
            return True
        base_key = self.get_cache_key(request, view)
        if base_key is None:
            self.key = None
            return True
        self.now = self.timer()
        self.key = f"{base_key}:{int(self.now // self.duration)}"
        # add() creates the counter only if it's missing. The TTL outlives the
        # window, so a slot taken near the window's end can still be released.
        self.cache.add(self.key, 0, self.duration * 2)
        if self.cache.incr(self.key) > self.num_requests:
            self.release()
            return self.throttle_failure()
        return True

    def release(self):
        """Give the reserved slot back (a refused, successful or invalid attempt)."""
        if self.key is not None:
            self.cache.decr(self.key)
            self.key = None

    def wait(self):
        """Seconds until this window ends and the count starts again."""
        return self.duration - (self.now % self.duration)


class LoginIPThrottle(FailedLoginThrottle):
    """Failed logins per client IP (NUM_PROXIES decides which IP that is)."""

    scope = "login"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class LoginUsernameThrottle(FailedLoginThrottle):
    """Failed logins per account, whatever IP they come from.

    Stops guessing spread over many IPs. Trade-off: someone can use up a
    victim's attempts and block that account until the window passes
    (temporary, never a permanent lockout).
    """

    scope = "login_username"

    def get_cache_key(self, request, view):
        data = request.data if hasattr(request.data, "get") else {}
        username = data.get("username")
        if not isinstance(username, str) or not username.strip():
            return None  # nothing to key on; the per-IP limit still applies
        digest = hash_username(username)
        return self.cache_format % {"scope": self.scope, "ident": digest}


class RefreshThrottle(SimpleRateThrottle):
    """Refresh and logout: limited per user, read from the verified token.

    Everyone behind one campus IP refreshes every few minutes (5-minute access
    tokens), so a per-IP limit would lock them all out. A token whose signature
    or expiry fails has no trustworthy user, so those requests count per IP.
    """

    scope = "refresh"

    def get_cache_key(self, request, view):
        data = request.data if hasattr(request.data, "get") else {}
        token = data.get("refresh")
        try:
            payload = token_backend.decode(token, verify=True)
            ident = f"user:{payload[jwt_settings.USER_ID_CLAIM]}"
        except (TokenBackendError, KeyError, TypeError):
            ident = f"ip:{self.get_ident(request)}"
        return self.cache_format % {"scope": self.scope, "ident": ident}
