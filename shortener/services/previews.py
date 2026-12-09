"""Store link previews on ShortURL.

QuerySet.update() is used on purpose: one UPDATE that only touches the
preview columns, so it can't overwrite a click count or an edit made while the
page was being fetched. It sends no post_save signal, and doesn't need one:
the redirect cache holds only url_id and original_url, which this never changes.
"""

from shortener.models import PreviewStatus, ShortURL
from shortener.services.preview_client import Preview

# Applied when original_url changes: the old preview describes another page.
PREVIEW_RESET = {
    "title": "",
    "description": "",
    "favicon": "",
    "preview_status": PreviewStatus.PENDING,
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
