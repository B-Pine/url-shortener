import ipaddress

from rest_framework.throttling import BaseThrottle


def get_client_ip(request):
    """The client's IP, read with the same NUM_PROXIES rules as the rate limits.

    Reuses DRF's get_ident() so click tracking and throttling can never
    disagree about who the client is. Returns None when the value isn't a
    valid IP (e.g. a malformed X-Forwarded-For), because Click.ip_address is
    an inet column and would reject it with a database error.
    """
    ident = BaseThrottle().get_ident(request)
    try:
        return str(ipaddress.ip_address(ident))
    except ValueError:
        return None
