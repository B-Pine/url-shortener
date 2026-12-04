import hmac
import os

from django.conf import settings
from django.http import Http404, HttpResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    REGISTRY,
    CollectorRegistry,
    generate_latest,
    multiprocess,
)


@never_cache
@require_GET
def metrics_view(request):
    """Prometheus scrape endpoint, protected by a bearer token.

    404 unless METRICS_TOKEN is set and the request sends it, so the endpoint
    can't be discovered. Under Gunicorn each worker process keeps its own
    counters; in multiprocess mode (PROMETHEUS_MULTIPROC_DIR) every worker
    writes them to files there, and this view adds them all up.
    """
    token = settings.METRICS_TOKEN
    supplied = request.headers.get("Authorization", "")
    if not token or not hmac.compare_digest(supplied.encode(), f"Bearer {token}".encode()):
        raise Http404
    if "PROMETHEUS_MULTIPROC_DIR" in os.environ:
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
    else:
        registry = REGISTRY
    return HttpResponse(generate_latest(registry), content_type=CONTENT_TYPE_LATEST)
