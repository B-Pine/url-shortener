from django.db import transaction
from django.db.models import F

from shortener.models import Click, ShortURL


def record_click(url_id, ip_address, user_agent, referrer):
    """Store one click and bump the URL's counter, in one transaction."""
    with transaction.atomic():
        Click.objects.create(
            url_id=url_id,
            ip_address=ip_address or None,
            user_agent=user_agent,
            referrer=referrer[:2048],
        )
        ShortURL.objects.filter(pk=url_id).update(click_count=F("click_count") + 1)
