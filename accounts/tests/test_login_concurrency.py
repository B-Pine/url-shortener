import threading
import time
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.services.hashing import HASH_SLOTS

# Long enough that every thread is inside the "password check" at the same
# time, like Argon2 under load; short enough to keep the suite fast.
HASH_SECONDS = 0.3


class ConcurrentLoginTests(SimpleTestCase):
    """The reviewer's load tests (Findings 1 and 3), in miniature: many wrong
    passwords at the same moment. Production rates are used (5/min per IP),
    never the relaxed test rates, because relaxed rates hide these bugs."""

    def setUp(self):
        cache.clear()
        self.checks = 0
        self.running = 0
        self.most_at_once = 0
        self.lock = threading.Lock()

    def slow_failed_authenticate(self, **credentials):
        with self.lock:
            self.checks += 1
            self.running += 1
            self.most_at_once = max(self.most_at_once, self.running)
        time.sleep(HASH_SECONDS)
        with self.lock:
            self.running -= 1
        return None  # wrong password

    def fire(self, count, username=lambda i: "nobody", ip=lambda i: "127.0.0.1", hash_slots=None):
        barrier = threading.Barrier(count)
        statuses = []

        def one_attempt(i):
            client = APIClient()
            barrier.wait()  # release every thread at once
            response = client.post(
                reverse("auth-login"),
                {"username": username(i), "password": "wrong"},
                format="json",
                REMOTE_ADDR=ip(i),
            )
            statuses.append(response.status_code)

        threads = [threading.Thread(target=one_attempt, args=(i,)) for i in range(count)]
        slots = threading.BoundedSemaphore(hash_slots) if hash_slots else HASH_SLOTS
        with (
            mock.patch(
                "rest_framework_simplejwt.serializers.authenticate", self.slow_failed_authenticate
            ),
            mock.patch("accounts.services.hashing.HASH_SLOTS", slots),
        ):
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        return statuses

    # Finding 1 tests: enough hash slots for everyone, so only the per-IP
    # counter decides. Each test checks one layer.
    def test_simultaneous_wrong_passwords_check_at_most_five(self):
        statuses = self.fire(20, hash_slots=20)

        self.assertEqual(self.checks, 5)
        self.assertEqual(statuses.count(401), 5)
        self.assertEqual(statuses.count(429), 15)

    def test_every_simultaneous_failure_is_counted(self):
        self.fire(5, hash_slots=5)

        # All five failures were recorded, so the next attempt is refused.
        response = APIClient().post(
            reverse("auth-login"), {"username": "nobody", "password": "wrong"}, format="json"
        )
        self.assertEqual(response.status_code, 429)

    def test_flood_from_many_ips_runs_one_hash_at_a_time(self):
        """Finding 3: a new IP and username per request, so neither per-person
        limit applies. The hash slot is what keeps it to one Argon2 at once."""
        statuses = self.fire(4, username=lambda i: f"user{i}", ip=lambda i: f"10.9.0.{i}")

        self.assertEqual(self.most_at_once, 1)
        self.assertEqual(statuses.count(401), 1)
        self.assertEqual(statuses.count(503), 3)
