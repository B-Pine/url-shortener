from datetime import timedelta
from unittest.mock import patch

from celery.exceptions import Retry
from django.conf import settings
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from django_redis.exceptions import ConnectionInterrupted

from accounts.models import User
from core.observability.metrics import CIRCUIT_BREAKER_TRANSITIONS, PREVIEW_FETCHES
from shortener.models import PreviewStatus, ShortURL
from shortener.services.circuit_breaker import CircuitBreaker
from shortener.services.preview_client import Preview, PreviewRejected, PreviewUnavailable
from shortener.services.short_urls import create_short_url
from shortener.tasks import (
    _mark_queued,
    _unmark_queued,
    domain_breaker,
    fetch_preview_task,
    preview_retry_delay,
    service_breaker,
    sweep_pending_previews_task,
)

EXAMPLE = Preview(title="Example", description="", favicon="")
SITE_DOWN = PreviewUnavailable("site down", "target_unavailable")
SERVICE_DOWN = PreviewUnavailable("service down")
UNKNOWN_HOST = PreviewRejected("doesn't exist", "unknown_host")


def queued(url_id):
    return cache.get(f"preview:queued:{url_id}") is not None


def transitions(kind, state):
    return CIRCUIT_BREAKER_TRANSITIONS.labels(kind, state)._value.get()


class RetryDelayTests(SimpleTestCase):
    def test_ceiling_doubles_each_attempt_up_to_the_cap(self):
        with patch("shortener.tasks.random.uniform", lambda low, high: high):
            delays = [preview_retry_delay(n) for n in range(8)]

        self.assertEqual(delays, [5, 10, 20, 40, 80, 160, 300, 300])

    def test_full_jitter_can_be_anywhere_from_zero(self):
        with patch("shortener.tasks.random.uniform", lambda low, high: low):
            self.assertEqual(preview_retry_delay(3), 0)

    def test_retry_after_is_a_minimum(self):
        with patch("shortener.tasks.random.uniform", lambda low, high: high):
            self.assertEqual(preview_retry_delay(0, retry_after=120), 120)
            self.assertEqual(preview_retry_delay(4, retry_after=2), 80)


class CircuitBreakerTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.breaker = CircuitBreaker(
            "test", kind="domain", threshold=3, window=60, open_seconds=30
        )

    def fail(self, times):
        for _ in range(times):
            self.breaker.record_failure()

    def end_open_period(self):
        cache.delete("breaker:test:open")  # what the key's TTL does after 30 s

    def test_closed_until_the_threshold(self):
        self.fail(2)

        self.assertTrue(self.breaker.allow_request())

    def test_opens_at_the_threshold_and_fails_fast(self):
        before = transitions("domain", "open")

        with self.assertLogs("shortener.services.circuit_breaker", level="WARNING"):
            self.fail(3)

        self.assertFalse(self.breaker.allow_request())
        self.assertGreater(self.breaker.seconds_until_retry(), 25)
        self.assertEqual(transitions("domain", "open"), before + 1)

    def test_a_success_resets_the_count(self):
        self.fail(2)
        self.breaker.record_success()
        self.fail(2)

        self.assertTrue(self.breaker.allow_request())

    def test_more_failures_while_open_do_not_reopen_or_extend_it(self):
        with self.assertLogs("shortener.services.circuit_breaker", level="WARNING"):
            self.fail(3)
        before = transitions("domain", "open")

        self.fail(5)  # calls that started before it opened, finishing now

        self.assertEqual(transitions("domain", "open"), before)

    def test_half_open_lets_exactly_one_trial_call_through(self):
        with self.assertLogs("shortener.services.circuit_breaker", level="WARNING"):
            self.fail(3)
        self.end_open_period()

        self.assertTrue(self.breaker.allow_request())  # the trial call
        self.assertFalse(self.breaker.allow_request())  # everyone else still waits

    def test_successful_trial_closes_it(self):
        with self.assertLogs("shortener.services.circuit_breaker", level="WARNING"):
            self.fail(3)
        self.end_open_period()
        self.breaker.allow_request()
        before = transitions("domain", "closed")

        with self.assertLogs("shortener.services.circuit_breaker", level="WARNING"):
            self.breaker.record_success()

        self.assertTrue(self.breaker.allow_request())
        self.assertTrue(self.breaker.allow_request())
        self.assertEqual(transitions("domain", "closed"), before + 1)

    def test_failed_trial_opens_it_again(self):
        with self.assertLogs("shortener.services.circuit_breaker", level="WARNING"):
            self.fail(3)
            self.end_open_period()
            self.breaker.allow_request()
            self.breaker.record_failure()

        self.assertFalse(self.breaker.allow_request())
        self.assertGreater(self.breaker.seconds_until_retry(), 25)

    def test_redis_down_lets_calls_through(self):
        failure = ConnectionInterrupted(connection=None)
        with (
            patch.object(cache, "get", side_effect=failure),
            patch.object(cache, "ttl", side_effect=failure),
            self.assertLogs("shortener.services.circuit_breaker", level="WARNING"),
        ):
            self.assertTrue(self.breaker.allow_request())
            self.breaker.record_failure()
            self.breaker.record_success()
            self.assertEqual(self.breaker.seconds_until_retry(), 0)


@override_settings(PREVIEW_SERVICE_URL="http://preview:8001")
class FetchPreviewTaskResilienceTests(TestCase):
    def setUp(self):
        cache.clear()
        owner = User.objects.create_user(username="ana", email="ana@example.com")
        self.url = create_short_url("https://example.com/page", owner=owner)

    def run_task(self, outcome, retries=0):
        """Run one attempt (attempt number retries + 1); return the retry countdown or None."""
        fetch_preview_task.push_request(retries=retries)
        try:
            with (
                patch("shortener.tasks.fetch_preview", side_effect=[outcome]) as fetch,
                patch.object(fetch_preview_task, "retry", side_effect=Retry()) as retry,
            ):
                try:
                    fetch_preview_task.run(self.url.pk)
                except Retry:
                    pass
        finally:
            fetch_preview_task.pop_request()
        self.fetch_called = fetch.called
        return retry.call_args.kwargs["countdown"] if retry.called else None

    def test_temporary_failure_retries_with_backoff(self):
        with patch("shortener.tasks.random.uniform", lambda low, high: high):
            countdown = self.run_task(SERVICE_DOWN, retries=2)

        self.assertEqual(countdown, 20)

    def test_retry_after_from_the_service_is_respected(self):
        countdown = self.run_task(PreviewUnavailable("busy", "", retry_after=90))

        self.assertGreaterEqual(countdown, 90)

    def test_after_the_last_attempt_it_stays_pending_for_the_sweeper(self):
        with self.assertLogs("shortener.tasks", level="WARNING"):
            countdown = self.run_task(SERVICE_DOWN, retries=settings.PREVIEW_MAX_RETRIES)

        self.assertIsNone(countdown)
        self.url.refresh_from_db()
        self.assertEqual(self.url.preview_status, PreviewStatus.PENDING)

    def test_service_failures_open_the_service_breaker(self):
        with self.assertLogs("shortener.services.circuit_breaker", level="WARNING"):
            for _ in range(settings.PREVIEW_BREAKER_THRESHOLD):
                self.run_task(SERVICE_DOWN)

        self.assertFalse(service_breaker().allow_request())

    def test_a_dead_website_opens_only_its_own_breaker(self):
        with self.assertLogs("shortener.services.circuit_breaker", level="WARNING"):
            for _ in range(settings.DOMAIN_BREAKER_THRESHOLD):
                self.run_task(SITE_DOWN)

        self.assertFalse(domain_breaker("example.com").allow_request())
        self.assertTrue(domain_breaker("other.example").allow_request())
        self.assertTrue(service_breaker().allow_request())

    def test_open_breaker_skips_the_call_and_waits_out_the_open_period(self):
        with self.assertLogs("shortener.services.circuit_breaker", level="WARNING"):
            for _ in range(settings.PREVIEW_BREAKER_THRESHOLD):
                service_breaker().record_failure()
        before = PREVIEW_FETCHES.labels("short_circuited")._value.get()

        countdown = self.run_task(EXAMPLE)

        self.assertFalse(self.fetch_called)
        self.assertGreaterEqual(countdown, settings.PREVIEW_BREAKER_OPEN - 2)
        self.assertEqual(PREVIEW_FETCHES.labels("short_circuited")._value.get(), before + 1)

    def test_breaker_still_open_on_the_last_attempt_leaves_it_for_the_sweeper(self):
        with self.assertLogs("shortener.services.circuit_breaker", level="WARNING"):
            for _ in range(settings.PREVIEW_BREAKER_THRESHOLD):
                service_breaker().record_failure()

        with self.assertLogs("shortener.tasks", level="WARNING"):
            countdown = self.run_task(EXAMPLE, retries=settings.PREVIEW_MAX_RETRIES)

        self.assertIsNone(countdown)
        self.assertFalse(self.fetch_called)

    def test_success_closes_a_half_open_breaker(self):
        breaker = service_breaker()
        with self.assertLogs("shortener.services.circuit_breaker", level="WARNING"):
            for _ in range(settings.PREVIEW_BREAKER_THRESHOLD):
                breaker.record_failure()
            cache.delete("breaker:preview-service:open")  # open period over

            self.run_task(EXAMPLE)  # the trial call

        self.url.refresh_from_db()
        self.assertEqual(self.url.preview_status, PreviewStatus.OK)
        self.assertTrue(breaker.allow_request())
        self.assertTrue(breaker.allow_request())

    def test_url_already_decided_is_left_alone(self):
        # Another attempt marked it failed (or ok) meanwhile: nothing left to do.
        ShortURL.objects.filter(pk=self.url.pk).update(preview_status=PreviewStatus.FAILED)

        countdown = self.run_task(EXAMPLE)

        self.assertIsNone(countdown)
        self.assertFalse(self.fetch_called)
        self.url.refresh_from_db()
        self.assertEqual(self.url.preview_status, PreviewStatus.FAILED)

    def test_definite_answer_closes_a_half_open_domain_breaker(self):
        site = domain_breaker("example.com")
        with self.assertLogs("shortener.services.circuit_breaker", level="WARNING"):
            for _ in range(settings.DOMAIN_BREAKER_THRESHOLD):
                site.record_failure()
            cache.delete("breaker:domain:example.com:open")  # open period over

            with self.assertLogs("shortener.tasks", level="INFO"):
                self.run_task(UNKNOWN_HOST)  # the trial call gets "doesn't exist"

        self.assertTrue(site.allow_request())
        self.assertTrue(site.allow_request())  # closed, not half-open

    def test_queued_mark_lives_while_retrying_and_goes_when_done(self):
        cache.set(f"preview:queued:{self.url.pk}", 1)

        self.run_task(SERVICE_DOWN)
        self.assertTrue(queued(self.url.pk))  # the chain continues

        self.run_task(EXAMPLE)
        self.assertFalse(queued(self.url.pk))  # the chain ended

    def test_rejection_is_not_a_service_failure(self):
        breaker = service_breaker()
        for _ in range(settings.PREVIEW_BREAKER_THRESHOLD - 1):
            breaker.record_failure()

        with self.assertLogs("shortener.tasks", level="INFO"):
            self.run_task(PreviewRejected("404", "target_rejected"))
        breaker.record_failure()  # would have been the 5th in a row

        self.assertTrue(breaker.allow_request())


@override_settings(PREVIEW_SERVICE_URL="http://preview:8001")
class SweepPendingPreviewsTests(TestCase):
    def setUp(self):
        cache.clear()  # "queued" marks live in Redis
        self.owner = User.objects.create_user(username="ana", email="ana@example.com")

    def url(self, minutes_ago, status=PreviewStatus.PENDING):
        url = create_short_url("https://example.com/", owner=self.owner)
        ShortURL.objects.filter(pk=url.pk).update(
            preview_status=status,
            preview_requested_at=timezone.now() - timedelta(minutes=minutes_ago),
        )
        return url.pk

    def sweep(self):
        with patch("shortener.tasks.fetch_preview_task.apply_async") as apply_async:
            sweep_pending_previews_task()
        return apply_async

    def test_requeues_only_stale_pending_previews(self):
        stale = self.url(minutes_ago=30)
        self.url(minutes_ago=1)  # its own retries may still be running
        self.url(minutes_ago=30, status=PreviewStatus.OK)
        self.url(minutes_ago=30, status=PreviewStatus.FAILED)

        apply_async = self.sweep()

        apply_async.assert_called_once()
        self.assertEqual(apply_async.call_args.args, ((stale,),))
        countdown = apply_async.call_args.kwargs["countdown"]
        self.assertTrue(0 <= countdown <= settings.PREVIEW_SWEEP_SPREAD)

    @override_settings(PREVIEW_SWEEP_BATCH=2)
    def test_oldest_first_and_in_batches(self):
        oldest, older = self.url(minutes_ago=90), self.url(minutes_ago=60)
        self.url(minutes_ago=30)

        apply_async = self.sweep()

        self.assertEqual([call.args[0][0] for call in apply_async.call_args_list], [oldest, older])

    def test_gives_up_after_a_week(self):
        ancient = self.url(minutes_ago=8 * 24 * 60)

        with self.assertLogs("shortener.tasks", level="INFO"):
            apply_async = self.sweep()

        apply_async.assert_not_called()
        self.assertEqual(ShortURL.objects.get(pk=ancient).preview_status, PreviewStatus.FAILED)

    def test_quiet_when_there_is_nothing_to_do(self):
        self.url(minutes_ago=1, status=PreviewStatus.OK)

        with self.assertNoLogs("shortener.tasks", level="INFO"):
            self.sweep().assert_not_called()

    @override_settings(PREVIEW_SERVICE_URL="")
    def test_does_nothing_when_previews_are_off(self):
        self.url(minutes_ago=30)

        self.sweep().assert_not_called()

    def test_runs_every_ten_minutes(self):
        entry = settings.CELERY_BEAT_SCHEDULE["sweep-pending-previews"]

        self.assertEqual(entry["task"], "shortener.tasks.sweep_pending_previews_task")

    def test_url_with_a_live_chain_of_retries_is_not_requeued(self):
        stale = self.url(minutes_ago=30)
        cache.set(f"preview:queued:{stale}", 1)  # its earlier chain is still retrying

        self.sweep().assert_not_called()

        cache.delete(f"preview:queued:{stale}")  # that chain ended
        self.sweep().assert_called_once()
        self.assertTrue(queued(stale))


class QueuedMarkRedisDownTests(SimpleTestCase):
    def test_without_redis_queueing_goes_ahead(self):
        failure = ConnectionInterrupted(connection=None)
        with (
            patch.object(cache, "add", side_effect=failure),
            patch.object(cache, "set", side_effect=failure),
            patch.object(cache, "delete", side_effect=failure),
        ):
            self.assertTrue(_mark_queued(1, only_if_free=True))
            self.assertTrue(_mark_queued(1))
            _unmark_queued(1)  # no error
