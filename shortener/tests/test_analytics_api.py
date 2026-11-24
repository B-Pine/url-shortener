from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from shortener.models import Click
from shortener.services.short_urls import create_short_url


class URLAnalyticsAPITests(APITestCase):
    def setUp(self):
        self.premium = User.objects.create_user(
            username="pat", email="pat@example.com", tier=User.Tier.PREMIUM
        )
        self.url = create_short_url(
            "https://example.com", owner=self.premium, custom_alias="my-link"
        )
        Click.objects.create(url=self.url, country="Rwanda")

    def get(self, code, **params):
        return self.client.get(reverse("url-analytics", args=[code]), params)

    def test_anonymous_is_401(self):
        response = self.get(self.url.short_code)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_free_user_is_403_even_for_own_url(self):
        free = User.objects.create_user(username="ana", email="ana@example.com")
        own = create_short_url("https://example.org", owner=free)
        self.client.force_authenticate(free)

        response = self.get(own.short_code)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_premium_owner_gets_analytics(self):
        self.client.force_authenticate(self.premium)

        response = self.get(self.url.short_code)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["days"], 30)
        self.assertEqual(response.data["total_clicks"], 1)
        self.assertEqual(len(response.data["daily"]), 30)
        self.assertEqual(response.data["by_country"], [{"country": "Rwanda", "clicks": 1}])

    def test_alias_works_as_lookup(self):
        self.client.force_authenticate(self.premium)

        response = self.get("my-link")

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_premium_non_owner_is_404(self):
        other = User.objects.create_user(
            username="sam", email="sam@example.com", tier=User.Tier.PREMIUM
        )
        self.client.force_authenticate(other)

        response = self.get(self.url.short_code)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_days_parameter_is_validated(self):
        self.client.force_authenticate(self.premium)

        for days in ["0", "366", "abc"]:
            with self.subTest(days=days):
                response = self.get(self.url.short_code, days=days)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("days", response.data["errors"])

    def test_custom_days(self):
        self.client.force_authenticate(self.premium)

        response = self.get(self.url.short_code, days=7)

        self.assertEqual(len(response.data["daily"]), 7)
