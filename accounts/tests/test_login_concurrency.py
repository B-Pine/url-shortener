import threading
import time
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework.test import APIClient

# Long enough that every thread is inside the "password check" at the same
# time, like Argon2 under load; short enough to keep the suite fast.
HASH_SECONDS = 0.3


class ConcurrentLoginTests(SimpleTestCase):
    """The reviewer's load test (Finding 1), in miniature: many wrong passwords
    from one IP at the same moment. Production rates are used (5/min per IP),
    never the relaxed test rates, because relaxed rates hide this bug."""

    def setUp(self):
        cache.clear()
        self.checks = 0
        self.lock = threading.Lock()

    def slow_failed_authenticate(self, **credentials):
        with self.lock:
            self.checks += 1
        time.sleep(HASH_SECONDS)
        return None  # wrong password

    def fire(self, count, username=lambda i: "nobody"):
        barrier = threading.Barrier(count)
        statuses = []

        def one_attempt(i):
            client = APIClient()
            barrier.wait()  # release every thread at once
            response = client.post(
                reverse("auth-login"),
                {"username": username(i), "password": "wrong"},
                format="json",
            )
            statuses.append(response.status_code)

        threads = [threading.Thread(target=one_attempt, args=(i,)) for i in range(count)]
        with mock.patch(
            "rest_framework_simplejwt.serializers.authenticate", self.slow_failed_authenticate
        ):
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        return statuses

    def test_simultaneous_wrong_passwords_check_at_most_five(self):
        statuses = self.fire(20)

        self.assertEqual(self.checks, 5)
        self.assertEqual(statuses.count(401), 5)
        self.assertEqual(statuses.count(429), 15)

    def test_every_simultaneous_failure_is_counted(self):
        self.fire(5)

        # All five failures were recorded, so the next attempt is refused.
        response = APIClient().post(
            reverse("auth-login"), {"username": "nobody", "password": "wrong"}, format="json"
        )
        self.assertEqual(response.status_code, 429)
