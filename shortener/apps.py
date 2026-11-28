from django.apps import AppConfig


class ShortenerConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "shortener"

    def ready(self):
        from shortener import signals  # noqa: F401  (registers the cache-invalidation receivers)
