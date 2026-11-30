# Loads the Celery app whenever Django starts, so @shared_task functions use
# this app's settings (broker URL, eager mode in tests) in the web process too.
from .celery import app as celery_app

__all__ = ("celery_app",)
