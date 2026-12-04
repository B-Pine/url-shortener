from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from prometheus_client import REGISTRY

from accounts.models import User
from shortener.services.short_urls import create_short_url

TOKEN = "test-metrics-token"


def value(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


@override_settings(METRICS_TOKEN=TOKEN)
class MetricsEndpointTests(TestCase):
    def scrape(self, token=TOKEN):
        return self.client.get("/metrics", HTTP_AUTHORIZATION=f"Bearer {token}")

    def test_scrape_with_the_token(self):
        response = self.scrape()

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"redirect_cache_lookups_total", response.content)

    def test_wrong_or_missing_token_hides_the_endpoint(self):
        self.assertEqual(self.scrape("wrong").status_code, 404)
        self.assertEqual(self.client.get("/metrics").status_code, 404)

    @override_settings(METRICS_TOKEN="")
    def test_disabled_without_a_configured_token(self):
        self.assertEqual(self.scrape("").status_code, 404)


class RecordedMetricsTests(TestCase):
    def setUp(self):
        cache.clear()
        owner = User.objects.create_user(username="ana", email="ana@example.com")
        self.url = create_short_url("https://example.com", owner=owner)

    def visit(self):
        return self.client.get(reverse("redirect", args=[self.url.short_code]))

    def test_cache_miss_then_hit(self):
        misses = value("redirect_cache_lookups_total", result="miss")
        hits = value("redirect_cache_lookups_total", result="hit")

        self.visit()
        self.visit()

        self.assertEqual(value("redirect_cache_lookups_total", result="miss"), misses + 1)
        self.assertEqual(value("redirect_cache_lookups_total", result="hit"), hits + 1)

    def test_requests_are_labelled_by_view_name_not_path(self):
        before = value("http_requests_total", method="GET", view="redirect", status="302")

        self.visit()

        after = value("http_requests_total", method="GET", view="redirect", status="302")
        self.assertEqual(after, before + 1)

    def test_invented_http_methods_share_one_label(self):
        before = value("http_requests_total", method="OTHER", view="redirect", status="405")

        self.client.generic("FOOBAR", reverse("redirect", args=[self.url.short_code]))

        after = value("http_requests_total", method="OTHER", view="redirect", status="405")
        self.assertEqual(after, before + 1)

    def test_security_events_are_counted(self):
        before = value("security_events_total", event="login_failed")

        self.client.post(
            reverse("auth-login"),
            {"username": "ana", "password": "wrong"},
            content_type="application/json",
        )

        self.assertEqual(value("security_events_total", event="login_failed"), before + 1)
