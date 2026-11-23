from datetime import datetime, time, timedelta

from django.utils import timezone

DEFAULT_DAYS = 30


def get_url_analytics(url, *, days=DEFAULT_DAYS):
    """Click analytics for one URL over the last `days` calendar days, today included.

    Three queries: totals, the daily series, and the country breakdown. Days
    without clicks are filled with 0 so the series has no gaps for charts.
    Country stays "Unknown" until IP geolocation is added (Module 8 click task).
    """
    today = timezone.localdate()
    first_day = today - timedelta(days=days - 1)
    start = timezone.make_aware(datetime.combine(first_day, time.min))

    clicks = url.clicks.all()
    recent = clicks.since(start)
    totals = clicks.totals(since=start)

    per_day = {row["day"]: row["clicks"] for row in recent.daily_counts()}
    daily = [
        {"date": day, "clicks": per_day.get(day, 0)}
        for day in (first_day + timedelta(days=n) for n in range(days))
    ]
    by_country = [
        {"country": row["country"] or "Unknown", "clicks": row["clicks"]}
        for row in recent.by_country()
    ]

    return {
        "short_code": url.short_code,
        "days": days,
        "total_clicks": totals["total"],
        "clicks_in_period": totals["recent"],
        "daily": daily,
        "by_country": by_country,
    }
