from unittest.mock import patch

from django.db import DatabaseError
from django.test import TestCase

from accounts.models import User
from shortener.models import Click
from shortener.services.clicks import record_click
from shortener.services.short_urls import create_short_url


class RecordClickTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(
            username="ana", email="ana@example.com", password="pass12345"
        )
        cls.url = create_short_url("https://example.com", cls.owner)

    def test_increments_counter_and_stores_click(self):
        record_click(
            self.url.pk,
            ip_address="203.0.113.7",
            user_agent="Mozilla/5.0",
            referrer="https://x.com/",
        )

        self.url.refresh_from_db()
        self.assertEqual(self.url.click_count, 1)
        click = Click.objects.get(url=self.url)
        self.assertEqual(click.ip_address, "203.0.113.7")
        self.assertEqual(click.referrer, "https://x.com/")

    def test_empty_ip_becomes_null_and_long_referrer_is_truncated(self):
        record_click(
            self.url.pk, ip_address="", user_agent="", referrer="https://x.com/" + "a" * 3000
        )

        click = Click.objects.get(url=self.url)
        self.assertIsNone(click.ip_address)
        self.assertEqual(len(click.referrer), 2048)

    def test_counter_is_rolled_back_when_the_click_cannot_be_saved(self):
        with patch.object(Click.objects, "create", side_effect=DatabaseError("boom")):
            with self.assertRaises(DatabaseError):
                record_click(self.url.pk, ip_address="203.0.113.7", user_agent="", referrer="")

        self.url.refresh_from_db()
        self.assertEqual(self.url.click_count, 0)
