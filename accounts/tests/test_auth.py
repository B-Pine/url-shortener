from django.core.cache import cache
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User

PASSWORD = "S3cure-pass-123"


class JWTAuthTests(APITestCase):
    def setUp(self):
        cache.clear()  # login is throttled per IP; each test starts with a fresh count

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="ana", email="ana@example.com", password=PASSWORD
        )

    def login(self, password=PASSWORD):
        return self.client.post(
            reverse("auth-login"), {"username": "ana", "password": password}, format="json"
        )

    def test_login_returns_access_and_refresh(self):
        response = self.login()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)

    def test_login_with_wrong_password_is_401(self):
        response = self.login(password="wrong-password")

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_refresh_returns_new_access_token(self):
        refresh = self.login().data["refresh"]

        response = self.client.post(reverse("auth-refresh"), {"refresh": refresh}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)

    def test_api_without_token_is_401_with_bearer_challenge(self):
        response = self.client.get(reverse("shorturl-list"))

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertTrue(response["WWW-Authenticate"].startswith("Bearer"))

    def test_api_with_bearer_token_is_200(self):
        access = self.login().data["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")

        response = self.client.get(reverse("shorturl-list"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_password_change_revokes_existing_tokens(self):
        access = self.login().data["access"]
        self.user.set_password("An0ther-pass-456")
        self.user.save()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")

        response = self.client.get(reverse("shorturl-list"))

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
