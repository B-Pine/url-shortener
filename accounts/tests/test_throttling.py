from django.core.cache import cache
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase


class LoginThrottleTests(APITestCase):
    def setUp(self):
        cache.clear()

    def attempt(self):
        return self.client.post(
            reverse("auth-login"), {"username": "nobody", "password": "wrong"}, format="json"
        )

    def test_sixth_attempt_within_a_minute_is_429(self):
        for _ in range(5):
            self.assertEqual(self.attempt().status_code, status.HTTP_401_UNAUTHORIZED)

        response = self.attempt()

        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertIn("Retry-After", response)

    def test_other_endpoints_are_not_throttled(self):
        for _ in range(6):
            self.attempt()

        response = self.client.post(
            reverse("auth-register"),
            {"username": "ana", "email": "ana@example.com", "password": "S3cure-pass-123"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_spoofed_forwarded_for_header_does_not_reset_the_limit(self):
        for i in range(5):
            self.client.post(
                reverse("auth-login"),
                {"username": "nobody", "password": "wrong"},
                format="json",
                HTTP_X_FORWARDED_FOR=f"203.0.113.{i}",
            )

        response = self.client.post(
            reverse("auth-login"),
            {"username": "nobody", "password": "wrong"},
            format="json",
            HTTP_X_FORWARDED_FOR="203.0.113.99",
        )

        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)


class RegisterThrottleTests(APITestCase):
    def setUp(self):
        cache.clear()

    def register(self, username, password):
        return self.client.post(
            reverse("auth-register"),
            {"username": username, "email": f"{username}@example.com", "password": password},
            format="json",
        )

    def test_eleventh_sign_up_attempt_in_an_hour_is_429(self):
        for i in range(10):
            self.register(f"user{i}", "password")  # rejected as weak, but still counted

        response = self.register("real", "S3cure-pass-123")

        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
