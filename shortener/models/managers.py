from django.db import models
from django.db.models import Q
from django.utils import timezone


class ShortURLQuerySet(models.QuerySet):
    def active_urls(self):
        now = timezone.now()
        return self.filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now), is_active=True)

    def expired_urls(self):
        return self.filter(expires_at__lte=timezone.now())

    def popular_urls(self):
        return self.order_by("-click_count", "-created_at")

    def with_relations(self):
        return self.select_related("owner").prefetch_related("tags")

    def for_owner(self, user):
        """URLs owned by user: the base of every per-user query (API, Free cap, analytics)."""
        return self.filter(owner=user)

    def matching_code(self, code):
        """URLs reachable at /<code>/: by generated short code or by custom alias."""
        return self.filter(Q(short_code=code) | Q(custom_alias=code))


URLManager = models.Manager.from_queryset(ShortURLQuerySet)
