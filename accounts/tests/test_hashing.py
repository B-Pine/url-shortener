from django.core.cache import cache
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from accounts.services.hashing import HASH_SLOTS

PASSWORD = "S3cure-pass-123"


class HashSlotTests(APITestCase):
    """While this process is already hashing, login and sign-up answer 503."""

    def setUp(self):
        cache.clear()

    def login(self, password="wrong"):
        return self.client.post(
            reverse("auth-login"), {"username": "ana", "password": password}, format="json"
        )

    def while_busy(self, action):
        self.assertTrue(HASH_SLOTS.acquire(blocking=False))  # another request is hashing
        try:
            return action()
        finally:
            HASH_SLOTS.release()

    def test_busy_login_is_503_with_retry_after(self):
        with self.assertLogs("security", level="WARNING") as logs:
            response = self.while_busy(self.login)

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response["Retry-After"], "1")
        self.assertEqual(response.data["status_code"], 503)
        self.assertIn("hashing_busy", logs.output[0])

    def test_busy_logins_do_not_use_up_the_login_limits(self):
        for _ in range(6):
            self.while_busy(self.login)

        # No password was checked, so all 5 failed attempts are still available.
        for _ in range(5):
            self.assertEqual(self.login().status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.login().status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_slot_is_free_again_after_a_failed_login(self):
        self.login()

        self.assertTrue(HASH_SLOTS.acquire(blocking=False))
        HASH_SLOTS.release()

    def test_login_works_when_a_slot_is_free(self):
        User.objects.create_user(username="ana", email="ana@example.com", password=PASSWORD)

        self.assertEqual(self.login(PASSWORD).status_code, status.HTTP_200_OK)

    def test_busy_sign_up_is_503_and_creates_nobody(self):
        def register():
            return self.client.post(
                reverse("auth-register"),
                {"username": "ana", "email": "ana@example.com", "password": PASSWORD},
                format="json",
            )

        with self.assertLogs("security", level="WARNING"):
            response = self.while_busy(register)

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertFalse(User.objects.filter(username="ana").exists())
