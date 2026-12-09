import logging

from celery import shared_task
from django.conf import settings
from django.db import IntegrityError, OperationalError
from kombu.exceptions import OperationalError as BrokerUnavailable
from redis.exceptions import RedisError

from core.observability.metrics import CLICK_RECORDINGS, PREVIEW_FETCHES
from shortener.models import ShortURL
from shortener.services.archive import archive_expired_urls
from shortener.services.clicks import record_click
from shortener.services.preview_client import (
    PreviewMisconfigured,
    PreviewRejected,
    PreviewUnavailable,
    fetch_preview,
)
from shortener.services.previews import mark_preview_failed, save_preview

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


@shared_task
def fetch_preview_task(url_id):
    """Ask the preview service for the URL's title, description and favicon.

    Runs in the worker, never in a request: the user got their 201 already,
    and a slow site can't hold one of the web threads. Temporary failures
    leave the status "pending" (retries with backoff come next).
    """
    original_url = ShortURL.objects.filter(pk=url_id).values_list("original_url", flat=True).first()
    if original_url is None:
        return  # deleted meanwhile
    try:
        preview = fetch_preview(original_url)
    except PreviewRejected as exc:
        PREVIEW_FETCHES.labels("rejected").inc()
        mark_preview_failed(url_id, original_url)
        logger.info("No preview for URL %s: %s (%s).", url_id, exc, exc.reason)
    except PreviewUnavailable as exc:
        PREVIEW_FETCHES.labels("unavailable").inc()
        logger.warning("Preview for URL %s not fetched yet: %s (%s).", url_id, exc, exc.reason)
    except PreviewMisconfigured as exc:
        PREVIEW_FETCHES.labels("misconfigured").inc()
        logger.error("Preview service misconfigured: %s", exc)
    else:
        PREVIEW_FETCHES.labels("ok").inc()
        save_preview(url_id, original_url, preview)


def queue_preview(url_id):
    """Queue a preview fetch. Called after the URL's transaction commits.

    If the queue is down, the URL keeps preview_status "pending" and the link
    works normally; a preview is a nice-to-have, never a reason to fail.
    """
    if not settings.PREVIEW_SERVICE_URL:
        return
    try:
        fetch_preview_task.delay(url_id)
    except (BrokerUnavailable, RedisError):
        logger.warning("Task queue unavailable; preview for URL %s stays pending.", url_id)


@shared_task
def archive_expired_urls_task():
    """Nightly (Celery Beat): archive URLs expired for more than the grace period."""
    count = archive_expired_urls()
    logger.info("Archived %s expired URLs.", count)
