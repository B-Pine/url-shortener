import logging
import random
from datetime import timedelta
from urllib.parse import urlsplit

from celery import shared_task
from celery.exceptions import Retry
from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, OperationalError
from kombu.exceptions import OperationalError as BrokerUnavailable
from redis.exceptions import RedisError

from core.dependencies import REDIS_ERRORS
from core.observability.metrics import CLICK_RECORDINGS, PREVIEW_FETCHES
from shortener.models import PreviewStatus, ShortURL
from shortener.services.archive import archive_expired_urls
from shortener.services.circuit_breaker import CircuitBreaker
from shortener.services.clicks import record_click
from shortener.services.preview_client import (
    PreviewMisconfigured,
    PreviewRejected,
    PreviewUnavailable,
    fetch_preview,
)
from shortener.services.previews import (
    give_up_old_previews,
    mark_preview_failed,
    save_preview,
    stale_pending_previews,
)

logger = logging.getLogger(__name__)


def _store_click(url_id, ip_address, user_agent, referrer):
    """Store a click; a URL deleted meanwhile can't take it (foreign key), so drop it."""
    try:
        record_click(url_id, ip_address=ip_address, user_agent=user_agent, referrer=referrer)
    except IntegrityError:
        logger.info("Dropped click for URL %s: it no longer exists.", url_id)


@shared_task(
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    retry_backoff_max=60,
    retry_jitter=True,
    max_retries=5,
)
def track_click_task(url_id, ip_address, user_agent, referrer):
    """Write-behind: store a click outside the redirect request.

    Database hiccups (OperationalError) are retried with growing waits.
    """
    _store_click(url_id, ip_address, user_agent, referrer)


def track_click(url_id, ip_address, user_agent, referrer):
    """Queue the click; if the broker is unreachable, store it right away.

    Redis is an optimization: without it the redirect is slower but loses nothing.
    """
    try:
        track_click_task.delay(url_id, ip_address, user_agent, referrer)
        CLICK_RECORDINGS.labels("queued").inc()
    except (BrokerUnavailable, RedisError):
        CLICK_RECORDINGS.labels("direct").inc()
        logger.warning(
            "Task queue unavailable; recording click %s directly.", url_id, exc_info=True
        )
        _store_click(url_id, ip_address, user_agent, referrer)


def preview_retry_delay(retries, retry_after=None):
    """Seconds to wait before attempt number retries + 2.

    Capped exponential backoff with full jitter: a random wait between 0 and
    base * 2**retries (at most the cap), so tasks that failed together don't
    come back together. A Retry-After from the service is a minimum.
    """
    ceiling = min(settings.PREVIEW_RETRY_CAP, settings.PREVIEW_RETRY_BASE * 2**retries)
    delay = random.uniform(0, ceiling)
    return max(delay, retry_after or 0)


def service_breaker():
    return CircuitBreaker(
        "preview-service",
        kind="preview_service",
        threshold=settings.PREVIEW_BREAKER_THRESHOLD,
        window=settings.PREVIEW_BREAKER_WINDOW,
        open_seconds=settings.PREVIEW_BREAKER_OPEN,
    )


def domain_breaker(hostname):
    return CircuitBreaker(
        f"domain:{hostname}",
        kind="domain",
        threshold=settings.DOMAIN_BREAKER_THRESHOLD,
        window=settings.DOMAIN_BREAKER_WINDOW,
        open_seconds=settings.DOMAIN_BREAKER_OPEN,
    )


@shared_task(
    bind=True,
    # Saving a preview *sets* fields, so running twice is harmless (idempotent):
    # acknowledge only after the work, and requeue if the worker process dies.
    acks_late=True,
    reject_on_worker_lost=True,
    rate_limit=settings.PREVIEW_TASK_RATE_LIMIT,
)
def fetch_preview_task(self, url_id):
    """Ask the preview service for the URL's title, description and favicon.

    Runs in the worker, never in a request: the user got their 201 already,
    and a slow site can't hold one of the 4 web threads. This task is the only
    place that retries (the service itself never does), so attempts don't
    multiply across layers. Two circuit breakers guard the call: one for the
    preview service, one per website.

    The URL stays marked "queued" while its chain of retries is alive, so the
    sweeper doesn't start a second chain; the mark is cleared when it ends.
    """
    chain_continues = False
    try:
        _attempt_preview(self, url_id)
    except Retry:
        chain_continues = True
        raise
    finally:
        if not chain_continues:
            _unmark_queued(url_id)


def _attempt_preview(task, url_id):
    row = ShortURL.objects.filter(pk=url_id).values_list("original_url", "preview_status").first()
    if row is None:
        return  # deleted meanwhile
    original_url, status = row
    if status != PreviewStatus.PENDING:
        return  # already decided (ok or failed) by another attempt
    service = service_breaker()
    site = domain_breaker(urlsplit(original_url).hostname or "")

    for breaker in (service, site):
        if not breaker.allow_request():
            # Open (or half-open with its one trial call already out): fail
            # fast without the network, and come back after the open period
            # (plus jitter, so waiting tasks don't return together).
            PREVIEW_FETCHES.labels("short_circuited").inc()
            countdown = breaker.seconds_until_retry() + random.uniform(0, 30)
            why = f"breaker {breaker.name} is not letting calls through"
            _retry_or_give_up(task, url_id, why, countdown)
            return

    try:
        preview = fetch_preview(original_url)
    except PreviewRejected as exc:
        # A definite answer ("doesn't exist", "404", "blocked"): the service
        # and the site both responded, so neither is down. This also closes a
        # half-open breaker whose trial call got this answer.
        service.record_success()
        site.record_success()
        PREVIEW_FETCHES.labels("rejected").inc()
        mark_preview_failed(url_id, original_url)
        logger.info("No preview for URL %s: %s (%s).", url_id, exc, exc.reason)
    except PreviewUnavailable as exc:
        PREVIEW_FETCHES.labels("unavailable").inc()
        if exc.site_problem:
            service.record_success()  # the service worked; the website didn't
            site.record_failure()
        else:
            service.record_failure()
        countdown = preview_retry_delay(task.request.retries, exc.retry_after)
        _retry_or_give_up(task, url_id, f"{exc} ({exc.reason})", countdown)
    except PreviewMisconfigured as exc:
        # A person has to fix this (token, address); retrying won't. The
        # sweeper tries again later, once it may be fixed.
        PREVIEW_FETCHES.labels("misconfigured").inc()
        logger.error("Preview service misconfigured: %s", exc)
    else:
        service.record_success()
        site.record_success()
        PREVIEW_FETCHES.labels("ok").inc()
        save_preview(url_id, original_url, preview)


def _retry_or_give_up(task, url_id, why, countdown):
    """Retry later, or after the last attempt leave the preview "pending" for the sweeper."""
    if task.request.retries >= settings.PREVIEW_MAX_RETRIES:
        logger.warning("Preview for URL %s still pending after retries: %s.", url_id, why)
        return
    logger.info("Preview for URL %s: %s; retrying in %.0f s.", url_id, why, countdown)
    raise task.retry(countdown=countdown, max_retries=settings.PREVIEW_MAX_RETRIES)


def _queued_key(url_id):
    return f"preview:queued:{url_id}"


def _mark_queued(url_id, *, only_if_free=False):
    """Mark the URL as having a live chain of preview attempts.

    only_if_free: return False instead when it already has one (the sweeper).
    Without Redis there's no queue either, so this just says "go ahead".
    """
    try:
        if only_if_free:
            return bool(cache.add(_queued_key(url_id), 1, settings.PREVIEW_QUEUED_TTL))
        cache.set(_queued_key(url_id), 1, settings.PREVIEW_QUEUED_TTL)
    except REDIS_ERRORS:
        pass
    return True


def _unmark_queued(url_id):
    try:
        cache.delete(_queued_key(url_id))
    except REDIS_ERRORS:
        pass  # the mark expires on its own


def queue_preview(url_id):
    """Queue a preview fetch. Called after the URL's transaction commits.

    Always queues (a new original_url needs a fetch even if an older chain is
    still alive; that one reads the current address anyway). If the queue is
    down, the URL keeps preview_status "pending" and the link works normally:
    a preview is a nice-to-have, never a reason to fail.
    """
    if not settings.PREVIEW_SERVICE_URL:
        return
    _mark_queued(url_id)
    try:
        fetch_preview_task.delay(url_id)
    except (BrokerUnavailable, RedisError):
        _unmark_queued(url_id)
        logger.warning("Task queue unavailable; preview for URL %s stays pending.", url_id)


@shared_task
def sweep_pending_previews_task():
    """Every 10 minutes (Celery Beat): re-queue previews stuck in "pending".

    Catches what retries can't: outages longer than the retry window, a task
    queue that was down when the URL was created, a misconfiguration fixed
    since, and URLs from before previews existed. Batched and spread out
    with random delays, so a big backlog reaches the service gradually.
    URLs whose own chain of retries is still alive are skipped (see
    _mark_queued), so one URL never has several chains running at once.
    """
    if not settings.PREVIEW_SERVICE_URL:
        return
    give_up_after = timedelta(days=settings.PREVIEW_GIVE_UP_DAYS)
    gave_up = give_up_old_previews(older_than=give_up_after)
    url_ids = stale_pending_previews(
        older_than=timedelta(seconds=settings.PREVIEW_SWEEP_AFTER),
        give_up_after=give_up_after,
        limit=settings.PREVIEW_SWEEP_BATCH,
    )
    requeued = 0
    for url_id in url_ids:
        if not _mark_queued(url_id, only_if_free=True):
            continue  # its own chain of retries is still running
        fetch_preview_task.apply_async(
            (url_id,), countdown=random.uniform(0, settings.PREVIEW_SWEEP_SPREAD)
        )
        requeued += 1
    if requeued or gave_up:
        logger.info("Preview sweep: re-queued %s, gave up on %s.", requeued, gave_up)


@shared_task
def archive_expired_urls_task():
    """Nightly (Celery Beat): archive URLs expired for more than the grace period."""
    count = archive_expired_urls()
    logger.info("Archived %s expired URLs.", count)
