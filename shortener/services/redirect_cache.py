import logging
import math

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from core.dependencies import REDIS_ERRORS
from core.observability.metrics import REDIRECT_CACHE

logger = logging.getLogger(__name__)

REDIRECT_TTL = 300  # seconds; also the upper bound on how long a stale entry can live


def _key(code):
    return f"redirect:{code}"


def get_cached_redirect(code):
    """The cached {"url_id", "original_url"} for /<code>/, or None.

    A Redis failure counts as a miss: the redirect falls back to Postgres.
    """
    try:
        entry = cache.get(_key(code))
    except REDIS_ERRORS:
        REDIRECT_CACHE.labels("error").inc()
        logger.warning("Redirect cache unavailable; reading from the database.", exc_info=True)
        return None
    REDIRECT_CACHE.labels("hit" if entry is not None else "miss").inc()
    return entry


def cache_redirect(code, url):
    """Store what the redirect needs and return it.

    Lives at most REDIRECT_TTL seconds, and never past the URL's expiry, so an
    expired URL is never served from the cache.
    """
    entry = {"url_id": url.pk, "original_url": url.original_url}
    ttl = REDIRECT_TTL
    if url.expires_at is not None:
        ttl = min(ttl, math.ceil((url.expires_at - timezone.now()).total_seconds()))
    if ttl > 0:
        try:
            cache.set(_key(code), entry, ttl)
        except REDIS_ERRORS:
            logger.warning("Could not cache redirect for %s.", code, exc_info=True)
    return entry


def invalidate_redirects(*codes):
    """Delete the cached redirects for these codes once the transaction commits.

    on_commit: if the change rolls back, the cached entry was still correct.
    Outside a transaction it runs immediately.
    """
    keys = [_key(code) for code in codes if code]
    if not keys:
        return

    def delete():
        try:
            cache.delete_many(keys)
        except REDIS_ERRORS:
            logger.warning("Could not invalidate redirects %s.", keys, exc_info=True)

    transaction.on_commit(delete)
