import secrets
import string

from django.db import IntegrityError, transaction
from rest_framework.exceptions import APIException

from shortener.models import ShortURL

ALPHABET = string.ascii_letters + string.digits
CODE_LENGTH = 7
MAX_ATTEMPTS = 5


class ShortCodeUnavailable(APIException):
    status_code = 503
    default_detail = "Could not generate a unique short code. Please try again."
    default_code = "short_code_unavailable"


def generate_code(length=CODE_LENGTH):
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def create_short_url(
    original_url,
    owner,
    *,
    expires_at=None,
    is_active=True,
    tags=(),
    code_generator=generate_code,
):
    for _ in range(MAX_ATTEMPTS):
        try:
            with transaction.atomic():
                url = ShortURL.objects.create(
                    original_url=original_url,
                    short_code=code_generator(),
                    owner=owner,
                    expires_at=expires_at,
                    is_active=is_active,
                )
                url.tags.set(tags)
                return url
        except IntegrityError:
            continue
    raise ShortCodeUnavailable()
