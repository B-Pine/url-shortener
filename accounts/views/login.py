from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.views import TokenObtainPairView

from accounts.services.hashing import password_hash_slot
from accounts.throttles import FailedLoginThrottle, LoginIPThrottle, LoginUsernameThrottle
from core.observability.security_logs import hash_username, log_security_event

LOGIN_THROTTLES = [LoginIPThrottle, LoginUsernameThrottle]


class LoginView(TokenObtainPairView):
    """SimpleJWT's login, limited by failed attempts only: 5/min per IP and
    10/hour per username.

    Each limit reserves a slot before the password check (see
    FailedLoginThrottle). A wrong password keeps its slots; anything else gives
    them back, so many people behind one IP can all log in, and spamming
    successful logins requires a valid password. Counts live in Redis, shared
    by every process.
    """

    throttle_classes = LOGIN_THROTTLES
    login_slots: list[FailedLoginThrottle]

    def check_throttles(self, request):
        """Reserve a slot in each limit, in order: per IP, then per username.

        Unlike DRF's version, stop at the first refusal and give back the slots
        already taken, so a refused request never uses up a limit.
        """
        self.login_slots = []
        for throttle in self.get_throttles():
            if not throttle.allow_request(request, self):
                self.release_login_slots()
                self.throttled(request, throttle.wait())
            self.login_slots.append(throttle)

    def release_login_slots(self):
        for throttle in self.login_slots:
            throttle.release()
        self.login_slots = []

    def post(self, request, *args, **kwargs):
        wrong_password = False
        try:
            # Order: per-IP and per-username slots (check_throttles), then a
            # hash slot, then Argon2. A busy 503 gives the login slots back.
            with password_hash_slot(request):
                return super().post(request, *args, **kwargs)
        except AuthenticationFailed:
            wrong_password = True  # the slots stay taken: that's what the limits count
            username = request.data.get("username") if hasattr(request.data, "get") else None
            log_security_event(
                "login_failed",
                request,
                status=401,
                username_hash=hash_username(username) if isinstance(username, str) else None,
            )
            raise
        finally:
            # Right password, bad input (400), busy (503) or an error: no failed guess.
            if not wrong_password:
                self.release_login_slots()
