# URL Shortener Microservice

A URL shortener (like Bitly or TinyURL) built with Django and Django REST Framework, running in Docker with PostgreSQL. Built over five modules; this is **Module 7**: JWT authentication, Free and Premium tiers, Premium analytics, and rate limiting.

Design decisions, the data model, security notes, and known limitations are in **[docs/DESIGN.md](docs/DESIGN.md)**.

## Tech Stack

Python 3.12 · Django + Django REST Framework · PostgreSQL 16 · SimpleJWT · django-filter · drf-spectacular (Swagger) · Gunicorn · WhiteNoise · Docker Compose · pre-commit with Ruff and mypy

## Architecture

```mermaid
flowchart LR
    C[Client / Browser] --> G[Gunicorn]
    G --> R["redirect_view<br/>(public, plain Django)"]
    G --> P

    subgraph P [DRF pipeline: /api/v1/]
        direction LR
        AU["Authentication<br/>JWT, Session"] --> PE["Permissions<br/>IsAuthenticated, IsOwnerOrReadOnly, IsPremium"]
        PE --> TH["Throttles<br/>login, register, password change"]
        TH --> V[Views]
    end

    V --> S[Serializers<br/>validation]
    S --> SV[Services<br/>tier rules, transactions]
    SV --> Q[QuerySet methods<br/>repository layer]
    R --> Q
    Q --> DB[(PostgreSQL)]
    TH -.counts.-> CA[(Django cache)]
```

Every API request passes through authentication, permissions, and throttles before the view. Views stay thin: serializers validate, services hold business rules and transactions, and named QuerySet methods hold the queries. The redirect is a plain Django view, so it stays public.

## Setup

**Prerequisites:** Docker Desktop and Git.

```bash
git clone https://github.com/B-Pine/url-shortener.git
cd url-shortener
cp .env.example .env
```

Generate a secret key and paste it as `SECRET_KEY` in `.env` (wrap it in single quotes if it contains `$`):

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Build and start. Migrations, including the seeded default tags, run automatically when the container starts:

```bash
docker compose up --build -d
```

The API is at `http://localhost:8000/api/v1/` and the interactive docs at `http://localhost:8000/api/v1/docs/`. Create an account through the API (below), or a superuser for the admin at `/admin/`:

```bash
docker compose exec web python manage.py createsuperuser
```

New accounts are Free. To make one Premium, change its **Tier** in the admin.

### Docker commands

```bash
docker compose ps                                   # running services
docker compose logs -f web                          # application logs
docker compose exec web python manage.py test       # run the tests
docker compose down                                 # stop (data is kept)
docker compose down -v                              # stop and delete the database
docker compose -f docker-compose.yml up -d          # production-like (no dev override)
```

### Configuration

Settings are read from `.env` (see `.env.example`). Changes need `docker compose down` and `up -d`.

| Variable | Required | Description |
|---|---|---|
| `SECRET_KEY` | Yes | Django secret key |
| `DATABASE_URL` | Yes | e.g. `postgres://user:pass@db:5432/name` |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Yes | Used by the `db` container |
| `DEBUG` | No (`False`) | `True` for development only |
| `ALLOWED_HOSTS` | No (`localhost,127.0.0.1`) | Comma-separated host names |
| `JWT_SIGNING_KEY` | No (`SECRET_KEY`) | Separate key for signing JWTs |
| `NUM_PROXIES` | No (`0`) | Trusted reverse proxies in front of the app; keep `0` unless a proxy you control sets `X-Forwarded-For` |
| `WEB_CONCURRENCY` | No | Gunicorn workers in production |
| `DB_LOG_LEVEL` | No (`INFO`) | `DEBUG` logs every SQL query |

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
  -d '{"username": "ana", "email": "ana@example.com", "password": "S3cure-pass-123"}'

curl -X POST http://localhost:8000/api/v1/auth/login/ -H "Content-Type: application/json" \
  -d '{"username": "ana", "password": "S3cure-pass-123"}'
# -> {"refresh": "...", "access": "..."}
```

In Swagger: log in, click **Authorize**, and paste the `access` token.

### URLs, analytics, and redirect

| Method | Endpoint | Auth | Description | Success |
|---|---|---|---|---|
| `GET` | `/api/v1/urls/` | Required | List your URLs (paginated, filterable, sortable) | `200` |
| `POST` | `/api/v1/urls/` | Required | Create a short URL | `201` |
| `GET` | `/api/v1/urls/{code}/` | Required | Retrieve one of your URLs | `200` |
| `PUT` / `PATCH` | `/api/v1/urls/{code}/` | Required | Update one of your URLs (`{"is_active": false}` deactivates) | `200` |
| `DELETE` | `/api/v1/urls/{code}/` | Required | Delete one of your URLs and its clicks | `204` |
| `GET` | `/api/v1/analytics/{code}/?days=30` | Premium | Daily clicks and clicks by country | `200` |
| `GET` | `/{code}/` | Public | Redirect to the original URL and record the click | `302` |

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
  "click_count": 0,
  "created_at": "2026-11-24T10:15:00Z"
}
```

**List filters:** `page`, `page_size` (max 100), `status` (`active` or `expired`), `is_active`, `tag`, `created_after`, `created_before`, `ordering` (`created_at` or `click_count`, prefix `-` for descending).

### Tiers

| | Free | Premium |
|---|---|---|
| Active URLs | 10 | Unlimited |
| Custom aliases | No | Yes |
| Analytics | No | Yes |

### Rate limits

Login: 5 failed attempts per minute per IP, and 10 failed attempts per hour per username. Register: 10 per hour per IP. Password change: 5 per hour per user. Over the limit: `429` with a `Retry-After` header.

### Errors

Every error has the same shape:

```json
{"status_code": 400, "message": "Validation failed.", "errors": {"original_url": ["Enter a valid URL."]}}
```

| Status | When |
|---|---|
| `400` | Invalid input (URL, password, alias, query parameter) |
| `401` | Missing, invalid, expired, or revoked token; wrong login |
| `403` | Your tier doesn't allow it (Free limit, custom alias, analytics) |
| `404` | Unknown code, or another user's URL |
| `429` | Rate limit exceeded |
| `503` | No unique short code could be generated (safe to retry) |

## Roadmap

- [x] **Module 5:** Foundation, Docker, REST API, validation, Swagger
- [x] **Module 6:** Data model (users, clicks, tags), migrations, custom managers, query optimization
- [x] **Module 7:** JWT auth, ownership and tiers, Premium analytics, rate limiting, URL sanitizing
- [ ] **Module 8:** Redis caching, Celery tasks, structured logging, health checks
- [ ] **Module 9:** URL preview microservice, resilience patterns, CORS
