from django.core.cache import cache
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User

PASSWORD = "S3cure-pass-123"


class LogoutTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        User.objects.create_user(username="ana", email="ana@example.com", password=PASSWORD)

    def setUp(self):
        cache.clear()
        response = self.client.post(
            reverse("auth-login"), {"username": "ana", "password": PASSWORD}, format="json"
        )
        self.refresh = response.data["refresh"]

    def post(self, name, token):
        return self.client.post(reverse(name), {"refresh": token}, format="json")

    def test_logout_blacklists_the_refresh_token(self):
        self.assertEqual(self.post("auth-logout", self.refresh).status_code, status.HTTP_200_OK)

        response = self.post("auth-refresh", self.refresh)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_logout_twice_is_rejected(self):
        self.post("auth-logout", self.refresh)

        response = self.post("auth-logout", self.refresh)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_refresh_does_not_rotate_the_refresh_token(self):
        first = self.post("auth-refresh", self.refresh)
        second = self.post("auth-refresh", self.refresh)

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertNotIn("refresh", first.data)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
