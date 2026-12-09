from prometheus_client import Counter, Histogram

# Labels must stay low-cardinality: every distinct value is a new time series.
# Never label by short code, user, IP or raw path.
KNOWN_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}

HTTP_REQUESTS = Counter(
    "http_requests", "HTTP requests by method, view name and status.", ["method", "view", "status"]
)
HTTP_LATENCY = Histogram(
    "http_request_duration_seconds",
    "Request duration by method and view name.",
    ["method", "view"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
REDIRECT_CACHE = Counter(
    "redirect_cache_lookups", "Redirect cache lookups by result: hit, miss or error.", ["result"]
)
CLICK_RECORDINGS = Counter(
    "click_recordings", "How redirect clicks were recorded: queued or direct.", ["mode"]
)
SECURITY_EVENTS = Counter("security_events", "Security events by type.", ["event"])

PREVIEW_FETCHES = Counter(
    "preview_fetches",
    "Preview fetches by result: ok, rejected, unavailable, misconfigured or short_circuited.",
    ["result"],
)
# breaker: "preview_service" or "domain" (never the domain name: unbounded labels).
CIRCUIT_BREAKER_TRANSITIONS = Counter(
    "circuit_breaker_transitions",
    "Circuit breakers opening and closing, by breaker kind and new state.",
    ["breaker", "state"],
)


def method_label(method):
    """Anyone can send any HTTP method; unknown ones share one label."""
    return method if method in KNOWN_METHODS else "OTHER"
