from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django_redis.exceptions import ConnectionInterrupted
from rest_framework.test import APITestCase

from core.health import CHECKS


def failing():
    raise ConnectionError("down")


class HealthTests(TestCase):
    def test_all_ok(self):
        response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}
        )

    def test_trailing_slash_works_too(self):
        self.assertEqual(self.client.get("/health/").status_code, 200)

    def test_redis_down_is_degraded_not_unavailable(self):
        with (
            patch.dict(CHECKS, {"redis": failing}),
            self.assertLogs("core.health", level="WARNING"),
        ):
            response = self.client.get(reverse("health"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "degraded")
        self.assertEqual(response.json()["checks"]["redis"], "down")

    def test_database_down_is_503(self):
        with (
            patch.dict(CHECKS, {"database": failing}),
            self.assertLogs("core.health", level="WARNING"),
        ):
            response = self.client.get(reverse("health"))

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "unavailable")

    def test_never_cached(self):
        response = self.client.get("/health")

        self.assertIn("no-cache", response["Cache-Control"])

    def test_probes_are_not_in_the_request_log(self):
        with self.assertNoLogs("core.observability.middleware", level="INFO"):
            self.client.get("/health")


class RedisDownAPITests(APITestCase):
    def test_throttled_endpoint_fails_closed_with_503(self):
        failure = ConnectionInterrupted(connection=None)
        with (
            patch.object(cache, "add", side_effect=failure),
            self.assertLogs("core.api.exceptions", level="ERROR"),
        ):
            response = self.client.post(
                reverse("auth-login"), {"username": "ana", "password": "x"}, format="json"
            )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data["status_code"], 503)
