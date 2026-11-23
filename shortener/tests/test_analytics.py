from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from shortener.models import Click
from shortener.services.analytics import get_url_analytics
from shortener.services.short_urls import create_short_url


def click(url, country, days_ago=0):
    created = Click.objects.create(url=url, country=country)
    # clicked_at is auto_now_add, so move it with update() to place it in the past.
    Click.objects.filter(pk=created.pk).update(clicked_at=timezone.now() - timedelta(days=days_ago))


class URLAnalyticsServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        owner = User.objects.create_user(username="ana", email="ana@example.com")
        cls.url = create_short_url("https://example.com", owner=owner)
        other = create_short_url("https://example.org", owner=owner)
        click(cls.url, "Rwanda")
        click(cls.url, "Rwanda")
        click(cls.url, "Ghana", days_ago=2)
        click(cls.url, "Rwanda", days_ago=40)  # outside the 30-day window
        click(other, "Kenya")  # another URL, must never be counted

    def test_totals_and_period(self):
        result = get_url_analytics(self.url, days=30)

        self.assertEqual(result["total_clicks"], 4)
        self.assertEqual(result["clicks_in_period"], 3)

    def test_daily_series_is_continuous_and_ends_today(self):
        result = get_url_analytics(self.url, days=30)
        daily = result["daily"]

        self.assertEqual(len(daily), 30)
        self.assertEqual(daily[-1], {"date": timezone.localdate(), "clicks": 2})
        self.assertEqual(daily[-3]["clicks"], 1)
        self.assertEqual(sum(day["clicks"] for day in daily), 3)

    def test_by_country_counts_only_the_period(self):
        result = get_url_analytics(self.url, days=30)

        self.assertEqual(
            result["by_country"],
            [{"country": "Rwanda", "clicks": 2}, {"country": "Ghana", "clicks": 1}],
        )

    def test_shorter_window(self):
        result = get_url_analytics(self.url, days=1)

        self.assertEqual(len(result["daily"]), 1)
        self.assertEqual(result["clicks_in_period"], 2)

    def test_missing_country_is_reported_as_unknown(self):
        click(self.url, "")

        result = get_url_analytics(self.url, days=30)

        self.assertIn({"country": "Unknown", "clicks": 1}, result["by_country"])

    def test_runs_in_three_queries(self):
        with self.assertNumQueries(3):
            get_url_analytics(self.url, days=30)
