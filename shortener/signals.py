from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from shortener.models import ShortURL
from shortener.services.redirect_cache import invalidate_redirects


@receiver(post_save, sender=ShortURL)
@receiver(post_delete, sender=ShortURL)
def clear_cached_redirect(sender, instance, **kwargs):
    """Any save or delete of a URL clears its cached redirects.

    Covers the API, the admin and the shell. Bulk queryset.update() and
    .delete() don't send these signals, so code using them (the nightly
    archive job) must call invalidate_redirects() itself.
    """
    invalidate_redirects(instance.short_code, instance.custom_alias, instance._loaded_alias)
