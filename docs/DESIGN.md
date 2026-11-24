# Design Notes

The reasoning behind the URL shortener: request flows, architecture decisions, data model, access rules, security, and known limitations. For setup and the API, see the [README](../README.md).

## Request Flows

### Authentication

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

### Redirect

The redirect is a plain Django view (it returns a redirect, not JSON), so DRF's authentication and permissions never apply and it stays public. It accepts a short code or a custom alias, only follows URLs that are enabled and not expired, and records each click in one transaction.

```mermaid
sequenceDiagram
    participant B as Browser
    participant V as redirect_view
    participant DB as PostgreSQL

    B->>V: GET /my-link/
    V->>DB: active_urls().by_code('my-link') (short code or alias, one row)
    alt unknown, inactive, or expired
        V-->>B: 404 Not Found
    else active
        V->>DB: transaction: UPDATE click_count = click_count + 1, INSERT Click
        V-->>B: 302 Found (Location: original URL)
    end
```

## Architecture Decisions

### Data layer

- **`is_premium` is derived from `tier`.** Storing both as separate columns could let them disagree (a Free user with `is_premium=True`). `tier` is the single source of truth and `is_premium` is a property computed from it. The Admin tier counts as Premium.
- **`click_count` is a deliberate cache.** The `Click` table is the source of truth; `click_count` duplicates its count so URLs can be sorted by popularity without counting rows. It is updated in one place only, atomically, together with the `Click` insert. Analytics count `Click` rows, not the cache.
- **Repository layer as named QuerySet methods.** Query logic lives in custom QuerySets exposed through managers, not in views or services:
  - `ShortURLQuerySet`: `for_owner()`, `active_urls()`, `expired_urls()`, `popular_urls()`, `with_relations()`, `matching_code()`, `by_code()`
  - `ClickQuerySet`: `since()`, `totals()`, `daily_counts()`, `by_country()`

  Services call these by name (what they want), and the QuerySet knows how. They stay QuerySets rather than being wrapped in separate repository classes, because DRF's filtering, ordering, and pagination need a QuerySet to chain onto. They chain anywhere: `ShortURL.objects.for_owner(user).active_urls()`, `url.clicks.since(start).by_country()`.
- **Updates save only the changed columns** (`save(update_fields=...)`). A full `save()` writes every column, including a `click_count` read before a concurrent click, which would lose that click (a lost update).
- **Migrations run at container start, not at build time.** The database doesn't exist during `docker build`, and an image must not be tied to one database. The entrypoint stops on a failed migration (`set -e`) instead of serving a mismatched schema.

### API

- **Ownership enforced in one place.** The ViewSet's `get_queryset()` starts from `for_owner(request.user)`, which protects list, retrieve, update, and delete at once. Another user's short code returns `404`, not `403`, so the API doesn't reveal that the link exists.
- **Short code is the permanent identity, the alias a nickname.** Every URL gets a generated short code, even with a custom alias. The alias can be changed or removed without breaking the code. Redirect, URL API, and analytics all accept either one.
- **Lookups always resolve to one URL.** Codes and aliases share one namespace, checked before insert. If a race ever let a short code and an alias collide, `by_code()` returns the short code's URL instead of failing with `MultipleObjectsReturned`. A database-level guarantee would need a separate table for all paths; the race needs a generated 7-character code to equal an alias created at the same instant (about 1 in 3.5 trillion per pair).
- **DELETE removes, PATCH deactivates.** The brief allows either; both are offered. `PATCH {"is_active": false}` is the reversible option: the link stops redirecting, its click history is kept, and it no longer counts toward the Free limit. `DELETE` is for when the owner wants it gone: the URL and its clicks are removed (`on_delete=CASCADE`). Click rows hold IP addresses, which are personal data, so a real delete honours a request to erase them, and it frees the alias for reuse. A soft delete would need every query to filter out deleted rows, plus a rule for whether deleted aliases stay reserved.
- **Pagination chosen per data shape.** A user's URL list is small, so it uses page numbers with a capped page size.
- **Deterministic ordering.** Every ordering gets `-id` appended as a tie-breaker, so pages never repeat or skip rows when sorted by a non-unique field such as `click_count`.
- **Standardized errors.** Every API error uses the same shape: `{"status_code", "message", "errors"}`.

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

### Field decisions

| Field | Definition | Why |
|---|---|---|
| `User.email` | `EmailField(unique=True)` | Redeclared to make it required and unique; `AbstractUser` defines it as optional |
| `User.is_premium` | Property, not a column | Derived from `tier` to avoid two sources of truth |
| `ShortURL.short_code` | `unique=True` | The unique constraint creates an index automatically, so a separate `db_index` would be redundant |
| `ShortURL.custom_alias` | `null=True, blank=True, unique=True` | Empty aliases are stored as `NULL`, because Postgres treats NULLs as distinct; empty strings would collide on the unique constraint |
| `ShortURL.owner` | `ForeignKey(..., on_delete=CASCADE, related_name="urls")` | Every URL belongs to a user; deleting a user deletes their URLs; `user.urls` gives the reverse access |
| `ShortURL.expires_at` | `null=True` | `NULL` naturally means "never expires," with no magic far-future date |
| `ShortURL.created_at` | `auto_now_add=True, db_index=True` | Default sort key for lists, so it is indexed |
| `ShortURL.click_count` | No index | It changes on every click; an index would slow the hottest write and rule out Postgres's cheaper HOT updates. List queries are already narrowed by the `owner_id` index |
| `Click.url` | `ForeignKey(..., on_delete=CASCADE, related_name="clicks")` | Clicks are meaningless without their URL; `url.clicks` gives the reverse access |
| `Click.ip_address` | `GenericIPAddressField(null=True)` | Stored as Postgres `inet`; an empty or invalid IP is stored as `NULL` |

## Tiers and Permissions

| Feature | Free | Premium (and Admin tier) |
|---|---|---|
| Active URLs | Max 10 | Unlimited |
| Custom aliases | Not allowed (`403`) | Allowed |
| Analytics endpoint | Not allowed (`403`) | Full access |
| Edit or delete other users' URLs | Never | Never |

- **"Active" means enabled and not expired**, the same definition as `active_urls()`. The Free limit is checked whenever a URL becomes active: on create, on re-enabling a paused URL, and on extending an expired URL's `expires_at`. Creating a URL with `"is_active": false` doesn't use a slot.
- **The limit holds under parallel requests.** Two requests at 9 active URLs could both count 9 and both insert (write skew). The service locks the user's row with `select_for_update()` before counting, so the second request waits for the first to commit, then counts 10.
- **Ownership is enforced twice:** the owner-scoped queryset (non-owners get `404`), and the `IsOwnerOrReadOnly` permission as a second safety net if a queryset is ever widened.
- **`IsPremium` is checked before the URL is looked up**, so a Free user gets `403` without learning whether a short code exists.
- **Downgrades:** a user who loses Premium keeps their existing aliases working; only setting a new alias requires Premium.
- **Sign-up is always Free.** `tier` is read-only in the registration serializer, and upgrades happen in the admin.
- **The tier is never put in the token.** The user is loaded from the database on each request, so an upgrade or downgrade applies immediately.

### Custom aliases

Premium users can set `custom_alias` on create or update: 3 to 30 letters, digits, hyphens, or underscores. Aliases and generated codes share one namespace (both live at `/<code>/`):

- An alias can't equal any existing alias or short code.
- Generated codes skip existing aliases.
- If two requests claim the same alias at the same instant, the database's unique constraint catches the second, and it gets `400` instead of a retry. A new code fixes a code collision; nothing fixes a taken alias.
- Reserved words (`admin`, `api`, `static`, `health`, `docs`, in any case) are rejected, because those paths are matched before the redirect.

## Analytics

`GET /api/v1/analytics/{code}/?days=7`, for Premium owners:

```json
{
  "short_code": "aZ3kP9q",
  "days": 7,
  "total_clicks": 42,
  "clicks_in_period": 9,
  "daily": [
    {"date": "2026-11-18", "clicks": 0},
    {"date": "2026-11-19", "clicks": 3},
    {"date": "2026-11-20", "clicks": 0},
    {"date": "2026-11-21", "clicks": 1},
    {"date": "2026-11-22", "clicks": 0},
    {"date": "2026-11-23", "clicks": 2},
    {"date": "2026-11-24", "clicks": 3}
  ],
  "by_country": [{"country": "Unknown", "clicks": 9}]
}
```

- **`days`** is 1 to 365, default 30. The window is whole calendar days ending today, starting at local midnight, so the oldest bar isn't a partial day.
- **Days without clicks appear with `0`**, so the series can be charted directly.
- **`total_clicks`** is all-time; `clicks_in_period` and `by_country` cover the window.
- **Three queries, however many clicks:** totals (conditional aggregation), the daily series (grouped in SQL with `TruncDate`), and the country breakdown.
- **Country is `"Unknown"`** until IP geolocation is added. That's planned for Module 8's background click task, so the redirect never waits on a lookup.

## Rate Limits

| Endpoint | Limit | Counted per |
|---|---|---|
| `POST /auth/login/` | 5 failed attempts per minute | Client IP |
| `POST /auth/login/` | 10 failed attempts per hour | Username (from any IP) |
| `POST /auth/register/` | 10 attempts per hour | Client IP |
| `POST /auth/password/change/` | 5 attempts per hour | User |

Exceeding a limit returns `429 Too Many Requests` with a `Retry-After` header.

- **Login limits count failed attempts only.** Guessing a password is a series of failures, while people who type their password correctly aren't attacking anything. DRF's throttles normally record every request they allow; here the throttles only check, and `LoginView` records an attempt after a rejected password. So many users behind one IP (a campus, an office) can all log in.
- **The per-IP limit** slows down guessing from one machine. **The per-username limit** stops guessing spread across many IPs; the username is lowercased, so changing the case doesn't buy extra attempts.
- **The client IP is the connecting address.** `X-Forwarded-For` is ignored unless `NUM_PROXIES` is set, because clients can write any value into that header and would otherwise get a fresh limit with every request. Click tracking reads the IP with the same rules (`config/client_ip.py` reuses DRF's logic), so the two can never disagree.
- **The register limit** stops scripts from multiplying the Free quota by creating many accounts.
- **The password-change limit** stops someone holding a stolen access token from guessing the current password.

## Security Decisions

- **JWT is listed before session authentication**, so unauthenticated requests get `401` with `WWW-Authenticate: Bearer`. DRF takes that header from the first authentication class; session authentication has none, which would turn the response into a `403`. Session authentication stays for the admin and is CSRF-protected.
- **Basic authentication was removed.** It sent the password with every request, and Django re-ran the deliberately slow PBKDF2 hash on each one. A JWT is checked with a fast signature verification.
- **Short access tokens, fixed refresh tokens, no rotation.** Access tokens can't be revoked without server-side state, so they live 5 minutes. Refresh tokens are **not** rotated on use: SimpleJWT gives each rotated token a fresh expiry and has no reuse detection, so a thief who refreshes first could keep a stolen session alive indefinitely. A fixed refresh token dies after 1 day at the latest.
- **Logout** blacklists the refresh token. The access token expires on its own within 5 minutes.
- **Password change signs the user out everywhere.** It requires the current password, so a stolen access token alone can't lock the owner out. All the user's refresh tokens are blacklisted in the same transaction as the change, and existing access tokens stop working because each carries a hash of the password it was issued under (`CHECK_REVOKE_TOKEN`).
- **Registration** runs Django's password validators (minimum length, common passwords, all-numeric, similarity to the username and email), and rejects an email or username already in use, ignoring case, so `Alice` and `alice` can't both exist.
- **URL inputs are sanitized.**
  - Only `http` and `https`.
  - No control characters.
  - No embedded credentials: `https://paypal.com@evil.example` really points to `evil.example`, a common phishing trick.
  - No links back to this service: any host in `ALLOWED_HOSTS` (including subdomain patterns), or a loopback address such as `127.0.0.1` or `[::1]`.
- **Passwords** are stored with Django's PBKDF2 hashing.

### Known limitations

- **Credential stuffing:** one attempt per account across many accounts and IPs isn't stopped by rate limits. It would need breached-password checks or MFA.
- **Shared IPs and failed attempts:** users behind one IP share the failed-attempt count, so several mistyped passwords in the same minute can briefly block that IP.
- **Temporary lockout:** an attacker can use up a victim's per-username attempts, blocking that account for up to an hour.
- **Per-process counts:** throttle counts live in Django's default in-memory cache, which each Gunicorn worker process keeps separately. With `WEB_CONCURRENCY=4`, an attacker whose requests are spread across the workers gets up to 4 times each limit (20 failed logins per minute per IP instead of 5). Module 8 moves the cache to Redis, which all workers share.
- **Token table growth:** every login adds a row to `OutstandingToken`. SimpleJWT's `flushexpiredtokens` command removes expired ones; Module 8 schedules it with Celery Beat.

## Development Notes

### Creating migrations after model changes

In development the project folder is mounted into the container, so migration files created there appear directly in your repository:

```bash
docker compose exec web python manage.py makemigrations
docker compose exec web python manage.py migrate
```

The explicit `migrate` is needed because Gunicorn's `--reload` restarts the app on code changes but not the container, so the startup migration doesn't run again (`docker compose restart web` also works). If `makemigrations` hits a permission error writing through the bind mount, run it as root: `docker compose exec -u root web python manage.py makemigrations`.

To check that models and migration files agree (useful before committing):

```bash
docker compose exec web python manage.py makemigrations --check --dry-run
```

### Development vs production

| | Development | Production |
|---|---|---|
| Command | `docker compose up -d` | `docker compose -f docker-compose.yml up -d` |
| Code changes | Picked up automatically (bind mount + Gunicorn `--reload`) | Require an image rebuild |
| Gunicorn workers | 1 (with 4 threads) | Set with `WEB_CONCURRENCY` |
| `DEBUG` | `True` | `False` |

`docker compose up` automatically merges `docker-compose.override.yml`, which holds the development-only settings. Passing `-f docker-compose.yml` uses only the base file.

The `Dockerfile` is multi-stage: the first stage installs dependencies, and the final image copies only the installed packages and the code. The application runs as a non-root user (`appuser`).

On every start, `docker-entrypoint.sh` applies pending migrations, then starts Gunicorn with `exec`, so Gunicorn receives `docker stop`'s shutdown signal directly. With several web replicas in production, migrations would instead run once, as a separate one-off job before deploying, so replicas don't race to migrate the same database.

### Tooling and CI

Code quality checks run before every commit with [pre-commit](https://pre-commit.com/):

| Hook | Checks |
|---|---|
| pre-commit-hooks | Trailing whitespace, final newlines, YAML/TOML syntax, merge conflict markers, private keys, files over 500 KB |
| Ruff | Linting and formatting |
| mypy + django-stubs + djangorestframework-stubs | Static type checking with Django and DRF awareness |

```bash
pip install -r requirements-dev.txt
pre-commit install            # run the hooks on every commit
pre-commit run --all-files    # run them on the whole project
```

The mypy hook loads Django's settings, so its `additional_dependencies` must include every package Django imports at startup: each app in `INSTALLED_APPS`, everything `settings.py` imports, and the PostgreSQL driver (`psycopg` and `psycopg-binary`).

GitHub Actions runs the same hooks, Django's system checks, a migrations check, the test suite on PostgreSQL 16, and a Docker build on every push and pull request.
