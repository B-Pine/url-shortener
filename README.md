# URL Shortener Microservice

A URL shortener (like Bitly or TinyURL) built with Django and Django REST Framework, running in Docker with PostgreSQL, Redis, and Celery. Built over five modules; this is **Module 8**: Redis caching for redirects, Celery background tasks for click tracking and nightly cleanup, structured JSON logging, Prometheus metrics, health checks, and production security hardening.

Design decisions, the data model, security notes, and known limitations are in **[docs/DESIGN.md](docs/DESIGN.md)**.

## Tech Stack

Python 3.12 · Django 6.1 + Django REST Framework · PostgreSQL 16 · Redis 7 (`django-redis`) · Celery 5 (worker + Beat) · SimpleJWT · Argon2 · Prometheus (`prometheus-client`) · MaxMind GeoLite2 · django-filter · drf-spectacular (Swagger) · Gunicorn · WhiteNoise · Docker Compose · pre-commit with Ruff and mypy · coverage.py

## Architecture

```mermaid
flowchart LR
    C[Client / Browser] --> G[Gunicorn: web]

    G --> R["redirect_view<br/>(public)"]
    G --> H["/health<br/>(public)"]
    G --> P["DRF API /api/v1/<br/>auth → permissions → throttles → views"]

    R -- "1. lookup" --> RC[("Redis db 0<br/>cache + rate limits")]
    R -- "miss" --> DB[(PostgreSQL)]
    R -- "2. queue click" --> Q[("Redis db 1<br/>task queue")]
    P -.rate limits.-> RC
    P --> DB

    Q --> W[Celery worker]
    W -- "write Click + click_count" --> DB
    B["Celery Beat<br/>02:30 archive URLs<br/>03:00 flush tokens"] --> Q
    H -. "SELECT 1 / PING" .-> DB
    H -.-> RC
    M["Prometheus<br/>(optional)"] -- "scrape /metrics<br/>every 15 s" --> G
```

- **Redirect:** checks Redis first; on a miss it reads Postgres and caches the result. It never writes the click itself: it queues a task, and the worker stores it (write-behind).
- **API:** every request passes authentication, permissions, and rate limits (counted in Redis, shared by all workers) before the view.
- **Beat** puts the nightly jobs on the same queue; the worker runs them.
- **Prometheus** (optional, `monitoring` profile) scrapes the app's metrics: request rates, latency, cache hit ratio, security events. See [Monitoring](#monitoring).
- **If Redis is down,** redirects keep working from Postgres and record clicks directly; the API answers `503` (rate limits can't be enforced). See [DESIGN.md](docs/DESIGN.md#behaviour-when-redis-is-down).

## Performance

Redirect response time measured on the server (`duration_ms` in the request log), warm, median, Docker Desktop on WSL 2:

| Redirect | Median | Database work inside the request |
|---|---|---|
| Start of Module 8 | ~70 ms | new connection + SELECT + INSERT + UPDATE + transaction |
| Connection reuse (`CONN_MAX_AGE`) | ~21 ms | SELECT + INSERT + UPDATE + transaction |
| Cache miss | 13.6 ms | 1 SELECT (click written later by the worker) |
| **Cache hit** | **8.1 ms** | **0 queries** |

## Setup

**Prerequisites:** Docker Desktop and Git.

```bash
git clone https://github.com/B-Pine/url-shortener.git
cd url-shortener
cp .env.example .env
```

Optional, for click geolocation: create a free [MaxMind](https://www.maxmind.com/en/geolite2/signup) account, download **GeoLite2 City**, and put `GeoLite2-City.mmdb` in the `geoip/` folder. The file is licensed by MaxMind and is never committed; without it, locations show as "Unknown". MaxMind publishes updates regularly, and its licence requires using new versions and deleting old copies within 30 days.

Generate a secret key and paste it as `SECRET_KEY` in `.env` (wrap it in single quotes if it contains `$`):

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Build and start everything. Migrations run automatically when the `web` container starts:

```bash
docker compose up --build -d
docker compose ps
```

Five services start: `db` (PostgreSQL), `redis`, `web` (Gunicorn), `worker` (Celery), and `beat` (Celery's scheduler). `web` shows `(healthy)` once `/health` answers.

The API is at `http://localhost:8000/api/v1/`, the interactive docs at `http://localhost:8000/api/v1/docs/`, and the health check at `http://localhost:8000/health`. Create an account through the API (below), or a superuser for the admin at `/admin/`:

```bash
docker compose exec web python manage.py createsuperuser
```

New accounts are Free. Change a user's **Tier** in the admin (to Premium, or Admin for moderation access).

### Docker commands

```bash
docker compose ps                                        # services and health
docker compose logs -f web                               # API and redirect logs (JSON)
docker compose logs -f worker                            # background tasks
docker compose exec web python manage.py test            # run the tests
docker compose exec worker celery -A config inspect stats   # worker status and task counts
docker compose exec worker celery -A config call shortener.tasks.archive_expired_urls_task  # run a nightly job now
docker compose restart worker beat                       # after changing task code (no auto-reload)
docker compose down                                      # stop (data is kept)
docker compose down -v                                   # stop and delete the database and Redis data
docker compose -f docker-compose.yml up -d               # production-like (no dev override)
docker compose --profile monitoring up -d                # also start Prometheus (http://localhost:9090)
```

Running the tests clears the development cache too (the test suite empties Redis database 0). That only costs a few cache misses afterwards.

### Configuration

Settings are read from `.env` (see `.env.example`). Changes need `docker compose down` and `up -d`.

| Variable | Required | Description |
|---|---|---|
| `SECRET_KEY` | Yes | Django secret key |
| `DATABASE_URL` | Yes | e.g. `postgres://user:pass@db:5432/name` |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Yes | Used by the `db` container |
| `REDIS_URL` | Yes | Cache and rate limits, e.g. `redis://redis:6379/0` |
| `CELERY_BROKER_URL` | Yes | Task queue, a different Redis database, e.g. `redis://redis:6379/1` |
| `DEBUG` | No (`False`) | `True` for development only |
| `ALLOWED_HOSTS` | No (`localhost,127.0.0.1`) | Comma-separated; keep `localhost` for the container healthcheck, and add `web` if Prometheus scrapes the app |
| `USE_TLS` | No (`False`) | `True` when served over HTTPS: HTTPS redirect, HSTS, secure cookies |
| `CSRF_TRUSTED_ORIGINS` | No | e.g. `https://short.example.com`, for the admin behind HTTPS |
| `NUM_PROXIES` | No (`0`) | Trusted reverse proxies in front of the app; keep `0` unless a proxy you control sets `X-Forwarded-For` |
| `JWT_SIGNING_KEY` | No (`SECRET_KEY`) | Separate key for signing JWTs |
| `DB_CONN_MAX_AGE` | No (`60`) | Seconds to keep a database connection open between requests |
| `LOG_FORMAT` | No (`json`) | `plain` for readable development logs |
| `METRICS_TOKEN` | No (empty) | Bearer token Prometheus sends to `/metrics`; empty disables the endpoint (`404`) |
| `GEOIP_PATH` | No (empty) | Path to `GeoLite2-City.mmdb` inside the containers, e.g. `/geoip/GeoLite2-City.mmdb`; empty disables geolocation |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` | No | SMTP for production (`DEBUG=False`) |
| `WEB_CONCURRENCY` | No | Gunicorn workers in production |
| `DB_LOG_LEVEL` | No (`INFO`) | `DEBUG` logs every SQL query |
| `PASSWORD_HASH_SLOTS` | No (`1`) | Password hashes (login, sign-up) allowed at once per Gunicorn worker; extra requests get `503` with `Retry-After` |

## API

All `/api/v1/` endpoints need `Authorization: Bearer <access token>`, except the public auth endpoints. Full request and response schemas are in Swagger at `/api/v1/docs/`. `{code}` accepts a short code or a custom alias.

### Authentication

| Method | Endpoint | Description | Success |
|---|---|---|---|
| `POST` | `/api/v1/auth/register/` | Create a Free account | `201` |
| `POST` | `/api/v1/auth/login/` | Get an access token (5 min) and a refresh token (1 day) | `200` |
| `POST` | `/api/v1/auth/refresh/` | Get a new access token | `200` |
| `POST` | `/api/v1/auth/logout/` | Blacklist the refresh token | `200` |
| `POST` | `/api/v1/auth/password/change/` | Change password and sign out everywhere | `204` |

```bash
curl -X POST http://localhost:8000/api/v1/auth/register/ -H "Content-Type: application/json" \
  -d '{"username": "ana", "email": "ana@example.com", "password": "a-long-passphrase-123"}'

curl -X POST http://localhost:8000/api/v1/auth/login/ -H "Content-Type: application/json" \
  -d '{"username": "ana", "password": "a-long-passphrase-123"}'
# -> {"refresh": "...", "access": "..."}
```

Passwords need at least 15 characters. In Swagger: log in, click **Authorize**, and paste the `access` token.

### URLs, analytics, redirect, and health

| Method | Endpoint | Auth | Description | Success |
|---|---|---|---|---|
| `GET` | `/api/v1/urls/` | Required | List your URLs (paginated, filterable, sortable) | `200` |
| `POST` | `/api/v1/urls/` | Required | Create a short URL | `201` |
| `GET` | `/api/v1/urls/{code}/` | Required | Retrieve one of your URLs | `200` |
| `PUT` / `PATCH` | `/api/v1/urls/{code}/` | Required | Update one of your URLs (`{"is_active": false}` deactivates) | `200` |
| `DELETE` | `/api/v1/urls/{code}/` | Required | Delete one of your URLs and its clicks | `204` |
| `GET` | `/api/v1/analytics/{code}/?days=30` | Premium | Daily clicks and clicks by country | `200` |
| `GET` | `/{code}/` | Public | Redirect to the original URL; the click is recorded in the background | `302` |
| `GET` | `/health` | Public | Database and Redis status | `200` / `503` |
| `GET` | `/metrics` | Bearer `METRICS_TOKEN` | Prometheus metrics (`404` without the right token) | `200` |

```bash
curl -X POST http://localhost:8000/api/v1/urls/ \
  -H "Authorization: Bearer <access>" -H "Content-Type: application/json" \
  -d '{"original_url": "https://example.com/", "custom_alias": "my-link", "tags": ["Work"]}'
```

```json
{
  "original_url": "https://example.com/",
  "short_code": "aZ3kP9q",
  "custom_alias": "my-link",
  "short_url": "http://localhost:8000/my-link/",
  "tags": ["Work"],
  "is_active": true,
  "expires_at": null,
  "archived_at": null,
  "disabled_by_moderator": false,
  "click_count": 0,
  "created_at": "2026-12-02T10:15:00Z"
}
```

**List filters:** `page`, `page_size` (max 100), `status` (`active` or `expired`), `is_active`, `tag`, `created_after`, `created_before`, `ordering` (`created_at` or `click_count`, prefix `-` for descending).

`click_count` and analytics update a moment after each redirect, once the worker has stored the click.

**`/health`** answers `{"status": "ok", "checks": {"database": "ok", "redis": "ok"}}`: `200` when everything is up, `200` with `"degraded"` when only Redis is down (redirects still work), and `503` when the database is down.

### Moderation (Admin tier)

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/moderation/urls/?owner=&domain=&is_active=` | All users' URLs, e.g. every link to a reported domain |
| `PATCH` | `/api/v1/moderation/urls/{code}/` | Switch a URL off or on (`{"is_active": false}`); nothing else is writable |
| `GET` | `/api/v1/moderation/users/?tier=` | List users |
| `PATCH` | `/api/v1/moderation/users/{id}/` | Move a user between Free and Premium (`{"tier": "premium"}`) |

Admins can't create or change Admin accounts (that's done in the Django admin by a superuser). Every moderation action is written to the security log.

A link switched off by a moderator stays off: its owner can't reactivate it (`403`), only a moderator can (`disabled_by_moderator` shows why it's off).

### Tiers

| | Free | Premium | Admin |
|---|---|---|---|
| Active URLs | 10 | Unlimited | Unlimited |
| Custom aliases | No | Yes | Yes |
| Analytics | No | Yes | Yes |
| Moderation | No | No | Yes |

### Rate limits

| Who / what | Limit | Counted per |
|---|---|---|
| Anonymous API requests | 60 per minute | IP |
| Logged-in API requests | 120 per minute | User |
| Redirect | 300 per minute | IP |
| Login | 5 failed per minute, and 10 failed per hour per username | IP / username |
| Refresh and logout | 30 per minute | User (from the token) |
| Register | 10 per hour | IP |
| Password change | 5 per hour | User |

Over a limit: `429` with a `Retry-After` header. Limits are stored in Redis, so they're shared by every worker process. Successful logins and token refreshes aren't counted per IP, so many people behind one network can all log in and stay logged in.

### Errors

Every error has the same shape:

```json
{"status_code": 400, "message": "Validation failed.", "errors": {"original_url": ["Enter a valid URL."]}}
```

| Status | When |
|---|---|
| `400` | Invalid input (URL, password, alias, query parameter) |
| `401` | Missing, invalid, expired, or revoked token; wrong login |
| `403` | Your tier doesn't allow it (Free limit, custom alias, analytics, moderation), or a moderator disabled the link |
| `404` | Unknown code, or another user's URL |
| `429` | Rate limit exceeded |
| `503` | A required service (Redis) is unavailable, no unique short code could be generated, or the server is already hashing a password (login, sign-up); safe to retry |

## Monitoring

The app exposes Prometheus metrics at `/metrics`, protected by a bearer token. To see them:

1. Generate a token and put it in `.env` as `METRICS_TOKEN`, and add `web` to `ALLOWED_HOSTS` (Prometheus calls the app as `http://web:8000`):

   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

2. Start everything with the monitoring profile, then open Prometheus at `http://localhost:9090` (**Status → Targets** should show `url-shortener` as **UP**):

   ```bash
   docker compose --profile monitoring up -d
   ```

| Metric | Labels | What it shows |
|---|---|---|
| `http_requests_total` | `method`, `view`, `status` | Traffic and errors per endpoint |
| `http_request_duration_seconds` | `method`, `view` | Latency (histogram) |
| `redirect_cache_lookups_total` | `result`: `hit`, `miss`, `error` | Whether the Redis cache is working |
| `click_recordings_total` | `mode`: `queued`, `direct` | How often clicks bypass the queue (Redis trouble) |
| `security_events_total` | `event` | Failed logins, rate limiting, invalid tokens, moderation |

Useful queries (Graph tab):

```promql
# Cache hit ratio over the last 5 minutes
sum(rate(redirect_cache_lookups_total{result="hit"}[5m])) / sum(rate(redirect_cache_lookups_total[5m]))

# 95th percentile redirect latency, in seconds
histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{view="redirect"}[5m])))

# Server errors per second
sum(rate(http_requests_total{status=~"5.."}[5m]))

# Security events by type
sum by (event) (rate(security_events_total[5m]))
```

To read the raw metrics directly: `curl -H "Authorization: Bearer <token>" http://localhost:8000/metrics`.

## Quality

- **Tests:** 185, run in CI on PostgreSQL 16 and Redis 7, with **99% coverage including branches**. CI fails if coverage drops.
- **Production check:** CI runs `manage.py check --deploy` and fails on any security warning.
- **pre-commit:** Ruff (lint and format) and mypy (with Django and DRF stubs) before every commit.

## Roadmap

- [x] **Module 5:** Foundation, Docker, REST API, validation, Swagger
- [x] **Module 6:** Data model (users, clicks, tags), migrations, custom managers, query optimization
- [x] **Module 7:** JWT auth, ownership and tiers, Premium analytics, rate limiting, URL sanitizing
- [x] **Module 8:** Redis caching, Celery write-behind clicks, Celery Beat cleanup, click geolocation (GeoLite2), JSON logging, Prometheus metrics, `/health`, production security settings, Admin moderation
- [ ] **Module 9:** URL preview microservice, resilience patterns, CORS

## Attribution

This product includes GeoLite Data created by MaxMind, available from [https://www.maxmind.com](https://www.maxmind.com).
