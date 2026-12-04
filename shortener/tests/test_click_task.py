from unittest.mock import patch

from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from kombu.exceptions import OperationalError as BrokerUnavailable

from accounts.models import User
from shortener.models import Click
from shortener.services.short_urls import create_short_url
from shortener.tasks import track_click, track_click_task


class ClickTaskTests(TestCase):
    def setUp(self):
        owner = User.objects.create_user(username="ana", email="ana@example.com")
        self.url = create_short_url("https://example.com", owner=owner)

    def visit(self, **extra):
        return self.client.get(reverse("redirect", args=[self.url.short_code]), **extra)

    def test_redirect_queues_the_click_with_plain_values(self):
        with patch("shortener.tasks.track_click_task.delay") as delay:
            response = self.visit(HTTP_USER_AGENT="Firefox", HTTP_REFERER="https://ref.example")

        self.assertEqual(response.status_code, 302)
        delay.assert_called_once_with(self.url.pk, "127.0.0.1", "Firefox", "https://ref.example")

    def test_task_stores_the_click_and_bumps_the_counter(self):
        track_click_task(self.url.pk, "203.0.113.7", "Firefox", "")

        self.url.refresh_from_db()
        self.assertEqual(self.url.click_count, 1)
        self.assertEqual(Click.objects.get(url=self.url).ip_address, "203.0.113.7")

    def test_click_is_recorded_directly_when_the_queue_is_down(self):
        with (
            patch(
                "shortener.tasks.track_click_task.delay",
                side_effect=BrokerUnavailable("Redis down"),
            ),
            self.assertLogs("shortener.tasks", level="WARNING") as logs,
        ):
            response = self.visit()

        self.assertEqual(response.status_code, 302)
        self.url.refresh_from_db()
        self.assertEqual(self.url.click_count, 1)
        self.assertIn("recording click", logs.output[0])

    def test_broker_transport_is_installed(self):
        """Eager mode never touches the broker, so check its Redis transport imports."""
        import kombu.transport.redis  # noqa: F401


class DeletedURLClickTests(TransactionTestCase):
    """Real commits: the foreign key is only checked when the transaction commits."""

    def test_click_for_a_deleted_url_is_dropped(self):
        owner = User.objects.create_user(username="ana", email="ana@example.com")
        url = create_short_url("https://example.com", owner=owner)
        url_id = url.pk
        url.delete()

        with self.assertLogs("shortener.tasks", level="INFO"):
            track_click_task(url_id, "203.0.113.7", "Firefox", "")

        self.assertFalse(Click.objects.exists())

    def test_direct_fallback_drops_a_click_for_a_deleted_url(self):
        owner = User.objects.create_user(username="ben", email="ben@example.com")
        url = create_short_url("https://example.com", owner=owner)
        url_id = url.pk
        url.delete()

        with (
            patch(
                "shortener.tasks.track_click_task.delay",
                side_effect=BrokerUnavailable("Redis down"),
            ),
            self.assertLogs("shortener.tasks", level="INFO"),
        ):
            track_click(url_id, "203.0.113.7", "Firefox", "")

        self.assertFalse(Click.objects.exists())
