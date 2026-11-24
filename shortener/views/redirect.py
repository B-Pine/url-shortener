from django.http import Http404, HttpResponseRedirect
from django.views.decorators.http import require_GET

from config.client_ip import get_client_ip
from shortener.models import ShortURL
from shortener.services.clicks import record_click


@require_GET
def redirect_view(request, short_code):
    """Public redirect for anyone with the link, by short code or custom alias.

    A plain Django view on purpose: DRF's authentication and its global
    IsAuthenticated permission only apply to DRF views, so this stays public
    while the API requires login.
    """
    url = ShortURL.objects.active_urls().by_code(short_code)
    if url is None:
        raise Http404("No active URL at this address.")
    record_click(
        url,
        ip_address=get_client_ip(request),
        user_agent=request.META.get("HTTP_USER_AGENT", ""),
        referrer=request.META.get("HTTP_REFERER", ""),
    )
    return HttpResponseRedirect(url.original_url)
