import math

from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.views.decorators.http import require_GET

from core.client_ip import get_client_ip
from core.observability.security_logs import log_security_event
from shortener.models import ShortURL
from shortener.services.redirect_cache import cache_redirect, get_cached_redirect
from shortener.tasks import track_click
from shortener.throttles import redirect_wait


@require_GET
def redirect_view(request, short_code):
    """Public redirect for anyone with the link, by short code or custom alias.

    Cache-aside: Redis first; on a miss, look the URL up in Postgres and cache
    what the redirect needs. Every request still records its click.
    A plain Django view on purpose: DRF's authentication and its global
    IsAuthenticated permission only apply to DRF views, so this stays public
    while the API requires login.
    Every request queues its click (write-behind); the worker stores it.
    Limited per IP (shortener/throttles.py); throttled visits record no click.
    """
    wait = redirect_wait(request)
    if wait is not None:
        log_security_event("rate_limited", request, status=429, retry_after=wait)
        response = HttpResponse("Too many requests. Please slow down.", status=429)
        response["Retry-After"] = str(math.ceil(wait))
        return response

    target = get_cached_redirect(short_code)
    if target is None:
        url = ShortURL.objects.active_urls().by_code(short_code)
        if url is None:
            raise Http404("No active URL at this address.")
        target = cache_redirect(short_code, url)
    track_click(
        target["url_id"],
        ip_address=get_client_ip(request),
        user_agent=request.META.get("HTTP_USER_AGENT", ""),
        referrer=request.META.get("HTTP_REFERER", ""),
    )
    return HttpResponseRedirect(target["original_url"])
