import logging

from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from config.dependencies import check_database, check_redis

logger = logging.getLogger(__name__)

CHECKS = {"database": check_database, "redis": check_redis}


@never_cache
@require_GET
def health_view(request):
    """Readiness-style check of Postgres and Redis, for Docker and load balancers.

    503 only when the database is down: nothing works without it. Redis down
    gives 200 "degraded", because redirects fall back to Postgres; failing
    here would pull every container (they share one Redis) out of traffic.
    A plain Django view: public, no authentication, no throttling.
    """
    checks = {}
    for name, check in CHECKS.items():
        try:
            check()
            checks[name] = "ok"
        except Exception:  # any failure means "down"; the log keeps the reason
            logger.warning("Health check failed: %s", name, exc_info=True)
            checks[name] = "down"

    if checks["database"] == "down":
        status, code = "unavailable", 503
    elif "down" in checks.values():
        status, code = "degraded", 200
    else:
        status, code = "ok", 200
    return JsonResponse({"status": status, "checks": checks}, status=code)
