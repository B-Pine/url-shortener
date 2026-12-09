"""A circuit breaker whose state lives in Redis, shared by every worker process.

Like a household breaker: after too many failures it "opens" and calls fail
at once, without touching the network, for a cool-off period. Then it lets
exactly one trial call through ("half-open"): success closes it, failure
opens it again.

State is three Redis keys, not a dict in memory: each process would otherwise
count only its own failures and trip at a different moment.

    <name>:failures  failures in the current window (atomic INCR, TTL = window)
    <name>:open      exists while open (TTL = open period, set with NX)
    <name>:tripped   exists from opening until a trial call succeeds
    <name>:probe     the single trial call in progress (NX, short TTL)

closed = no open, no tripped. open = open. half-open = tripped without open.

If Redis is unreachable, the breaker lets calls through (fails open): it is
an optimization, like the redirect cache, never a reason to stop working.
"""

import logging

from django.core.cache import cache

from core.dependencies import REDIS_ERRORS
from core.observability.metrics import CIRCUIT_BREAKER_TRANSITIONS

logger = logging.getLogger(__name__)

# Longer than the slowest trial call (connect 2 s + read 10 s), so a probe that
# crashed without reporting frees the slot for another one.
PROBE_TIMEOUT = 30


class CircuitBreaker:
    def __init__(self, name, *, kind, threshold, window, open_seconds):
        self.name = name
        self.kind = kind  # metric label: low cardinality ("domain", never the domain itself)
        self.threshold = threshold
        self.window = window
        self.open_seconds = open_seconds
        self._failures = f"breaker:{name}:failures"
        self._open = f"breaker:{name}:open"
        self._tripped = f"breaker:{name}:tripped"
        self._probe = f"breaker:{name}:probe"

    def allow_request(self) -> bool:
        """May a call go out now? Closed: yes. Open: no. Half-open: one caller only."""
        try:
            if cache.get(self._open) is not None:
                return False
            if cache.get(self._tripped) is not None:
                return bool(cache.add(self._probe, 1, PROBE_TIMEOUT))
        except REDIS_ERRORS:
            logger.warning("Circuit breaker %s can't reach Redis; allowing the call.", self.name)
        return True

    def seconds_until_retry(self) -> int:
        """Time left in the open period (0 when not open)."""
        try:
            # ttl() is a django-redis extra, not part of Django's cache API.
            return max(int(cache.ttl(self._open) or 0), 0)  # type: ignore[attr-defined]
        except REDIS_ERRORS:
            return 0

    def record_success(self) -> None:
        try:
            was_tripped = cache.get(self._tripped) is not None
            cache.delete_many([self._failures, self._tripped, self._probe])
        except REDIS_ERRORS:
            return
        if was_tripped:
            self._transition("closed")

    def record_failure(self) -> None:
        try:
            if cache.get(self._tripped) is not None:
                self._trip()  # the trial call failed: open again
                return
            cache.add(self._failures, 0, self.window)
            if cache.incr(self._failures) >= self.threshold:
                self._trip()
        except REDIS_ERRORS:
            logger.warning("Circuit breaker %s can't reach Redis; failure not counted.", self.name)

    def _trip(self) -> None:
        # add() = SET NX: simultaneous failures can't keep pushing the end of
        # the open period further away.
        if cache.add(self._open, 1, self.open_seconds):
            cache.set(self._tripped, 1, self.open_seconds * 10)
            cache.delete_many([self._failures, self._probe])
            self._transition("open")

    def _transition(self, state: str) -> None:
        CIRCUIT_BREAKER_TRANSITIONS.labels(self.kind, state).inc()
        logger.warning("Circuit breaker %s is now %s.", self.name, state)
