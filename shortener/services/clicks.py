from django.db import transaction
from django.db.models import F

from shortener.models import Click, ShortURL

from .geo import locate

_CITY_MAX = Click._meta.get_field("city").max_length
_COUNTRY_MAX = Click._meta.get_field("country").max_length


def record_click(url_id, ip_address, user_agent, referrer):
    """Store one click (with its location) and bump the URL's counter, in one transaction."""
    city, country = locate(ip_address)
    with transaction.atomic():
        Click.objects.create(
            url_id=url_id,
            ip_address=ip_address or None,
            user_agent=user_agent,
            referrer=referrer[:2048],
            city=city[:_CITY_MAX],
            country=country[:_COUNTRY_MAX],
        )
        ShortURL.objects.filter(pk=url_id).update(click_count=F("click_count") + 1)
