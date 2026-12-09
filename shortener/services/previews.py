"""Store link previews on ShortURL.

QuerySet.update() is used on purpose: one UPDATE that only touches the
preview columns, so it can't overwrite a click count or an edit made while the
page was being fetched. It sends no post_save signal, and doesn't need one:
the redirect cache holds only url_id and original_url, which this never changes.
"""

from datetime import timedelta

from django.utils import timezone

from shortener.models import PreviewStatus, ShortURL
from shortener.services.preview_client import Preview


def preview_reset() -> dict:
    """Changes to apply when original_url changes: the old preview describes another page."""
    return {
        "title": "",
        "description": "",
        "favicon": "",
        "preview_status": PreviewStatus.PENDING,
        "preview_requested_at": timezone.now(),
    }


def save_preview(url_id: int, original_url: str, preview: Preview) -> bool:
    """Save the preview, unless the URL was deleted or now points elsewhere.

    Filtering on original_url too means a fetch of the old address that
    finishes after the owner changed it is simply dropped (the new address
    has its own task).
    """
    updated = ShortURL.objects.filter(pk=url_id, original_url=original_url).update(
        title=preview.title,
        description=preview.description,
        favicon=preview.favicon,
        preview_status=PreviewStatus.OK,
    )
    return updated == 1


def mark_preview_failed(url_id: int, original_url: str) -> None:
    ShortURL.objects.filter(pk=url_id, original_url=original_url).update(
        preview_status=PreviewStatus.FAILED
    )


def stale_pending_previews(*, older_than: timedelta, give_up_after: timedelta, limit: int):
    """Ids of previews still pending after older_than, oldest first, at most limit.

    Older than give_up_after: not returned (see give_up_old_previews).
    """
    now = timezone.now()
    return list(
        ShortURL.objects.filter(
            preview_status=PreviewStatus.PENDING,
            preview_requested_at__lt=now - older_than,
            preview_requested_at__gte=now - give_up_after,
        )
        .order_by("preview_requested_at")
        .values_list("pk", flat=True)[:limit]
    )


def give_up_old_previews(*, older_than: timedelta) -> int:
    """Mark previews pending for longer than older_than as failed. Returns how many."""
    return ShortURL.objects.filter(
        preview_status=PreviewStatus.PENDING,
        preview_requested_at__lt=timezone.now() - older_than,
    ).update(preview_status=PreviewStatus.FAILED)
