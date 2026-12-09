import secrets
import string
from functools import partial

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from shortener.models import ShortURL
from shortener.services.previews import preview_reset
from shortener.tasks import queue_preview

ALPHABET = string.ascii_letters + string.digits
CODE_LENGTH = 7
MAX_ATTEMPTS = 5
FREE_ACTIVE_URL_LIMIT = 10


class ShortCodeUnavailable(APIException):
    status_code = 503
    default_detail = "Could not generate a unique short code. Please try again."
    default_code = "short_code_unavailable"


class ActiveURLLimitReached(PermissionDenied):
    default_detail = (
        f"Free accounts can have at most {FREE_ACTIVE_URL_LIMIT} active URLs. "
        "Deactivate one or upgrade to Premium."
    )
    default_code = "active_url_limit"


class LinkDisabledByModerator(PermissionDenied):
    default_detail = "This link was disabled by a moderator and can't be reactivated."
    default_code = "disabled_by_moderator"


def _alias_taken():
    return ValidationError({"custom_alias": ["This alias is already taken."]})


def _is_live(url):
    """Python twin of active_urls(), for a single object already in memory."""
    return url.is_active and (url.expires_at is None or url.expires_at > timezone.now())


def _check_active_url_limit(owner):
    """Raise if a Free owner is at the cap. Must run inside transaction.atomic().

    The owner's row is locked first so two concurrent requests can't both
    count 9 and both insert: the second waits here until the
    first commits, then counts again.
    """
    if owner.is_premium:
        return
    get_user_model().objects.select_for_update().get(pk=owner.pk)
    if ShortURL.objects.for_owner(owner).active_urls().count() >= FREE_ACTIVE_URL_LIMIT:
        raise ActiveURLLimitReached()


def generate_code(length=CODE_LENGTH):
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def create_short_url(
    original_url,
    owner,
    *,
    custom_alias=None,
    expires_at=None,
    is_active=True,
    tags=(),
    code_generator=generate_code,
):
    with transaction.atomic():
        if is_active:
            _check_active_url_limit(owner)
        for _ in range(MAX_ATTEMPTS):
            code = code_generator()
            # Codes and aliases share /<code>/, so never hand out someone's alias.
            if ShortURL.objects.filter(custom_alias=code).exists():
                continue
            try:
                with transaction.atomic():
                    url = ShortURL.objects.create(
                        original_url=original_url,
                        short_code=code,
                        custom_alias=custom_alias,
                        owner=owner,
                        expires_at=expires_at,
                        is_active=is_active,
                    )
                    url.tags.set(tags)
                    transaction.on_commit(partial(queue_preview, url.pk))
                    return url
            except IntegrityError:
                # a new code fixes a code collision; nothing fixes a taken alias.
                if custom_alias and ShortURL.objects.filter(custom_alias=custom_alias).exists():
                    raise _alias_taken() from None
                continue
        raise ShortCodeUnavailable()


def update_short_url(url, *, tags=None, by_moderator=False, **changes):
    """Apply changes, enforcing the Free cap if the URL becomes active again.

    A moderator's is_active decision is recorded in disabled_by_moderator, and
    only a moderator can lift it: the owner's API refuses to reactivate such a
    link. Saves only the changed columns, so a click recorded meanwhile isn't
    overwritten by a stale click_count. The only unique column a client can
    change is custom_alias, so an IntegrityError here means another request
    took the alias first.
    """
    new_address = "original_url" in changes and changes["original_url"] != url.original_url
    if new_address:
        changes.update(preview_reset())
    if by_moderator and "is_active" in changes:
        changes["disabled_by_moderator"] = not changes["is_active"]
    elif url.disabled_by_moderator and changes.get("is_active"):
        raise LinkDisabledByModerator()

    try:
        with transaction.atomic():
            was_live = _is_live(url)
            for field, value in changes.items():
                setattr(url, field, value)
            if not was_live and _is_live(url):
                _check_active_url_limit(url.owner)
                if url.archived_at is not None:
                    url.archived_at = None
                    changes["archived_at"] = None
            url.save(update_fields=list(changes))
            if tags is not None:
                url.tags.set(tags)
            if new_address:
                transaction.on_commit(partial(queue_preview, url.pk))
            return url
    except IntegrityError:
        raise _alias_taken() from None
