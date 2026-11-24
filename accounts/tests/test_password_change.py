from django.core.cache import cache
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User

OLD = "S3cure-pass-123"
NEW = "An0ther-pass-456"


class PasswordChangeTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="ana", email="ana@example.com", password=OLD)

    def setUp(self):
        cache.clear()
        self.tokens = self.login(OLD).data

    def login(self, password):
        return self.client.post(
            reverse("auth-login"), {"username": "ana", "password": password}, format="json"
        )

    def change(self, old=OLD, new=NEW):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.tokens['access']}")
        return self.client.post(
            reverse("auth-password-change"),
            {"old_password": old, "new_password": new},
            format="json",
        )

    def test_changes_password(self):
        response = self.change()

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.client.credentials()
        self.assertEqual(self.login(NEW).status_code, status.HTTP_200_OK)
        self.assertEqual(self.login(OLD).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_old_access_token_stops_working(self):
        self.change()

        response = self.client.get(reverse("shorturl-list"))  # still sends the old token

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_old_refresh_tokens_are_blacklisted_on_every_device(self):
        other_device = self.login(OLD).data["refresh"]
        self.change()
        self.client.credentials()

        for refresh in [self.tokens["refresh"], other_device]:
            with self.subTest(refresh=refresh[-8:]):
                response = self.client.post(
                    reverse("auth-refresh"), {"refresh": refresh}, format="json"
                )
                self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_wrong_current_password_is_rejected(self):
        response = self.change(old="not-my-password")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("old_password", response.data["errors"])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(OLD))

    def test_weak_new_password_is_rejected(self):
        response = self.change(new="password")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("new_password", response.data["errors"])

    def test_same_password_is_rejected(self):
        response = self.change(new=OLD)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_anonymous_is_401(self):
        response = self.client.post(
            reverse("auth-password-change"),
            {"old_password": OLD, "new_password": NEW},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
