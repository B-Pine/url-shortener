from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET

from shortener.models import ShortURL
from shortener.services.clicks import record_click


@require_GET
def redirect_view(request, short_code):
    """Public redirect for anyone with the link, by short code or custom alias.

    A plain Django view on purpose: DRF's authentication and its global
    IsAuthenticated permission only apply to DRF views, so this stays public
    while the API requires login. Codes and aliases share one namespace, so at
    most one URL matches.
    """
    url = get_object_or_404(ShortURL.objects.active_urls().matching_code(short_code))
    record_click(
        url,
        ip_address=request.META.get("REMOTE_ADDR"),
        user_agent=request.META.get("HTTP_USER_AGENT", ""),
        referrer=request.META.get("HTTP_REFERER", ""),
    )
    return HttpResponseRedirect(url.original_url)
