from django.core.cache import cache
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User

PASSWORD = "S3cure-pass-123"


class RegisterTests(APITestCase):
    def setUp(self):
        cache.clear()  # login is throttled per IP; each test starts with a fresh count

    def register(self, **overrides):
        payload = {"username": "ana", "email": "ana@example.com", "password": PASSWORD}
        payload.update(overrides)
        return self.client.post(reverse("auth-register"), payload, format="json")

    def test_creates_free_user_with_hashed_password(self):
        response = self.register()

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["tier"], User.Tier.FREE)
        self.assertNotIn("password", response.data)
        user = User.objects.get(username="ana")
        self.assertNotEqual(user.password, PASSWORD)
        self.assertTrue(user.check_password(PASSWORD))

    def test_tier_in_payload_is_ignored(self):
        response = self.register(tier=User.Tier.PREMIUM)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(User.objects.get(username="ana").tier, User.Tier.FREE)

    def test_rejects_common_password(self):
        response = self.register(password="password")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", response.data["errors"])
        self.assertFalse(User.objects.exists())

    def test_rejects_password_similar_to_username(self):
        response = self.register(
            username="johnsmith", email="johnsmith@example.com", password="johnsmith123456"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", response.data["errors"])

    def test_rejects_duplicate_email_ignoring_case(self):
        User.objects.create_user(username="other", email="ana@example.com", password=PASSWORD)

        response = self.register(email="ANA@EXAMPLE.COM")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data["errors"])

    def test_registered_user_can_log_in(self):
        self.register()

        response = self.client.post(
            reverse("auth-login"), {"username": "ana", "password": PASSWORD}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)

    def test_rejects_duplicate_username_ignoring_case(self):
        self.register(username="Alice", email="alice@example.com")

        response = self.register(username="alice", email="other@example.com")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("username", response.data["errors"])
