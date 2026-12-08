import threading
from contextlib import contextmanager

from django.conf import settings
from rest_framework.exceptions import APIException

from core.observability.security_logs import log_security_event

# One per Gunicorn worker process, shared by its threads. Not in Redis: this
# limits how many hashes run at once *in this process* (memory, threads), which
# a process can count for itself, and it can never get stuck after a crash.
HASH_SLOTS = threading.BoundedSemaphore(settings.PASSWORD_HASH_SLOTS)


class HashingBusy(APIException):
    status_code = 503
    default_detail = "The server is busy. Please retry in a moment."
    default_code = "hashing_busy"
    wait = 1  # DRF turns this into a Retry-After header


@contextmanager
def password_hash_slot(request):
    """Run a password hash only if a slot is free in this process; else 503.

    Argon2 is slow and memory-hungry on purpose (Django's default is about
    100 MB per hash). Without a cap, a login flood from many IPs puts a hash on
    every thread: memory climbs and redirects wait behind logins. Not waiting
    for a slot (blocking=False) is the point: a waiting request still holds
    its thread, which would starve redirects all the same.
    """
    if not HASH_SLOTS.acquire(blocking=False):
        log_security_event("hashing_busy", request, status=503)
        raise HashingBusy()
    try:
        yield
    finally:
        HASH_SLOTS.release()
