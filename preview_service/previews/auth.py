import hmac
from functools import wraps

from django.conf import settings

from .responses import error_response


def service_token_required(view):
    """Allow only callers that send `Authorization: Bearer <PREVIEW_SERVICE_TOKEN>`.

    The main app is the only caller, with its own service token, never a
    user's JWT. If the token isn't configured, everything is refused
    (fail closed). compare_digest takes the same time whether the first or
    the last character is wrong, so the token can't be guessed by timing.
    """

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        expected = settings.PREVIEW_SERVICE_TOKEN
        supplied = request.headers.get("Authorization", "")
        if not expected or not hmac.compare_digest(
            supplied.encode(), f"Bearer {expected}".encode()
        ):
            return error_response(401, "Invalid or missing service token.")
        return view(request, *args, **kwargs)

    return wrapper
