import json
import logging

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APITestCase

from accounts.models import User
from core.observability.log_format import JsonFormatter
from shortener.services.short_urls import create_short_url

PASSWORD = "S3cure-pass-123"


class JsonFormatterTests(TestCase):
    def format(self, **extra):
        record = logging.makeLogRecord(
            {"name": "test", "levelname": "WARNING", "msg": "hello %s", "args": ("world",), **extra}
        )
        return json.loads(JsonFormatter().format(record))

    def test_core_fields(self):
        entry = self.format()

        self.assertEqual(entry["level"], "WARNING")
        self.assertEqual(entry["logger"], "test")
        self.assertEqual(entry["message"], "hello world")
        self.assertIn("time", entry)

    def test_extra_fields_are_included(self):
        entry = self.format(event="login_failed", status=401)

        self.assertEqual(entry["event"], "login_failed")
        self.assertEqual(entry["status"], 401)

    def test_exception_is_included(self):
        try:
            raise ValueError("boom")
        except ValueError:
            import sys

            entry = self.format(exc_info=sys.exc_info())

        self.assertIn("ValueError: boom", entry["exception"])


class RequestLogTests(TestCase):
    def test_request_is_logged_with_fields_and_without_query_string(self):
        url = create_short_url(
            "https://example.com",
            owner=User.objects.create_user(username="ana", email="ana@example.com"),
        )

        with self.assertLogs("core.observability.middleware", level="INFO") as logs:
            self.client.get(reverse("redirect", args=[url.short_code]) + "?token=secret")

        record = logs.records[0]
        self.assertEqual(record.status, 302)
        self.assertEqual(record.path, f"/{url.short_code}/")
        self.assertNotIn("secret", record.getMessage())


class SecurityEventTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username="ana", email="ana@example.com", password=PASSWORD
        )

    def test_failed_login_is_logged_without_the_password(self):
        with self.assertLogs("security", level="WARNING") as logs:
            self.client.post(
                reverse("auth-login"),
                {"username": "Ana", "password": "wrong-pass-999"},
                format="json",
            )

        record = logs.records[0]
        self.assertEqual(record.event, "login_failed")
        self.assertEqual(len(record.username_hash), 64)
        output = JsonFormatter().format(record)
        self.assertNotIn("wrong-pass-999", output)
        self.assertNotIn("Ana", output)

    def test_invalid_token_is_logged(self):
        self.client.credentials(HTTP_AUTHORIZATION="Bearer not.a.token")

        with self.assertLogs("security", level="WARNING") as logs:
            self.client.get(reverse("shorturl-list"))

        self.assertEqual(logs.records[0].event, "invalid_token")

    def test_forbidden_is_logged_with_user_and_code(self):
        url = create_short_url("https://example.com", owner=self.user)
        self.client.force_authenticate(self.user)  # Free: analytics is Premium only

        with self.assertLogs("security", level="WARNING") as logs:
            self.client.get(reverse("url-analytics", args=[url.short_code]))

        record = logs.records[0]
        self.assertEqual(record.event, "permission_denied")
        self.assertEqual(record.user_id, self.user.pk)

    def test_throttled_request_is_logged(self):
        for _ in range(5):
            self.client.post(
                reverse("auth-login"), {"username": "x", "password": "y"}, format="json"
            )

        with self.assertLogs("security", level="WARNING") as logs:
            self.client.post(
                reverse("auth-login"), {"username": "x", "password": "y"}, format="json"
            )

        self.assertEqual(logs.records[0].event, "rate_limited")
