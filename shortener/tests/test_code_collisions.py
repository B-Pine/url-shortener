from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from shortener.models import ShortURL


class CodeAliasCollisionTests(APITestCase):
    """Simulates the race the namespace check can't fully rule out."""

    def setUp(self):
        owner = User.objects.create_user(
            username="pat", email="pat@example.com", tier=User.Tier.PREMIUM
        )
        # Bypass validation on purpose: one URL's code equals another's alias.
        self.by_code = ShortURL.objects.create(
            original_url="https://code.example", short_code="clash12", owner=owner
        )
        ShortURL.objects.create(
            original_url="https://alias.example",
            short_code="other12",
            custom_alias="clash12",
            owner=owner,
        )
        self.client.force_authenticate(owner)

    def test_redirect_prefers_the_short_code(self):
        response = self.client.get(reverse("redirect", args=["clash12"]))

        self.assertEqual(response.status_code, status.HTTP_302_FOUND)
        self.assertEqual(response["Location"], "https://code.example")

    def test_api_detail_prefers_the_short_code(self):
        response = self.client.get(reverse("shorturl-detail", args=["clash12"]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["original_url"], "https://code.example")
