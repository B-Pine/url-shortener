from django.db import models
from django.db.models import Case, Count, Q, When
from django.db.models.functions import TruncDate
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

    def by_code(self, code):
        """The one URL at /<code>/, or None.

        Codes and aliases share a namespace, checked in app code before insert.
        If a race ever let a short code and an alias collide, the short code
        wins (it is the permanent identity), so lookups never fail with
        MultipleObjectsReturned.
        """
        return (
            self.matching_code(code)
            .order_by(Case(When(short_code=code, then=0), default=1))
            .first()
        )

    def archivable(self, cutoff):
        """Expired at or before cutoff and not archived yet."""
        return self.filter(expires_at__lte=cutoff, archived_at__isnull=True)


URLManager = models.Manager.from_queryset(ShortURLQuerySet)


class ClickQuerySet(models.QuerySet):
    def since(self, moment):
        return self.filter(clicked_at__gte=moment)

    def totals(self, since):
        """All-time and recent counts in one query (conditional aggregation)."""
        return self.aggregate(
            total=Count("id"),
            recent=Count("id", filter=Q(clicked_at__gte=since)),
        )

    def daily_counts(self):
        """One row per calendar day that has clicks: GROUP BY the date part of clicked_at."""
        return (
            self.annotate(day=TruncDate("clicked_at"))
            .values("day")
            .annotate(clicks=Count("id"))
            .order_by("day")
        )

    def by_country(self):
        return self.values("country").annotate(clicks=Count("id")).order_by("-clicks", "country")


ClickManager = models.Manager.from_queryset(ClickQuerySet)
