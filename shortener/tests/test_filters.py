from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import User
from shortener.services.short_urls import create_short_url


class StatusFilterTests(APITestCase):
    def setUp(self):
        owner = User.objects.create_user(username="ana", email="ana@example.com")
        self.live = create_short_url("https://example.com/live", owner=owner)
        self.expired = create_short_url(
            "https://example.com/old",
            owner=owner,
            expires_at=timezone.now() - timedelta(days=1),
        )
        self.client.force_authenticate(owner)

    def codes(self, status):
        response = self.client.get(reverse("shorturl-list"), {"status": status})
        return {row["short_code"] for row in response.data["results"]}

    def test_active_and_expired(self):
        self.assertEqual(self.codes("active"), {self.live.short_code})
        self.assertEqual(self.codes("expired"), {self.expired.short_code})
