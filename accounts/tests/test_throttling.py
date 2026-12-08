from django.conf import settings
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from accounts.throttles import LoginIPThrottle

PASSWORD = "S3cure-pass-123"


def login(client, username, password, **extra):
    return client.post(
        reverse("auth-login"), {"username": username, "password": password}, format="json", **extra
    )


class LoginIPThrottleTests(APITestCase):
    def setUp(self):
        cache.clear()

    def test_sixth_failed_attempt_within_a_minute_is_429(self):
        for _ in range(5):
            self.assertEqual(
                login(self.client, "nobody", "wrong").status_code, status.HTTP_401_UNAUTHORIZED
            )

        response = login(self.client, "nobody", "wrong")

        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertIn("Retry-After", response)

    def test_successful_logins_from_one_ip_are_not_limited(self):
        for i in range(6):
            User.objects.create_user(
                username=f"student{i}", email=f"student{i}@example.com", password=PASSWORD
            )

        for i in range(6):
            with self.subTest(user=i):
                response = login(self.client, f"student{i}", PASSWORD)
                self.assertEqual(response.status_code, status.HTTP_200_OK)

    @override_settings(REST_FRAMEWORK={**settings.REST_FRAMEWORK, "NUM_PROXIES": 0})
    def test_spoofed_forwarded_for_header_does_not_reset_the_limit(self):
        for i in range(5):
            login(self.client, "nobody", "wrong", HTTP_X_FORWARDED_FOR=f"203.0.113.{i}")

        response = login(self.client, "nobody", "wrong", HTTP_X_FORWARDED_FOR="203.0.113.99")

        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_other_endpoints_are_not_throttled(self):
        for _ in range(6):
            login(self.client, "nobody", "wrong")

        response = self.client.post(
            reverse("auth-register"),
            {"username": "ana", "email": "ana@example.com", "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)


class LoginUsernameThrottleTests(APITestCase):
    def setUp(self):
        cache.clear()

    def attempt(self, ip, username="victim"):
        return login(self.client, username, "wrong", REMOTE_ADDR=ip)

    def test_eleventh_failure_on_one_account_from_different_ips_is_429(self):
        for i in range(10):
            self.assertEqual(self.attempt(f"10.0.0.{i}").status_code, status.HTTP_401_UNAUTHORIZED)

        response = self.attempt("10.0.0.99")

        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_username_case_does_not_give_extra_attempts(self):
        for i in range(10):
            self.attempt(f"10.0.0.{i}")

        response = self.attempt("10.0.0.99", username="VICTIM")

        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_other_accounts_are_not_affected(self):
        for i in range(10):
            self.attempt(f"10.0.0.{i}")

        response = self.attempt("10.0.0.99", username="someone-else")

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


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

        response = self.register("real", PASSWORD)

        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)


class MalformedLoginTests(APITestCase):
    """Bad input must be a clean 400, never a 500 from the throttles."""

    def setUp(self):
        cache.clear()

    def test_missing_username_is_400(self):
        response = self.client.post(reverse("auth-login"), {"password": "x"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_json_list_body_is_400(self):
        response = self.client.post(reverse("auth-login"), ["not", "an", "object"], format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class LoginSlotTests(APITestCase):
    """Slots are reserved before the password check and only failures keep them."""

    def setUp(self):
        cache.clear()

    def test_refused_attempts_do_not_use_up_the_username_limit(self):
        for _ in range(5):
            login(self.client, "victim", "wrong", REMOTE_ADDR="10.0.0.1")
        for _ in range(6):  # refused per IP, before the username limit is touched
            self.assertEqual(
                login(self.client, "victim", "wrong", REMOTE_ADDR="10.0.0.1").status_code,
                status.HTTP_429_TOO_MANY_REQUESTS,
            )

        # Only the 5 real failures count, so 5 more checks are still allowed.
        for i in range(5):
            response = login(self.client, "victim", "wrong", REMOTE_ADDR=f"10.0.1.{i}")
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_retry_after_is_the_time_left_in_the_window(self):
        throttle = LoginIPThrottle()
        throttle.now = 125.0  # 5 seconds into the window that started at 120

        self.assertEqual(throttle.wait(), 55.0)
