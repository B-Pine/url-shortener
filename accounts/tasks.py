from celery import shared_task
from django.core.management import call_command


@shared_task
def flush_expired_tokens_task():
    """Delete expired refresh tokens from the blacklist tables.

    Every login adds a row to OutstandingToken; expired ones can never be used
    again, so they're only dead weight. Wraps SimpleJWT's own management command.
    """
    call_command("flushexpiredtokens")
