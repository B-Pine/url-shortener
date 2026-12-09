"""Settings for the URL Preview Service.

A small, separate Django project: no database, no admin, no sessions, no users.
The main app calls it over HTTP with a shared service token and stores the
results itself, so this service keeps no state.
"""

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

TESTING = sys.argv[1:2] == ["test"]

# Fail fast: the container must not start without its secrets.
SECRET_KEY = os.environ["PREVIEW_SECRET_KEY"] if not TESTING else "test-only"
PREVIEW_SERVICE_TOKEN = os.environ.get("PREVIEW_SERVICE_TOKEN", "")

DEBUG = os.environ.get("DEBUG", "False") == "True"
# "preview" is the Compose service name the main app uses to reach it.
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "preview,localhost,127.0.0.1").split(",")

INSTALLED_APPS = ["previews"]

# No CSRF middleware: callers authenticate with a header token, not cookies,
# and CSRF attacks only work by riding cookies a browser sends automatically.
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "preview_project.urls"
WSGI_APPLICATION = "preview_project.wsgi.application"

# Stateless: the main app stores the metadata on ShortURL.
DATABASES: dict = {}

# Fetching other sites. Seconds and bytes; every value can be tuned from the
# environment without a code change. Total < the main app's read timeout for
# this service, and < Gunicorn's 30 s worker timeout.
PREVIEW_CONNECT_TIMEOUT = float(os.environ.get("PREVIEW_CONNECT_TIMEOUT", "3"))
PREVIEW_READ_TIMEOUT = float(os.environ.get("PREVIEW_READ_TIMEOUT", "5"))
PREVIEW_TOTAL_TIMEOUT = float(os.environ.get("PREVIEW_TOTAL_TIMEOUT", "8"))
PREVIEW_MAX_BYTES = int(os.environ.get("PREVIEW_MAX_BYTES", str(1024 * 1024)))
PREVIEW_MAX_REDIRECTS = int(os.environ.get("PREVIEW_MAX_REDIRECTS", "3"))

USE_TZ = True
TIME_ZONE = "UTC"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
