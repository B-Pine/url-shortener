import json

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from .auth import service_token_required
from .responses import error_response

MAX_URL_LENGTH = 2048  # same limit as ShortURL.original_url
validate_url = URLValidator(schemes=["http", "https"])


@require_GET
def health_view(request):
    """Liveness: the process answers. Checks no dependencies (it has none)."""
    return JsonResponse({"status": "ok"})


@require_POST
@service_token_required
def preview_view(request):
    """POST {"url": "..."} -> {"title", "description", "favicon"}.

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

    # Fetching and parsing the page arrive in the next commit.
    return error_response(501, "Preview fetching is not implemented yet.")
