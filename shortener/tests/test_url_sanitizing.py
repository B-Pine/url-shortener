from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User


class URLSanitizingTests(APITestCase):
    def setUp(self):
        user = User.objects.create_user(username="ana", email="ana@example.com")
        self.client.force_authenticate(user)

    def post(self, url):
        return self.client.post(reverse("shorturl-list"), {"original_url": url}, format="json")

    def test_rejects_embedded_credentials(self):
        for url in ["https://user:pass@example.com", "https://paypal.com@evil.example"]:
            with self.subTest(url=url):
                response = self.post(url)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("original_url", response.data["errors"])

    def test_rejects_control_characters(self):
        response = self.post("https://example.com/a\x07b")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("original_url", response.data["errors"])


@override_settings(ALLOWED_HOSTS=["testserver", "localhost", "127.0.0.1", ".short.example"])
class SelfLinkTests(APITestCase):
    def setUp(self):
        user = User.objects.create_user(username="ana", email="ana@example.com")
        self.client.force_authenticate(user)

    def post(self, url):
        return self.client.post(reverse("shorturl-list"), {"original_url": url}, format="json")

    def test_rejects_every_host_this_service_answers_to(self):
        for url in [
            "http://127.0.0.1:8000/abc",
            "http://localhost/abc",
            "https://go.short.example/abc",
            "http://[::1]/abc",
        ]:
            with self.subTest(url=url):
                response = self.post(url)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("original_url", response.data["errors"])

    def test_accepts_other_hosts(self):
        response = self.post("https://example.com/page")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
