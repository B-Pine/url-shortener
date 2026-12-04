from rest_framework.throttling import SimpleRateThrottle
from rest_framework_simplejwt.exceptions import TokenBackendError
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.state import token_backend

from core.observability.security_logs import hash_username


class FailedLoginThrottle(SimpleRateThrottle):
    """Base for login limits that count failed attempts only.

    DRF's throttles record every request they allow. Here allow_request() only
    checks the count, and LoginView calls record_failure() after a rejected
    password, so people sharing one IP who log in correctly never use up the
    limit; only guessing does.
    """

    def allow_request(self, request, view):
        if self.rate is None:  # pragma: no cover  (defensive: every scope has a rate)
            return True
        self.key = self.get_cache_key(request, view)
        if self.key is None:
            return True
        self.now = self.timer()
        self.history = [t for t in self.cache.get(self.key, []) if t > self.now - self.duration]
        if len(self.history) >= self.num_requests:
            return self.throttle_failure()
        return True

    def record_failure(self, request, view):
        key = self.get_cache_key(request, view)
        if self.rate is None or key is None:
            return
        now = self.timer()
        history = [t for t in self.cache.get(key, []) if t > now - self.duration]
        history.insert(0, now)
        self.cache.set(key, history, self.duration)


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
