import logging

from celery import shared_task
from django.db import IntegrityError, OperationalError
from kombu.exceptions import OperationalError as BrokerUnavailable
from redis.exceptions import RedisError

from core.observability.metrics import CLICK_RECORDINGS
from shortener.services.archive import archive_expired_urls
from shortener.services.clicks import record_click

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
def archive_expired_urls_task():
    """Nightly (Celery Beat): archive URLs expired for more than the grace period."""
    count = archive_expired_urls()
    logger.info("Archived %s expired URLs.", count)
