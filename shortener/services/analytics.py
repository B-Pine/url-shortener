from datetime import timedelta

from django.db.models import Count, Q
from django.utils import timezone


def get_url_analytics(url):
    week_ago = timezone.now() - timedelta(days=7)
    totals = url.clicks.aggregate(
        total=Count("id"),
        last_7_days=Count("id", filter=Q(clicked_at__gte=week_ago)),
    )
    by_country = url.clicks.values("country").annotate(clicks=Count("id")).order_by("-clicks")
    return {**totals, "by_country": list(by_country)}
