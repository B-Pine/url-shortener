from rest_framework.throttling import SimpleRateThrottle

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
