from django.test import TestCase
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
