import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

import dj_database_url
from celery.schedules import crontab
from decouple import Csv, config

# true when running "manage.py test"
TESTING = sys.argv[1:2] == ["test"]

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent


# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = config("SECRET_KEY")
# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = config("DEBUG", default=False, cast=bool)

ALLOWED_HOSTS = config("ALLOWED_HOSTS", default="localhost, 127.0.0.1", cast=Csv())
NUM_PROXIES = config("NUM_PROXIES", default=0, cast=int)

USE_TLS = config("USE_TLS", default=False, cast=bool)
SECURE_SSL_REDIRECT = USE_TLS

# Container healthchecks probe plain http://localhost inside the network.
SECURE_REDIRECT_EXEMPT = [r"^health/?$", r"^metrics$"]
SESSION_COOKIE_SECURE = USE_TLS
CSRF_COOKIE_SECURE = USE_TLS

# HSTS: browsers refuse plain HTTP to this host for a year once they've seen it.
SECURE_HSTS_SECONDS = config("SECURE_HSTS_SECONDS", default=31536000 if USE_TLS else 0, cast=int)
SECURE_HSTS_INCLUDE_SUBDOMAINS = USE_TLS

if USE_TLS and NUM_PROXIES:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
CSRF_TRUSTED_ORIGINS = config("CSRF_TRUSTED_ORIGINS", default="", cast=Csv())

# HSTS preload means asking browsers to hard-code this domain as HTTPS-only,
# which is very hard to undo; it's a deliberate per-domain decision, not a default.
SILENCED_SYSTEM_CHECKS = ["security.W021"]

# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "drf_spectacular",
    "accounts",
    "shortener",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "core.observability.middleware.RequestLoggingMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {"default": dj_database_url.parse(config("DATABASE_URL"))}
DATABASES["default"]["CONN_MAX_AGE"] = config(
    "DB_CONN_MAX_AGE", default=60, cast=int
)  # keep the connection open for up to 60 s and reuse it
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True  # before reusing it, check it's still alive
DATABASES["default"].setdefault("OPTIONS", {})["connect_timeout"] = 5

# Django's own Argon2PasswordHasher must not be listed as well: it uses the same
# algorithm name, and the last hasher with a name wins when verifying.
PASSWORD_HASHERS = [
    "accounts.hashers.OWASPArgon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

if TESTING:
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


# Password hashes allowed at once per web worker process (login, sign-up).
# Total across the server = workers x this. See accounts/services/hashing.py.
PASSWORD_HASH_SLOTS = config("PASSWORD_HASH_SLOTS", default=1, cast=int)

# Shared by every Gunicorn worker and Celery process (unlike the per-process
# default LocMem cache), so throttle counts and cached redirects are the same
# everywhere. Database 0 is the cache; Celery's queue uses another one.
CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": config("REDIS_URL"),
        "KEY_PREFIX": "test" if TESTING else "",
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            # Fail fast instead of hanging a request when Redis is unreachable.
            "SOCKET_CONNECT_TIMEOUT": 1,
            "SOCKET_TIMEOUT": 1,
        },
    }
}


AUTH_USER_MODEL = "accounts.User"

LOG_FORMAT = config("LOG_FORMAT", default="json")  # "plain" for readable dev logs

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "json": {"()": "core.observability.log_format.JsonFormatter"},
        "plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": LOG_FORMAT},
    },
    # Everything (our apps, Celery, security events) reaches the console via root.
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        # Replaces Django's default handler, which prints only when DEBUG=True:
        # 500 tracebacks (django.request, ERROR) must be logged in production too.
        "django": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "django.db.backends": {
            "handlers": ["console"],
            "level": config("DB_LOG_LEVEL", default="INFO"),
            "propagate": False,
        },
    },
}


# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 15},
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = "en-us"

TIME_ZONE = "UTC"

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.1/howto/static-files/

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

MAILERS: dict[str, dict[str, Any]]
if DEBUG:
    MAILERS = {
        "default": {
            "BACKEND": "django.core.mail.backends.console.EmailBackend",
        },
    }
else:
    MAILERS = {
        "default": {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": {
                "host": config("EMAIL_HOST", default="localhost"),
                "port": config("EMAIL_PORT", default=587, cast=int),
                "username": config("EMAIL_HOST_USER", default=""),
                "password": config("EMAIL_HOST_PASSWORD", default=""),
                "use_tls": config("EMAIL_USE_TLS", default=True, cast=bool),
            },
        }
    }

# Celery: Redis database 1 is the task queue (database 0 is the cache, which
# tests clear). Clicks are fire-and-forget, so no results are stored.
CELERY_BROKER_URL = config("CELERY_BROKER_URL")
CELERY_TASK_IGNORE_RESULT = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# If Redis is unreachable, fail fast so the caller can fall back (no retry loop
# inside .delay(), no long connection wait).
CELERY_TASK_PUBLISH_RETRY = False
CELERY_BROKER_TRANSPORT_OPTIONS = {"socket_connect_timeout": 1}
# Tests run tasks inline instead of needing a worker.
CELERY_TASK_ALWAYS_EAGER = TESTING
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_WORKER_HIJACK_ROOT_LOGGER = False

# Beat (the scheduler) puts these tasks on the queue at the given times; the
# worker runs them. Run exactly one Beat process, or every job runs twice.
CELERY_TIMEZONE = TIME_ZONE
CELERY_BEAT_SCHEDULE = {
    "flush-expired-tokens": {
        "task": "accounts.tasks.flush_expired_tokens_task",
        "schedule": crontab(hour=3, minute=0),
    },
    "archive-expired-urls": {
        "task": "shortener.tasks.archive_expired_urls_task",
        "schedule": crontab(hour=2, minute=30),
    },
    "sweep-pending-previews": {
        "task": "shortener.tasks.sweep_pending_previews_task",
        "schedule": crontab(minute="*/10"),
    },
}

REST_FRAMEWORK = {
    "EXCEPTION_HANDLER": "core.api.exceptions.custom_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "core.api.pagination.StandardResultsSetPagination",
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        # kept for admin and browsable API (CSRF-Protected)
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "10000/min" if TESTING else "60/min",
        "user": "10000/min" if TESTING else "120/min",
        "redirect": "10000/min" if TESTING else "300/min",
        "login": "5/min",
        "login_username": "10/hour",
        "register": "10/hour",
        "password_change": "5/hour",
        "refresh": "30/min",
    },
    # Only trust X-Forwarded-For when a proxy we control sets it. 0 = use the
    # connecting IP; behind N proxies, set NUM_PROXIES=N in the environment.
    "NUM_PROXIES": NUM_PROXIES,
}

SIMPLE_JWT = {
    # access token cannot be revoked, so keeping them short:
    # after logout a leaked one is useful atmost 5 minutes.
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=5),
    # Fixed lifetime, deliberately not rotated: SimpleJWT gives each rotated
    # token a fresh expiry and has no reuse detection, so a thief who refreshes
    # first could keep a session alive indefinitely. Logout blacklists it.
    "REFRESH_TOKEN_LIFETIME": timedelta(days=1),
    "SIGNING_KEY": config("JWT_SIGNING_KEY", default=SECRET_KEY),
    "CHECK_REVOKE_TOKEN": True,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "URL Shortener API",
    "DESCRIPTION": "Create short URLs and redirect to the original.",
    "VERSION": "1.0.0",
}

# GeoLite2 City database for click geolocation; empty = geolocation off.
GEOIP_PATH = config("GEOIP_PATH", default="")

# Bearer token Prometheus must send to /metrics; empty = endpoint disabled (404).
METRICS_TOKEN = config("METRICS_TOKEN", default="")

PREVIEW_SERVICE_URL = "" if TESTING else config("PREVIEW_SERVICE_URL", default="")
PREVIEW_SERVICE_TOKEN = config("PREVIEW_SERVICE_TOKEN", default="")
# Read timeout above the service's own 8 s budget for fetching a site.
PREVIEW_CONNECT_TIMEOUT = config("PREVIEW_CONNECT_TIMEOUT", default=2, cast=float)
PREVIEW_READ_TIMEOUT = config("PREVIEW_READ_TIMEOUT", default=10, cast=float)

# Retries: capped exponential backoff with full jitter (5, 10, 20, 40, 80 s
# windows, about 2.5 minutes at most). Longer outages: the sweeper below.
PREVIEW_MAX_RETRIES = config("PREVIEW_MAX_RETRIES", default=5, cast=int)
PREVIEW_RETRY_BASE = config("PREVIEW_RETRY_BASE", default=5, cast=int)
PREVIEW_RETRY_CAP = config("PREVIEW_RETRY_CAP", default=300, cast=int)
# Per worker process, so a backlog drains gradually instead of all at once.
PREVIEW_TASK_RATE_LIMIT = config("PREVIEW_TASK_RATE_LIMIT", default="60/m")

# Circuit breakers (state in Redis). Preview service: 5 failures within 60 s
# opens it for 60 s. A single website: 3 failures within 5 min, open 15 min.
PREVIEW_BREAKER_THRESHOLD = config("PREVIEW_BREAKER_THRESHOLD", default=5, cast=int)
PREVIEW_BREAKER_WINDOW = config("PREVIEW_BREAKER_WINDOW", default=60, cast=int)
PREVIEW_BREAKER_OPEN = config("PREVIEW_BREAKER_OPEN", default=60, cast=int)
DOMAIN_BREAKER_THRESHOLD = config("DOMAIN_BREAKER_THRESHOLD", default=3, cast=int)
DOMAIN_BREAKER_WINDOW = config("DOMAIN_BREAKER_WINDOW", default=300, cast=int)
DOMAIN_BREAKER_OPEN = config("DOMAIN_BREAKER_OPEN", default=900, cast=int)

# Sweeper (Beat, every 10 min): re-queue previews still "pending" after
# PREVIEW_SWEEP_AFTER seconds (well past the retry window), at most
# PREVIEW_SWEEP_BATCH per run, spread over PREVIEW_SWEEP_SPREAD seconds;
# give up (failed) after PREVIEW_GIVE_UP_DAYS.
PREVIEW_SWEEP_AFTER = config("PREVIEW_SWEEP_AFTER", default=900, cast=int)
PREVIEW_SWEEP_BATCH = config("PREVIEW_SWEEP_BATCH", default=100, cast=int)
PREVIEW_SWEEP_SPREAD = config("PREVIEW_SWEEP_SPREAD", default=300, cast=int)
PREVIEW_GIVE_UP_DAYS = config("PREVIEW_GIVE_UP_DAYS", default=7, cast=int)
# How long a URL counts as "already queued" (so the sweeper doesn't start a
# second chain of retries for it). Longer than the longest possible chain:
# 6 attempts, each waiting at most a 15-minute domain breaker.
PREVIEW_QUEUED_TTL = config("PREVIEW_QUEUED_TTL", default=7200, cast=int)
