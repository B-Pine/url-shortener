from django.conf import settings
from django.db import models
from django.utils import timezone

from .managers import URLManager
from .tag import Tag


class PreviewStatus(models.TextChoices):
    PENDING = "pending"
    OK = "ok"
    FAILED = "failed"


class ShortURL(models.Model):
    original_url = models.URLField(max_length=2048)
    short_code = models.CharField(max_length=10, unique=True)
    custom_alias = models.CharField(max_length=30, null=True, unique=True, blank=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="urls",
    )
    is_active = models.BooleanField(default=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    title = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    favicon = models.URLField(max_length=2048, blank=True)
    preview_status = models.CharField(
        max_length=10, choices=PreviewStatus.choices, default=PreviewStatus.PENDING
    )
    preview_requested_at = models.DateTimeField(default=timezone.now)
    click_count = models.PositiveIntegerField(default=0)
    tags = models.ManyToManyField(Tag, related_name="urls", blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    disabled_by_moderator = models.BooleanField(default=False)
    objects = URLManager()

    # The alias as loaded from the database, so changing it can also clear the
    # old alias's cached redirect (see shortener/signals.py).
    _loaded_alias: str | None = None

    def __str__(self):
        return f"{self.short_code} -> {self.original_url}"

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        instance._loaded_alias = instance.__dict__.get("custom_alias")
        return instance
