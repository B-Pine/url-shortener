# URL Shortener Microservice

A URL shortener (like Bitly or TinyURL) built with Django and Django REST Framework, running in Docker with PostgreSQL. The project is built progressively over five modules; this README reflects the current state: **Module 7**, which secures the platform with JWT authentication, ownership and tier-based access control (Free vs Premium), Premium analytics, and rate limiting.

## Tech Stack

| Technology | Role |
|---|---|
| Python 3.12 | Core language |
| Django + Django REST Framework | Web framework and REST API |
| PostgreSQL 16 | Database |
| djangorestframework-simplejwt | JWT authentication, with its token blacklist app for logout |
| django-filter | Declarative query-parameter filtering for list endpoints |
| Gunicorn | WSGI application server |
| WhiteNoise | Serves static files (admin styling) |
| drf-spectacular | OpenAPI 3 schema and Swagger UI |
| python-decouple, dj-database-url | Configuration from environment variables |
| Docker + Docker Compose | Containerization |
| pre-commit, Ruff, mypy (django-stubs) | Linting, formatting, and type checking (development only) |

## Architecture

### Overview

Every API request passes through DRF's pipeline in a fixed order: authentication (who are you), permissions (may you do this), throttles (how often), and only then the view. Views stay thin: serializers validate, services hold business rules and transactions, and named QuerySet methods hold the queries.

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

### Authentication flow

```mermaid
sequenceDiagram
    participant Cl as Client
    participant API as API
    participant DB as PostgreSQL

    Cl->>API: POST /auth/register/ {username, email, password}
    API->>DB: validate password, store PBKDF2 hash (tier = free)
    API-->>Cl: 201 Created

    Cl->>API: POST /auth/login/ {username, password}
    API->>DB: check password hash, record refresh token
    API-->>Cl: 200 {access (5 min), refresh (1 day)}

    Cl->>API: GET /api/v1/urls/ (Authorization: Bearer access)
    API->>API: verify signature and expiry
    API->>DB: load user, compare password-hash claim
    API-->>Cl: 200 OK

    Cl->>API: POST /auth/refresh/ {refresh}
    API->>DB: refresh token blacklisted?
    API-->>Cl: 200 {access}

    Cl->>API: POST /auth/logout/ {refresh}
    API->>DB: blacklist refresh token
    API-->>Cl: 200 OK
```

### Redirect flow

The redirect is a plain Django view (it returns a redirect, not JSON), so DRF's authentication and permissions never apply and it stays public. It accepts a short code or a custom alias, only follows URLs that are enabled and not expired, and records each click in one transaction.

```mermaid
sequenceDiagram
    participant B as Browser
    participant V as redirect_view
    participant DB as PostgreSQL

    B->>V: GET /my-link/
    V->>DB: active_urls().matching_code('my-link') (short code OR alias)
    alt unknown, inactive, or expired
        V-->>B: 404 Not Found
    else active
        V->>DB: transaction: UPDATE click_count = click_count + 1, INSERT Click
        V-->>B: 302 Found (Location: original URL)
    end
```

## Architecture Decisions

**Data layer**

- **`is_premium` is derived from `tier`.** Storing both as separate columns could let them disagree (a Free user with `is_premium=True`). `tier` is the single source of truth and `is_premium` is a property computed from it. Admin tier counts as Premium.
- **`click_count` is a deliberate cache.** The `Click` table is the source of truth; `click_count` duplicates its count so URLs can be sorted by popularity without counting rows. It is updated in one place only, atomically, together with the `Click` insert. Analytics count `Click` rows, not the cache.
- **Repository layer as named QuerySet methods.** Query logic lives in custom QuerySets exposed through managers, not in views or services:
  - `ShortURLQuerySet`: `for_owner()`, `active_urls()`, `expired_urls()`, `popular_urls()`, `with_relations()`, `matching_code()`
  - `ClickQuerySet`: `since()`, `totals()`, `daily_counts()`, `by_country()`
  - **DELETE removes, PATCH deactivates.** The brief allows either; both are offered. `PATCH {"is_active": false}` is the reversible option: the link stops redirecting, its click history is kept, and it no longer counts toward the Free limit. `DELETE` is for when the owner wants it gone: the URL and its clicks are removed (`on_delete=CASCADE`). Click rows hold IP addresses, which are personal data, so a real delete honours a request to erase them, and it frees the alias for reuse. A soft delete would need every query to filter out deleted rows, plus a rule for whether deleted aliases stay reserved.
- **Lookups always resolve to one URL.** Codes and aliases share one namespace, checked before insert. If a race ever let a short code and an alias collide, `by_code()` returns the short code's URL (the permanent identity) instead of failing.

  Services call these by name (what they want), and the QuerySet knows how. They stay QuerySets rather than being wrapped in separate repository classes, because DRF's filtering, ordering, and pagination need a QuerySet to chain onto. They chain anywhere: `ShortURL.objects.for_owner(user).active_urls()`, `url.clicks.since(start).by_country()`.

**API**

- **Ownership enforced in one place.** The ViewSet's `get_queryset()` starts from `for_owner(request.user)`, which protects list, retrieve, update, and delete at once. Another user's short code returns `404`, not `403`, so the API doesn't reveal that the link exists.
- **Short code is the permanent identity, the alias a nickname.** Every URL gets a generated short code, even with a custom alias. The alias can be changed or removed without breaking the code. Redirect, URL API, and analytics all accept either one.
- **Pagination chosen per data shape.** A user's URL list is small, so it uses page numbers with a capped page size.
- **Deterministic ordering.** Every ordering gets `-id` appended as a tie-breaker, so pages never repeat or skip rows when sorted by a non-unique field such as `click_count`.
- **Standardized errors.** Every API error uses the same JSON shape (see [Error Format](#error-format)).

## Data Model

```mermaid
erDiagram
    USER ||--o{ SHORTURL : "owns (owner_id)"
    SHORTURL ||--o{ CLICK : "receives (url_id)"
    SHORTURL ||--o{ SHORTURL_TAGS : ""
    TAG ||--o{ SHORTURL_TAGS : ""

    USER {
        bigint id PK
        varchar username UK
        varchar email UK "required"
        varchar password "hashed"
        varchar tier "free | premium | admin, default free"
        bool is_staff
        bool is_superuser
        datetime date_joined
    }
    SHORTURL {
        bigint id PK
        varchar original_url "max 2048"
        varchar short_code UK "max 10, indexed"
        varchar custom_alias UK "nullable, Premium only"
        bigint owner_id FK "required, on delete CASCADE"
        bool is_active "default true"
        datetime expires_at "nullable, null = never expires"
        varchar title "blank allowed"
        text description "blank allowed"
        varchar favicon "URL, blank allowed"
        int click_count "default 0"
        datetime created_at "indexed"
    }
    CLICK {
        bigint id PK
        bigint url_id FK "on delete CASCADE"
        datetime clicked_at "auto, set on insert"
        inet ip_address "nullable"
        varchar city "blank allowed"
        varchar country "blank allowed"
        text user_agent "blank allowed"
        varchar referrer "max 2048, blank allowed"
    }
    TAG {
        bigint id PK
        varchar name UK
    }
    SHORTURL_TAGS {
        bigint id PK
        bigint shorturl_id FK
        bigint tag_id FK
    }
```

`SHORTURL_TAGS` is the join table Django creates automatically for the `ShortURL.tags` many-to-many field; it has no model of its own. SimpleJWT's blacklist app adds two tables of its own (`OutstandingToken`, `BlacklistedToken`) through its own migrations.

### Field decisions worth noting

| Field | Definition | Why |
|---|---|---|
| `User.email` | `EmailField(unique=True)` | Redeclared to make it required and unique; `AbstractUser` defines it as optional |
| `User.is_premium` | Property, not a column | Derived from `tier` to avoid two sources of truth |
| `ShortURL.short_code` | `unique=True` | The unique constraint creates an index automatically, so a separate `db_index` would be redundant |
| `ShortURL.custom_alias` | `null=True, blank=True, unique=True` | Empty aliases are stored as `NULL`, because Postgres treats NULLs as distinct; empty strings would collide on the unique constraint |
| `ShortURL.owner` | `ForeignKey(..., on_delete=CASCADE, related_name="urls")` | Every URL belongs to a user; deleting a user deletes their URLs; `user.urls` gives the reverse access |
| `ShortURL.expires_at` | `null=True` | `NULL` naturally means "never expires," with no magic far-future date |
| `ShortURL.created_at` | `auto_now_add=True, db_index=True` | Default sort key for lists, so it is indexed |
| `Click.url` | `ForeignKey(..., on_delete=CASCADE, related_name="clicks")` | Clicks are meaningless without their URL; `url.clicks` gives the reverse access |
| `Click.ip_address` | `GenericIPAddressField(null=True)` | Stored as Postgres `inet`; an empty IP must be `NULL` |

## Setup

**Prerequisites:** Docker Desktop and Git.

1. Clone the repository:

   ```bash
   git clone https://github.com/B-Pine/url-shortener.git
   cd url-shortener
   ```

2. Create your environment file from the template:

   ```bash
   cp .env.example .env
   ```

   Generate a secret key and paste it as `SECRET_KEY` in `.env`:

   ```bash
   python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
   ```

   If the key contains a `$`, wrap it in single quotes (`SECRET_KEY='...'`), otherwise Docker Compose treats `$` as the start of a variable. The template's database values work as they are for local development.

3. Build and start the containers. Migrations, including the seeded default tags, are applied automatically on startup:

   ```bash
   docker compose up --build -d
   ```

4. Create an account through the API (see [Authentication](#authentication)), or create a superuser for the admin:

   ```bash
   docker compose exec web python manage.py createsuperuser
   ```

   New accounts are always Free. To make a user Premium, change their **Tier** in the admin (`/admin/`), or:

   ```bash
   docker compose exec -T web python manage.py shell <<'EOF'
   from accounts.models import User
   User.objects.filter(username="ana").update(tier=User.Tier.PREMIUM)
   EOF
   ```

The API is now available at `http://localhost:8000`, and the interactive docs at `http://localhost:8000/api/v1/docs/`.

### Useful commands

```bash
docker compose ps                # show running services
docker compose logs -f web       # follow application logs
docker compose down              # stop containers (data is kept)
docker compose down -v           # stop and delete the database volume
docker compose exec web python manage.py test   # run the test suite
```

### Creating migrations after model changes

In development the project folder is mounted into the container, so migration files created there appear directly in your repository:

```bash
docker compose exec web python manage.py makemigrations
docker compose exec web python manage.py migrate
```

The explicit `migrate` is needed here because Gunicorn's `--reload` restarts the app on code changes but not the container, so the startup migration doesn't run again (`docker compose restart web` also works).

The container runs as a non-root user. If `makemigrations` hits a permission error writing through the bind mount, run it as root: `docker compose exec -u root web python manage.py makemigrations`.

To check that models and migration files agree (useful before committing):

```bash
docker compose exec web python manage.py makemigrations --check --dry-run
```

## Configuration

All settings are read from `.env` (see `.env.example`).

| Variable | Required | Description |
|---|---|---|
| `SECRET_KEY` | Yes | Django secret key; wrap in single quotes if it contains `$` |
| `DEBUG` | No (default `False`) | `True` for development only |
| `ALLOWED_HOSTS` | No (default `localhost,127.0.0.1`) | Comma-separated host names |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Yes | Used by the `db` container to create the database |
| `DATABASE_URL` | Yes | Connection string used by Django, e.g. `postgres://user:pass@db:5432/name` |
| `JWT_SIGNING_KEY` | No (default: `SECRET_KEY`) | Separate key for signing JWTs. Rotating it signs out every JWT user without affecting sessions or password-reset links |
| `NUM_PROXIES` | No (default `0`) | Number of trusted reverse proxies in front of the app. Used by the rate limits and click tracking to find the client IP. `0` ignores `X-Forwarded-For` (clients can forge it); set it only when proxies you control set that header |
| `DB_LOG_LEVEL` | No (default `INFO`) | Set to `DEBUG` (with `DEBUG=True`) to log every SQL query, handy for spotting N+1 problems |
| `WEB_CONCURRENCY` | No | Number of Gunicorn workers in production |

Changes to `.env` require recreating the containers (`docker compose down` then `docker compose up -d`); a restart is not enough.

## Development vs Production

| | Development | Production |
|---|---|---|
| Command | `docker compose up -d` | `docker compose -f docker-compose.yml up -d` |
| Code changes | Picked up automatically (bind mount + Gunicorn `--reload`) | Require an image rebuild |
| Gunicorn workers | 1 (with 4 threads) | Set with `WEB_CONCURRENCY` in `.env` |
| `DEBUG` | `True` | `False` |

`docker compose up` automatically merges `docker-compose.override.yml`, which holds the development-only settings. Passing `-f docker-compose.yml` uses only the base file, giving a production-like setup.

The `Dockerfile` is multi-stage: the first stage installs dependencies, and the final image copies only the installed packages and the code, keeping it small. The application runs as a non-root user (`appuser`). Every request is logged to the console with its method, path, status code, and duration (`docker compose logs -f web`).

**Migrations run automatically.** On every start, the container runs `docker-entrypoint.sh`, which applies pending migrations and then starts Gunicorn (`exec`, so Gunicorn receives `docker stop`'s shutdown signal directly). They can't run during `docker build` because the database only exists at runtime. With several web replicas in production, you'd instead run migrations once, as a separate one-off job before deploying, so replicas don't race to migrate the same database.

## Authentication

The API uses **JWT** (JSON Web Tokens) via SimpleJWT. Every `/api/v1/` endpoint requires a valid access token, except registration, login, token refresh, and logout. The public redirect and the API docs stay open.

| Token | Lifetime | Used for |
|---|---|---|
| Access | 5 minutes | Sent as `Authorization: Bearer <access>` on every API request |
| Refresh | 1 day (fixed) | Exchanged for a new access token at `/auth/refresh/`; blacklisted on logout |

### Register, log in, call the API

```bash
# 1. Register (always creates a Free account)
curl -X POST http://localhost:8000/api/v1/auth/register/ \
  -H "Content-Type: application/json" \
  -d '{"username": "ana", "email": "ana@example.com", "password": "S3cure-pass-123"}'

# 2. Log in: returns {"refresh": "...", "access": "..."}
curl -X POST http://localhost:8000/api/v1/auth/login/ \
  -H "Content-Type: application/json" \
  -d '{"username": "ana", "password": "S3cure-pass-123"}'

# 3. Call the API with the access token
curl http://localhost:8000/api/v1/urls/ -H "Authorization: Bearer <access>"

# 4. When the access token expires, get a new one
curl -X POST http://localhost:8000/api/v1/auth/refresh/ \
  -H "Content-Type: application/json" -d '{"refresh": "<refresh>"}'

# 5. Log out (the refresh token can never be used again)
curl -X POST http://localhost:8000/api/v1/auth/logout/ \
  -H "Content-Type: application/json" -d '{"refresh": "<refresh>"}'
```

Registration runs Django's password validators (minimum length, common passwords, all-numeric, and similarity to the username and email) and rejects an email already in use, ignoring case. `tier` is read-only, so a sign-up can't make itself Premium.

**Change password:** `POST /api/v1/auth/password/change/` with `{"old_password": "...", "new_password": "..."}` returns `204` and **signs the user out everywhere**: all their refresh tokens are blacklisted, and existing access tokens stop working because each token carries a hash of the password it was issued under (`CHECK_REVOKE_TOKEN`).

**Swagger UI:** open `/api/v1/docs/`, call `POST /api/v1/auth/login/`, copy the `access` value, click **Authorize**, and paste it (without the word `Bearer`).

**Admin:** `/admin/` uses session login with a superuser account. Session authentication is also accepted by the API (with CSRF protection), so if you are logged into the admin in the same browser, Swagger's `POST`, `PUT`, `PATCH`, and `DELETE` may fail with a CSRF `403`. Log out of the admin or use a private window.

| Situation | Response |
|---|---|
| No or invalid token | `401 Unauthorized` with `WWW-Authenticate: Bearer` |
| Valid token, action not allowed by your tier | `403 Forbidden` |
| Another user's short code | `404 Not Found` (the link's existence is not revealed) |

JWT authentication is listed before session authentication so that unauthenticated requests get a proper `401` (DRF takes the `WWW-Authenticate` header from the first authentication class; session authentication has none, which would turn the response into a `403`).

## Tiers and Permissions

| Feature | Free | Premium (and Admin tier) |
|---|---|---|
| Active URLs | Max 10 | Unlimited |
| Custom aliases | Not allowed (`403`) | Allowed |
| Analytics endpoint | Not allowed (`403`) | Full access |
| Edit or delete other users' URLs | Never | Never |

- **"Active"** means enabled and not expired, the same definition as `active_urls()`. The Free limit is checked whenever a URL *becomes* active: on create, on re-enabling a paused URL, and on extending an expired URL's `expires_at`. Creating a URL with `"is_active": false` doesn't use a slot.
- **The limit can't be beaten by parallel requests.** Two requests at 9 active URLs could both count 9 and both insert. The service locks the user's row (`select_for_update()`) before counting, so the second request waits for the first to commit, then counts 10.
- **Ownership** is enforced twice: the owner-scoped queryset (non-owners get `404`) and the `IsOwnerOrReadOnly` permission as a second safety net if a queryset is ever widened.
- **`IsPremium` is checked before the URL is looked up**, so a Free user gets `403` without learning whether a short code exists.
- **Downgrades:** a user who loses Premium keeps their existing aliases working; only setting a new alias requires Premium.

### Custom aliases

Premium users can set `custom_alias` on create or update: 3 to 30 letters, digits, hyphens, or underscores. Aliases and generated codes share one namespace (both live at `/<code>/`), so an alias can't equal any existing alias or short code, and generated codes skip existing aliases. Reserved words (`admin`, `api`, `static`, `health`, `docs`, in any case) are rejected because those paths are matched before the redirect.

## Rate Limits

| Endpoint | Limit | Counted per |
|---|---|---|
| `POST /auth/login/` | 5 **failed** attempts per minute | Client IP |
| `POST /auth/login/` | 10 **failed** attempts per hour | Username (from any IP) |
| `POST /auth/register/` | 10 attempts per hour | Client IP |
| `POST /auth/password/change/` | 5 attempts per hour | User |

Exceeding a limit returns `429 Too Many Requests` with a `Retry-After` header.

- **Login limits count failed attempts only.** Guessing a password is a series of failures, while people who type their password correctly aren't attacking anything. Counting only failures means many users behind one IP (a campus, an office) can all log in.
- **The per-IP limit** slows down guessing from one machine. **The per-username limit** stops guessing spread across many IPs.
- **The client IP is the connecting address.** `X-Forwarded-For` is ignored unless `NUM_PROXIES` is set, because clients can write any value into that header and would otherwise get a fresh limit with every request. Click tracking reads the IP with the same rules.
- **The register limit** stops scripts from multiplying the Free quota by creating many accounts.

## Security Decisions

- **Basic authentication was removed.** It sent the password with every request, and Django re-ran the deliberately slow PBKDF2 hash on each one. A JWT is checked with a fast signature verification.
- **Short access tokens, fixed refresh tokens, no rotation.** Access tokens can't be revoked without server-side state, so they live 5 minutes. Refresh tokens are **not** rotated on use: SimpleJWT gives each rotated token a fresh expiry and has no reuse detection, so a thief who refreshes first could keep a stolen session alive indefinitely. A fixed refresh token dies after 1 day at the latest, and logout or a password change kills it immediately.
- **The tier is never put in the token.** The user is loaded from the database on each request, so an upgrade or downgrade applies immediately.
- **URL inputs are sanitized.** Only `http`/`https`; no control characters; no embedded credentials (`https://paypal.com@evil.example` really points to `evil.example`, a common phishing trick); and no links back to this service: any host in `ALLOWED_HOSTS` (including subdomain patterns) or a loopback address such as `127.0.0.1` or `[::1]`.
- **Passwords** are stored with Django's PBKDF2 hashing and checked against Django's validators on sign-up and password change.

**Known limitations**

- **Credential stuffing** (one attempt per account across many accounts and IPs) is not stopped by rate limits; it would need breached-password checks or MFA.
- **Temporary lockout:** an attacker can use up a victim's per-username attempts, blocking that account for up to an hour.
- - **Per-process counts:** throttle counts live in Django's default in-memory cache, which each Gunicorn worker process keeps separately. With `WEB_CONCURRENCY=4`, an ttacker whose requests are spread across the workers gets up to 4 times each limit (20 failed logins per minute per IP instead of 5). Module 8 moves the cache to Redis, which all workers share.
- **Shared IPs and failed attempts:** users behind one IP still share the failed-attempt count, so several mistyped passwords in the same minute can briefly block that IP.
- **Token table growth:** every login adds a row to `OutstandingToken`. SimpleJWT's `flushexpiredtokens` command removes expired ones; Module 8 schedules it with Celery Beat.

## API Endpoints

`{code}` accepts a short code or a custom alias.

| Method | Endpoint | Auth | Description | Success |
|---|---|---|---|---|
| `POST` | `/api/v1/auth/register/` | Public | Create a Free account | `201 Created` |
| `POST` | `/api/v1/auth/login/` | Public | Get an access and a refresh token | `200 OK` |
| `POST` | `/api/v1/auth/refresh/` | Public (refresh token) | Get a new access token | `200 OK` |
| `POST` | `/api/v1/auth/logout/` | Public (refresh token) | Blacklist the refresh token | `200 OK` |
| `POST` | `/api/v1/auth/password/change/` | Required | Change password and sign out everywhere | `204 No Content` |
| `GET` | `/api/v1/urls/` | Required | List your short URLs (paginated, filterable, sortable) | `200 OK` |
| `POST` | `/api/v1/urls/` | Required | Create a short URL | `201 Created` |
| `GET` | `/api/v1/urls/{code}/` | Required | Retrieve one of your URLs | `200 OK` |
| `PUT` | `/api/v1/urls/{code}/` | Required | Update one of your URLs | `200 OK` |
| `PATCH` | `/api/v1/urls/{code}/` | Required | Partially update one of your URLs | `200 OK` |
| `DELETE` | `/api/v1/urls/{code}/` | Required | Delete one of your URLs | `204 No Content` |
| `GET` | `/api/v1/analytics/{code}/` | Premium | Click analytics for one of your URLs | `200 OK` |
| `GET` | `/{code}/` | Public | Redirect to the original URL and record the click | `302 Found` |
| `GET` | `/api/v1/` | Required | API root listing the endpoints | `200 OK` |
| `GET` | `/api/v1/docs/` | Public | Interactive Swagger UI | `200 OK` |
| `GET` | `/api/v1/schema/` | Public | OpenAPI 3 schema | `200 OK` |
| `GET` | `/admin/` | Admin login | Django admin | `200 OK` |

### Create a short URL

```bash
curl -i -X POST http://localhost:8000/api/v1/urls/ \
  -H "Authorization: Bearer <access>" \
  -H "Content-Type: application/json" \
  -d '{"original_url": "https://www.bugingo-innocent.me/", "custom_alias": "my-site", "tags": ["Work"]}'
```

Response (`201 Created`, Premium user):

```json
{
  "original_url": "https://www.bugingo-innocent.me/",
  "short_code": "aZ3kP9q",
  "custom_alias": "my-site",
  "short_url": "http://localhost:8000/my-site/",
  "tags": ["Work"],
  "is_active": true,
  "expires_at": null,
  "click_count": 0,
  "created_at": "2026-11-23T10:15:00Z"
}
```

`short_url` shows the alias when there is one; the short code redirects too. The owner is always the authenticated user; it is never read from the request body. Tags must already exist. A Free user sending `custom_alias` gets `403`; a Free user at 10 active URLs gets `403` with a message explaining the limit.

### List your URLs

```bash
curl "http://localhost:8000/api/v1/urls/?page_size=2&ordering=-click_count" \
  -H "Authorization: Bearer <access>"
```

Response (`200 OK`):

```json
{
  "count": 12,
  "next": "http://localhost:8000/api/v1/urls/?ordering=-click_count&page=2&page_size=2",
  "previous": null,
  "results": [
    {
      "original_url": "https://www.bugingo-innocent.me/",
      "short_code": "aZ3kP9q",
      "custom_alias": "my-site",
      "short_url": "http://localhost:8000/my-site/",
      "tags": ["Work"],
      "is_active": true,
      "expires_at": null,
      "click_count": 42,
      "created_at": "2026-11-23T10:15:00Z"
    }
  ]
}
```

#### Query parameters

| Parameter | Example | Description |
|---|---|---|
| `page` | `?page=2` | Page number (20 results per page by default) |
| `page_size` | `?page_size=50` | Results per page, capped at 100 |
| `is_active` | `?is_active=false` | The raw on/off flag |
| `status` | `?status=active` | `active` (enabled and not expired) or `expired` |
| `tag` | `?tag=marketing` | Tag name, case-insensitive |
| `created_after` | `?created_after=2026-11-01T00:00:00Z` | Created on or after this ISO 8601 datetime |
| `created_before` | `?created_before=2026-11-30T23:59:59Z` | Created on or before this ISO 8601 datetime |
| `ordering` | `?ordering=-click_count` | `created_at` or `click_count`; prefix with `-` for descending. Default: `-created_at` |

Parameters combine, for example `?status=active&tag=social&ordering=-click_count`. Invalid values (such as a malformed date) return `400` in the standard error format, and a page past the end returns `404`.

### Update or deactivate a URL

```bash
curl -X PATCH http://localhost:8000/api/v1/urls/my-site/ \
  -H "Authorization: Bearer <access>" \
  -H "Content-Type: application/json" \
  -d '{"is_active": false}'
```

Writable fields: `original_url`, `is_active`, `expires_at`, `tags`, and `custom_alias` (Premium). A deactivated or expired URL stops redirecting immediately (`404`), because the redirect only follows `active_urls()`. Updates save only the changed columns, so a click recorded at the same moment isn't overwritten.

### Delete a URL

```bash
curl -i -X DELETE http://localhost:8000/api/v1/urls/my-site/ -H "Authorization: Bearer <access>"
```

Returns `204 No Content`. The URL's clicks are deleted with it (`on_delete=CASCADE`).

### Analytics (Premium)

```bash
curl "http://localhost:8000/api/v1/analytics/my-site/?days=7" -H "Authorization: Bearer <access>"
```

Response (`200 OK`):

```json
{
  "short_code": "aZ3kP9q",
  "days": 7,
  "total_clicks": 42,
  "clicks_in_period": 9,
  "daily": [
    {"date": "2026-11-17", "clicks": 0},
    {"date": "2026-11-18", "clicks": 3},
    {"date": "2026-11-19", "clicks": 0},
    {"date": "2026-11-20", "clicks": 1},
    {"date": "2026-11-21", "clicks": 0},
    {"date": "2026-11-22", "clicks": 2},
    {"date": "2026-11-23", "clicks": 3}
  ],
  "by_country": [
    {"country": "Unknown", "clicks": 9}
  ]
}
```

- **`days`** is 1 to 365, default 30. The window is whole calendar days ending today, and days without clicks appear with `0`, so the series can be charted directly.
- **`total_clicks`** is all-time; `clicks_in_period` and `by_country` cover the window.
- **The response comes from three queries**, however many clicks there are: the totals, the daily series grouped in SQL with `TruncDate`, and the country breakdown.
- **Country is `"Unknown"`** until IP geolocation is added. That's planned for Module 8's background click task, so the redirect never waits on a lookup.

Free users get `403`; another user's code gets `404`.

### Redirect

Opening `http://localhost:8000/my-site/` (or the short code) returns `302 Found` with a `Location` header pointing to the original URL, and records a `Click` (IP address, user agent, referrer) while incrementing `click_count`. Unknown, inactive, and expired codes return `404 Not Found`.

## Error Format

All API errors share one shape, so clients only handle a single structure:

```json
{
  "status_code": 400,
  "message": "Validation failed.",
  "errors": {
    "original_url": ["URLs with embedded credentials aren't allowed."]
  }
}
```

For errors that aren't tied to specific fields, `errors` is `null` and `message` describes the problem:

| Status | When |
|---|---|
| `400 Bad Request` | Invalid body or query parameter, weak password, taken alias |
| `401 Unauthorized` | Missing, invalid, expired, or revoked token; wrong login credentials |
| `403 Forbidden` | Tier doesn't allow the action (Free limit, custom alias, analytics) |
| `404 Not Found` | Unknown short code, another user's URL, or a page past the end |
| `405 Method Not Allowed` | Unsupported HTTP method |
| `429 Too Many Requests` | Rate limit exceeded; see the `Retry-After` header |
| `503 Service Unavailable` | A unique short code could not be generated after several attempts (retrying is safe) |

## Development Tooling

Code quality checks run automatically before every commit with [pre-commit](https://pre-commit.com/):

| Hook | Checks |
|---|---|
| pre-commit-hooks | Trailing whitespace, final newlines, YAML/TOML syntax, merge conflict markers, private keys, files over 500 KB |
| Ruff | Linting (pyflakes, pycodestyle, import order, bugbear, pyupgrade, Django rules) with auto-fix, and formatting |
| mypy + django-stubs + djangorestframework-stubs | Static type checking with Django and DRF awareness |

Setup (in a local virtual environment):

```bash
pip install -r requirements-dev.txt
pre-commit install            # run the hooks on every commit
pre-commit run --all-files    # run them on the whole project
```

Configuration lives in `pyproject.toml` (Ruff and mypy) and `.pre-commit-config.yaml`. Development tools are kept in `requirements-dev.txt`, separate from `requirements.txt`, so they never end up in the Docker image.

The mypy hook loads Django's settings to understand the models, so its `additional_dependencies` must include every package Django imports at startup: each app in `INSTALLED_APPS`, everything `settings.py` imports, and the PostgreSQL driver (`psycopg` and `psycopg-binary`). When a new app is added to `INSTALLED_APPS`, add it there too.

GitHub Actions runs the same hooks, Django's system checks, a migrations check, the test suite on PostgreSQL 16, and a Docker build on every push and pull request.

## Roadmap

- [x] **Module 5:** Project foundation, Docker, REST API, validation, Swagger docs
- [x] **Module 6:** Extended data model (users, clicks, tags), migrations with seeded data, custom managers, query optimization, owner-scoped CRUD
- [x] **Module 7:** JWT authentication (register, login, refresh, logout, password change), ownership and tier-based access (Free: 10 active URLs, no custom alias; Premium: unlimited, custom aliases, analytics), Premium analytics with daily time series, rate limiting, URL sanitizing
- [ ] **Module 8:** Redis caching, Celery tasks (async click tracking with IP geolocation, expired URL and token cleanup), structured logging, health checks
- [ ] **Module 9:** URL preview microservice, resilience patterns, CORS
