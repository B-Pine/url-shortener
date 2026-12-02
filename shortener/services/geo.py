import logging
from functools import lru_cache

import geoip2.database
from django.conf import settings
from geoip2.errors import AddressNotFoundError
from maxminddb.errors import InvalidDatabaseError

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _reader():
    """Open the GeoLite2 database once per process, or None if geolocation is off.

    The file is memory-mapped, so lookups don't re-read it from disk.
    """
    path = settings.GEOIP_PATH
    if not path:
        return None
    try:
        return geoip2.database.Reader(path)
    except (OSError, InvalidDatabaseError):
        logger.warning("GeoIP database unavailable at %s; locations stay empty.", path)
        return None


def locate(ip_address):
    """(city, country) for an IP address, or ("", "") when it can't be located.

    Private addresses (127.x, Docker's 172.x) and unknown ones give ("", ""),
    which analytics reports as "Unknown".
    """
    reader = _reader()
    if reader is None or not ip_address:
        return "", ""
    try:
        response = reader.city(ip_address)
    except (AddressNotFoundError, ValueError):
        return "", ""
    return response.city.name or "", response.country.name or ""
