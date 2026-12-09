from unittest.mock import patch

import httpx
from celery.exceptions import Retry
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from kombu.exceptions import OperationalError as BrokerUnavailable
from rest_framework.test import APITestCase

from accounts.models import User
from core.observability.metrics import PREVIEW_FETCHES
from shortener.models import PreviewStatus, ShortURL
from shortener.services.preview_client import (
    Preview,
    PreviewMisconfigured,
    PreviewRejected,
    PreviewUnavailable,
    fetch_preview,
)
from shortener.services.short_urls import create_short_url, update_short_url
from shortener.tasks import fetch_preview_task

PREVIEWS_ON = override_settings(
    PREVIEW_SERVICE_URL="http://preview:8001", PREVIEW_SERVICE_TOKEN="service-token"
)
EXAMPLE = Preview(title="Example", description="A page.", favicon="https://example.com/i.png")


def client(status, json=None, content=None):
    """An httpx client whose 'network' always answers this response."""
    seen = []

    def handler(request):
        seen.append(request)
        if content is not None:
            return httpx.Response(status, content=content)
        return httpx.Response(status, json=json if json is not None else {})

    fake = httpx.Client(transport=httpx.MockTransport(handler))
    fake.seen = seen  # type: ignore[attr-defined]
    return fake


@PREVIEWS_ON
class PreviewClientTests(TestCase):
    def test_sends_the_url_with_the_service_token(self):
        fake = client(
            200,
            {"title": "Example", "description": "A page.", "favicon": "https://example.com/i.png"},
        )

        preview = fetch_preview("https://example.com/", client=fake)

        self.assertEqual(preview, EXAMPLE)
        request = fake.seen[0]
        self.assertEqual(str(request.url), "http://preview:8001/api/v1/preview/")
        self.assertEqual(request.headers["Authorization"], "Bearer service-token")
        self.assertEqual(request.read(), b'{"url":"https://example.com/"}')

    def test_answer_is_checked_like_any_input(self):
        fake = client(
            200,
            {"title": "  A\n  title " + "x" * 300, "description": None, "favicon": "javascript:x"},
        )

        preview = fetch_preview("https://example.com/", client=fake)

        self.assertEqual(len(preview.title), 255)
        self.assertTrue(preview.title.startswith("A title"))
        self.assertEqual((preview.description, preview.favicon), ("", ""))

    def test_answers_are_sorted_by_what_to_do_next(self):
        cases = [
            (422, PreviewRejected),
            (400, PreviewRejected),
            (502, PreviewUnavailable),
            (503, PreviewUnavailable),
            (504, PreviewUnavailable),
            (429, PreviewUnavailable),
            (401, PreviewMisconfigured),
            (404, PreviewMisconfigured),
        ]
        for status, error in cases:
            with self.subTest(status=status), self.assertRaises(error):
                fetch_preview("https://example.com/", client=client(status))

    def test_the_services_reason_is_kept(self):
        fake = client(422, {"errors": {"reason": "blocked_url"}})

        with self.assertRaises(PreviewRejected) as raised:
            fetch_preview("http://169.254.169.254/", client=fake)

        self.assertEqual(raised.exception.reason, "blocked_url")

    def test_error_without_json_body_is_still_sorted(self):
        with self.assertRaises(PreviewUnavailable):
            fetch_preview("https://example.com/", client=client(502, content=b"Bad Gateway"))

    def test_unexpected_json_shapes_are_ignored(self):
        for body in [["oops"], {"errors": None}, {"errors": "text"}]:
            with self.subTest(body=body), self.assertRaises(PreviewUnavailable):
                fetch_preview("https://example.com/", client=client(503, json=body))

    def test_service_down_or_slow_is_unavailable(self):
        for error in [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")]:

            def handler(request, error=error):
                raise error

            fake = httpx.Client(transport=httpx.MockTransport(handler))
            with self.subTest(error=type(error).__name__), self.assertRaises(PreviewUnavailable):
                fetch_preview("https://example.com/", client=fake)


class FetchPreviewTaskTests(TestCase):
    def setUp(self):
        cache.clear()  # circuit breaker state lives in Redis
        self.owner = User.objects.create_user(username="ana", email="ana@example.com")
        self.url = create_short_url("https://example.com/", owner=self.owner)

    def run_task(self, outcome):
        with patch("shortener.tasks.fetch_preview", side_effect=[outcome]):
            fetch_preview_task(self.url.pk)
        self.url.refresh_from_db()

    def test_preview_is_saved(self):
        before = PREVIEW_FETCHES.labels("ok")._value.get()

        self.run_task(EXAMPLE)

        self.assertEqual(
            (self.url.title, self.url.description, self.url.favicon, self.url.preview_status),
            ("Example", "A page.", "https://example.com/i.png", PreviewStatus.OK),
        )
        self.assertEqual(PREVIEW_FETCHES.labels("ok")._value.get(), before + 1)

    def test_permanent_refusal_marks_it_failed(self):
        with self.assertLogs("shortener.tasks", level="INFO"):
            self.run_task(PreviewRejected("blocked", "blocked_url"))

        self.assertEqual(self.url.preview_status, PreviewStatus.FAILED)

    def test_temporary_failure_is_retried_and_stays_pending(self):
        with (
            patch.object(fetch_preview_task, "retry", side_effect=Retry()) as retry,
            self.assertRaises(Retry),
        ):
            self.run_task(PreviewUnavailable("down"))

        self.url.refresh_from_db()
        self.assertEqual(self.url.preview_status, PreviewStatus.PENDING)
        retry.assert_called_once()

        self.assertEqual(self.url.preview_status, PreviewStatus.PENDING)

    def test_misconfiguration_is_an_error_and_leaves_it_pending(self):
        with self.assertLogs("shortener.tasks", level="ERROR"):
            self.run_task(PreviewMisconfigured("401"))

        self.assertEqual(self.url.preview_status, PreviewStatus.PENDING)

    def test_deleted_url_is_skipped(self):
        url_id = self.url.pk
        self.url.delete()

        with patch("shortener.tasks.fetch_preview") as fetch:
            fetch_preview_task(url_id)

        fetch.assert_not_called()

    def test_preview_of_an_old_address_is_not_saved(self):
        def owner_changes_the_url_meanwhile(original_url):
            ShortURL.objects.filter(pk=self.url.pk).update(original_url="https://new.example/")
            return EXAMPLE

        with patch("shortener.tasks.fetch_preview", owner_changes_the_url_meanwhile):
            fetch_preview_task(self.url.pk)

        self.url.refresh_from_db()
        self.assertEqual((self.url.title, self.url.preview_status), ("", PreviewStatus.PENDING))


class QueuePreviewTests(APITestCase):
    """Creating or re-pointing a URL queues a fetch, after the transaction commits."""

    def setUp(self):
        cache.clear()
        self.owner = User.objects.create_user(username="ana", email="ana@example.com")
        self.client.force_authenticate(self.owner)

    def create(self, **extra):
        return self.client.post(
            reverse("shorturl-list"),
            {"original_url": "https://example.com/", **extra},
            format="json",
        )

    @PREVIEWS_ON
    def test_created_url_gets_its_preview(self):
        with (
            patch("shortener.tasks.fetch_preview", return_value=EXAMPLE),
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.create()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["preview_status"], PreviewStatus.PENDING)  # not yet
        url = ShortURL.objects.get()
        self.assertEqual((url.title, url.preview_status), ("Example", PreviewStatus.OK))

    @PREVIEWS_ON
    def test_preview_fields_cannot_be_set_by_the_client(self):
        with patch("shortener.tasks.fetch_preview_task.delay"):
            self.create(title="Fake title", preview_status="ok")

        url = ShortURL.objects.get()
        self.assertEqual((url.title, url.preview_status), ("", PreviewStatus.PENDING))

    @PREVIEWS_ON
    def test_queue_down_still_creates_the_url(self):
        with (
            patch("shortener.tasks.fetch_preview_task.delay", side_effect=BrokerUnavailable("x")),
            self.assertLogs("shortener.tasks", level="WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.create()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.status_code, 201)
        url = ShortURL.objects.get()
        self.assertEqual(url.preview_status, PreviewStatus.PENDING)
        self.assertIsNone(cache.get(f"preview:queued:{url.pk}"))  # nothing is queued

    def test_nothing_is_queued_when_previews_are_off(self):
        with (
            patch("shortener.tasks.fetch_preview_task.delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.create()

        delay.assert_not_called()

    @PREVIEWS_ON
    def test_new_address_resets_and_refetches_the_preview(self):
        url = create_short_url("https://example.com/", owner=self.owner)
        ShortURL.objects.filter(pk=url.pk).update(title="Old", preview_status=PreviewStatus.OK)
        url.refresh_from_db()

        with (
            patch("shortener.tasks.fetch_preview_task.delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            update_short_url(url, original_url="https://other.example/")

        url.refresh_from_db()
        self.assertEqual((url.title, url.preview_status), ("", PreviewStatus.PENDING))
        self.assertGreater(url.preview_requested_at, url.created_at)  # the sweeper's clock restarts
        delay.assert_called_once_with(url.pk)

    @PREVIEWS_ON
    def test_other_changes_keep_the_preview(self):
        url = create_short_url("https://example.com/", owner=self.owner)
        ShortURL.objects.filter(pk=url.pk).update(title="Kept", preview_status=PreviewStatus.OK)
        url.refresh_from_db()

        with (
            patch("shortener.tasks.fetch_preview_task.delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            update_short_url(url, original_url="https://example.com/", is_active=False)

        url.refresh_from_db()
        self.assertEqual((url.title, url.preview_status), ("Kept", PreviewStatus.OK))
        delay.assert_not_called()

    @PREVIEWS_ON
    def test_queueing_marks_the_url_as_queued(self):
        with (
            patch("shortener.tasks.fetch_preview_task.delay"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.create()

        self.assertIsNotNone(cache.get(f"preview:queued:{ShortURL.objects.get().pk}"))
