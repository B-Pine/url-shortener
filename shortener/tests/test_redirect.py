from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from shortener.models import Click
from shortener.services.short_urls import create_short_url


class RedirectTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(
            username="ana", email="ana@example.com", password="pass12345"
        )

    def test_anonymous_visitor_is_redirected(self):
        url = create_short_url("https://example.com/page", self.owner)

        response = self.client.get(reverse("redirect", args=[url.short_code]))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "https://example.com/page")

    def test_redirect_records_the_click(self):
        url = create_short_url("https://example.com/page", self.owner)

        self.client.get(reverse("redirect", args=[url.short_code]))

        url.refresh_from_db()
        self.assertEqual(url.click_count, 1)
        self.assertEqual(Click.objects.filter(url=url).count(), 1)

    def test_inactive_url_returns_404(self):
        url = create_short_url("https://example.com/page", self.owner)
        url.is_active = False
        url.save(update_fields=["is_active"])

        response = self.client.get(reverse("redirect", args=[url.short_code]))

        self.assertEqual(response.status_code, 404)


class ClickClientIPTests(TestCase):
    def setUp(self):
        owner = User.objects.create_user(username="ana", email="ana@example.com")
        self.url = create_short_url("https://example.com", owner=owner)

    def visit(self, **extra):
        self.client.get(reverse("redirect", args=[self.url.short_code]), **extra)
        return Click.objects.latest("clicked_at").ip_address

    @override_settings(REST_FRAMEWORK={**settings.REST_FRAMEWORK, "NUM_PROXIES": 0})
    def test_forwarded_header_ignored_without_trusted_proxies(self):
        ip = self.visit(REMOTE_ADDR="198.51.100.1", HTTP_X_FORWARDED_FOR="203.0.113.7")

        self.assertEqual(ip, "198.51.100.1")

    def test_forwarded_header_used_behind_one_trusted_proxy(self):
        with override_settings(REST_FRAMEWORK={**settings.REST_FRAMEWORK, "NUM_PROXIES": 1}):
            ip = self.visit(REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="203.0.113.7")

        self.assertEqual(ip, "203.0.113.7")

    def test_malformed_forwarded_header_stores_no_ip(self):
        with override_settings(REST_FRAMEWORK={**settings.REST_FRAMEWORK, "NUM_PROXIES": 1}):
            ip = self.visit(REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="not-an-ip")

        self.assertIsNone(ip)
