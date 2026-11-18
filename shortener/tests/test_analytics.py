from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from shortener.models import Click
from shortener.services.analytics import get_url_analytics
from shortener.services.short_urls import create_short_url


class GetURLAnalyticsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        owner = User.objects.create_user(
            username="ana", email="ana@example.com", password="pass12345"
        )
        cls.url = create_short_url("https://example.com", owner)
        other = create_short_url("https://other.com", owner)

        for country in ["Rwanda", "Rwanda", "Ghana"]:
            Click.objects.create(url=cls.url, country=country)
        old = Click.objects.create(url=cls.url, country="Rwanda")
        Click.objects.filter(pk=old.pk).update(clicked_at=timezone.now() - timedelta(days=10))
        Click.objects.create(url=other, country="Kenya")

    def test_counts_total_and_last_seven_days(self):
        result = get_url_analytics(self.url)

        self.assertEqual(result["total"], 4)
        self.assertEqual(result["last_7_days"], 3)

    def test_groups_clicks_by_country_most_first(self):
        result = get_url_analytics(self.url)

        self.assertEqual(
            result["by_country"],
            [{"country": "Rwanda", "clicks": 3}, {"country": "Ghana", "clicks": 1}],
        )

    def test_is_computed_in_two_queries(self):
        with self.assertNumQueries(2):
            get_url_analytics(self.url)
