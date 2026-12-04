from datetime import timedelta

from django.utils import timezone

from shortener.models import ShortURL

ARCHIVE_GRACE_PERIOD = timedelta(days=5)


def archive_expired_urls(now=None):
    """Archive URLs that expired more than ARCHIVE_GRACE_PERIOD ago. Returns how many.

    One bulk UPDATE. It sends no save signals, which is fine here: cached
    redirects never outlive a URL's expiry, so there is nothing to invalidate.
    Owners keep the URL and its click history and can reactivate it.
    """
    now = now or timezone.now()
    return ShortURL.objects.archivable(now - ARCHIVE_GRACE_PERIOD).update(
        archived_at=now, is_active=False
    )
