import json
import logging
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from .auth import service_token_required
from .errors import FetchError
from .fetcher import fetch_page
from .parser import extract_metadata
from .responses import error_response

MAX_URL_LENGTH = 2048  # same limit as ShortURL.original_url
validate_url = URLValidator(schemes=["http", "https"])
logger = logging.getLogger(__name__)


@require_GET
def health_view(request):
    """Liveness: the process answers. Checks no dependencies (it has none)."""
    return JsonResponse({"status": "ok"})


@require_POST
@service_token_required
def preview_view(request):
    """POST {"url": "..."} -> {"url", "title", "description", "favicon"}.

    POST with a JSON body, not GET ?url=..., so target URLs never end up in
    access logs and need no query-string encoding.
    """
    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return error_response(400, "Body must be JSON.")

    url = payload.get("url") if isinstance(payload, dict) else None
    if not isinstance(url, str) or len(url) > MAX_URL_LENGTH:
        return error_response(400, "Invalid input.", {"url": ["A URL string is required."]})
    try:
        validate_url(url)
    except ValidationError:
        return error_response(400, "Invalid input.", {"url": ["Enter a valid http(s) URL."]})

    try:
        page = fetch_page(url)
    except FetchError as exc:
        # Only the host: paths and query strings can carry tokens.
        logger.info("preview_failed host=%s reason=%s", urlsplit(url).hostname, exc.reason)
        return error_response(exc.status_code, exc.message, {"reason": exc.reason})

    return JsonResponse({"url": page.url, **extract_metadata(page.html, page.url)})
