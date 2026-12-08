# Design Notes

The reasoning behind the URL shortener: request flows, architecture decisions, data model, access rules, performance, reliability, security, and known limitations. For setup and the API, see the [README](../README.md).

## Request Flows

### Authentication

```mermaid
sequenceDiagram
    participant Cl as Client
    participant API as API
    participant DB as PostgreSQL

    Cl->>API: POST /auth/register/ {username, email, password}
    API->>DB: validate password, store Argon2 hash (tier = free)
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

**How the token's signature is formed.** A JWT is `header.payload.signature`. The header and payload are JSON, base64url-encoded. The signature is `HMAC-SHA256(SIGNING_KEY, header + "." + payload)`, also base64url-encoded. Verifying means recomputing it with the same key and comparing in constant time; changing any character of the payload changes the signature. The token is **signed, not encrypted**: anyone can read the payload, so it holds only `user_id`, `exp`, `iat`, `jti`, and a hash of the password hash (for revocation), never the tier. HS256 uses one shared secret to sign and verify; RS256 would sign with a private key and let other services verify with the public key, which becomes relevant with separate services in Module 9.

### Redirect

The redirect is a plain Django view (it returns a redirect, not JSON), so DRF's authentication and permissions never apply and it stays public.

```mermaid
sequenceDiagram
    participant B as Browser
    participant V as redirect_view
    participant R as Redis
    participant DB as PostgreSQL
    participant W as Celery worker

    B->>V: GET /my-link/
    V->>R: rate limit for this IP
    alt over 300 per minute
        V-->>B: 429 Too Many Requests (no click recorded)
    end
    V->>R: GET redirect:my-link
    alt cache miss
        V->>DB: active_urls().by_code('my-link')
        alt unknown, inactive, or expired
            V-->>B: 404 Not Found
        end
        V->>R: SET redirect:my-link (TTL ≤ 5 min, never past expiry)
    end
    V->>R: queue track_click_task(url_id, ip, user agent, referrer)
    V-->>B: 302 Found (Location: original URL)
    R->>W: task
    W->>DB: INSERT Click, then UPDATE click_count
```

## Architecture Decisions

### Data layer

- **`is_premium` is derived from `tier`.** Storing both could let them disagree. `tier` is the single source of truth; the Admin tier counts as Premium.
- **`click_count` is a deliberate cache.** The `Click` table is the source of truth; `click_count` lets URLs be sorted by popularity without counting rows. One writer (`record_click`), in the same transaction as the `Click` insert. Analytics count `Click` rows, not the cache.
- **Repository layer as named QuerySet methods.** Query logic lives in custom QuerySets exposed through managers, not in views or services:
  - `ShortURLQuerySet`: `for_owner()`, `active_urls()`, `expired_urls()`, `popular_urls()`, `with_relations()`, `matching_code()`, `by_code()`, `archivable()`
  - `ClickQuerySet`: `since()`, `totals()`, `daily_counts()`, `by_country()`

  They stay QuerySets rather than being wrapped in repository classes, because DRF's filtering, ordering, and pagination need a QuerySet to chain onto. Reads live there; writes stay in services, where they belong to a transaction and a business rule. A separate repository class would earn its place when one lookup spans several stores; the Redis cache is kept out of the QuerySet for that reason, in `services/redirect_cache.py`.
- **Updates save only the changed columns** (`save(update_fields=...)`), so a concurrent click is never overwritten by a stale `click_count` (lost update).
- **Migrations run at container start, not at build time.** The database doesn't exist during `docker build`. Only `web` migrates: the worker and Beat skip the entrypoint, so two containers never race to migrate.

### API

- **Ownership enforced in one place.** `get_queryset()` starts from `for_owner(request.user)`, protecting list, retrieve, update, and delete at once. Another user's code returns `404`, not `403`, so existence isn't revealed.
- **Short code is the permanent identity, the alias a nickname.** Every URL gets a generated code, even with an alias; the alias can change without breaking the code. Redirect, URL API, and analytics accept either.
- **Lookups always resolve to one URL.** Codes and aliases share one namespace, checked before insert. If a race ever let them collide, `by_code()` returns the short code's URL rather than failing with `MultipleObjectsReturned`.
- **DELETE removes, PATCH deactivates.** `PATCH {"is_active": false}` is reversible and keeps click history; `DELETE` removes the URL and its clicks (click rows hold IP addresses, which are personal data) and frees the alias.
- **Deterministic ordering and one error shape** (`{"status_code", "message", "errors"}`) across the API.

### Caching (cache-aside)

- **What is cached:** the lookup data, `{"url_id", "original_url"}`, under `redirect:<code>` (one entry per code or alias visited). Not the response: Django's `cache_page` would skip the view, and no click would be recorded.
- **Lifetime:** at most 5 minutes, and never past the URL's `expires_at`, so an expired URL can never be served from the cache. An already-expired URL isn't cached at all.
- **Invalidation:** Django `post_save` / `post_delete` signals delete the entries for the short code, the current alias, and the alias the URL was loaded with (`ShortURL.from_db` remembers it), so renaming an alias clears the old one. Signals cover the API, moderation, and the Django admin. Deletion waits for the transaction to commit (`on_commit`): a rolled-back change leaves a still-correct entry.
- **Not cached:** "not found". Scanners try a different code each time, so it wouldn't help, and it would delay newly created links.
- **Known race:** a request that missed the cache can write the old value just after an update cleared it. The 5-minute lifetime bounds how long that stale entry can live.

### Write-behind click tracking

- **The redirect never writes the click.** It queues `track_click_task(url_id, ip_address, user_agent, referrer)` in Redis (database 1) and answers. A Celery worker stores the `Click` and increments `click_count`. Only plain values go into the task; a model object can't be serialised to the queue and would be stale by then.
- **Eventual consistency:** `click_count` and analytics update a moment after the redirect, not during it.
- **Retries:** database errors (`OperationalError`) are retried with exponential backoff and jitter, up to 5 times. A click for a URL deleted before the worker ran fails its foreign key and is dropped with a log line.
- **At most once:** a task is acknowledged when the worker receives it (Celery's default). A worker crash mid-task loses that click, but a click is never counted twice; for analytics, rare loss is better than inflated numbers.
- **Row lock kept short:** the worker inserts the click first and updates the counter last, because the update locks the URL's row until commit.
- **Queue survives restarts:** Redis runs with an append-only file on a volume, and the cache (database 0) is kept separate from the queue (database 1), so clearing the cache never deletes queued clicks.

### Scheduled jobs (Celery Beat)

| Job | When | What |
|---|---|---|
| `archive_expired_urls_task` | 02:30 daily | Sets `archived_at` and `is_active=False` on URLs expired **more than 5 days** ago |
| `flush_expired_tokens_task` | 03:00 daily | Runs SimpleJWT's `flushexpiredtokens` (every login adds a row to `OutstandingToken`) |

- **"Archive" means mark, not move or delete.** Expired URLs already stop redirecting and stop counting toward the Free limit. Marking keeps the click history (Premium analytics), is reversible, and tells "archived by the system" apart from "paused by the owner", which `is_active` alone can't. Moving rows to an archive table would orphan or move their clicks; deleting would lose data.
- **5-day grace period:** owners can still extend a link that expired by accident. Reactivating an archived URL clears `archived_at` (the Free limit still applies).
- **One bulk `UPDATE`,** safe to run repeatedly (idempotent). It sends no save signals, which is fine: cached redirects never outlive a URL's expiry.
- **Exactly one Beat process,** or every job runs twice. Its schedule state file is in `/tmp` because `/app` isn't writable by the container's user.

### Behaviour when Redis is down

Redis is an optimisation for the redirect and a requirement for the API's rate limits.

| Feature | Without Redis | Why |
|---|---|---|
| Redirect lookup | Reads Postgres (logged `WARNING`) | Fail open: the cache is only an optimisation |
| Click recording | Written directly in the request (logged `WARNING`) | No click is lost; the redirect is slower |
| Redirect rate limit | Visit allowed (logged `WARNING`) | The redirect must stay up |
| API rate limits | `503 Service Unavailable` (logged `ERROR`) | Fail closed: login must never run without its limits |
| `/health` | `200` `"degraded"` | Redirects still work; `503` would pull every container (they share one Redis) out of traffic |
| Metrics | Counted as `redirect_cache_lookups_total{result="error"}` and `click_recordings_total{mode="direct"}` | The outage shows up on a graph, not only in the logs |

Redis calls time out after 1 second, so an unresponsive Redis fails fast instead of hanging requests. A missing dependency (for example a module not installed) is not treated as an outage and still fails loudly.

### Logging and monitoring

- **JSON logs:** one JSON object per line (`time` in UTC, `level`, `logger`, `message`, plus fields), so log tools can filter on fields instead of searching text. `LOG_FORMAT=plain` gives readable development logs.
- **Every logger reaches the console,** including Django's own: its default handler prints only when `DEBUG=True`, which would have hidden 500 tracebacks in production. Celery uses the same configuration.
- **Request log:** method, path, status, `duration_ms`, client IP. Never the query string, headers, or body, which can carry tokens or passwords. `/health` and `/metrics` are not logged.
- **Security events** on the `security` logger (`WARNING`): `login_failed` (with a SHA-256 hash of the lowercased username, not the username), `invalid_token`, `permission_denied`, `rate_limited`, and the moderation audit events `url_moderated` and `user_tier_changed`. Each has the client IP, method, path, and user id.
- **Metrics (Prometheus):** `prometheus-client` directly, with five metrics chosen on purpose: `http_requests_total` and `http_request_duration_seconds` (by method, view name, status), `redirect_cache_lookups_total` (hit, miss, error), `click_recordings_total` (queued, direct), and `security_events_total` (by event). Recorded in the request middleware, the redirect cache, the click queue, and the security log.
- **Labels stay low-cardinality:** each distinct label value is a separate time series, so labels use the view's *name* (`redirect`, `shorturl-list`), never the path, short code, user, or IP. Unknown HTTP methods share the label `OTHER`, and unmatched paths share `unmatched`, because both are chosen by the client.
- **Multiprocess mode:** each Gunicorn worker is a separate process with its own counters. In `web`, `PROMETHEUS_MULTIPROC_DIR` makes every worker write its counts to files, and `/metrics` adds them up. The entrypoint empties the folder after `migrate`, before Gunicorn starts. No Gunicorn `child_exit` hook is needed: it only cleans up live gauges, and counters from replaced workers must keep counting.
- **`/metrics` is protected:** it answers only with `Authorization: Bearer <METRICS_TOKEN>` (compared in constant time) and returns `404` otherwise, or when no token is configured, so it can't be discovered. Metrics reveal traffic, errors, and the endpoints that exist.
- **Prometheus server** runs only with the `monitoring` Compose profile (`prom/prometheus` 3.5 LTS). It scrapes `web:8000` every 15 seconds; the token is written from `.env` to a file at start, so it lives in one place.
- **Health check:** `GET /health` runs `SELECT 1` and a Redis `PING`. It's a readiness-style check: Compose uses it to mark the container healthy or unhealthy (it doesn't restart it). On Kubernetes, liveness would need a separate check without dependencies, since restarting the app can't fix Postgres.

### Database connections

- **Connections are kept open between requests** (`CONN_MAX_AGE=60`, with `CONN_HEALTH_CHECKS` to replace dead ones). Opening a new connection cost about 50 ms per request.
- **Connection budget:** each Gunicorn thread and each Celery process holds one. Development: 1 worker × 4 threads + 2 Celery processes = 6. Production: `WEB_CONCURRENCY` × 4 + 2. All must stay under Postgres's server-wide `max_connections` (100 by default).
- **Postgres connect timeout** of 5 seconds, so `/health` answers `503` instead of hanging when the database host stops responding.

## Data Model

```mermaid
erDiagram
    USER ||--o{ SHORTURL : "owns (owner_id)"
    SHORTURL ||--o{ CLICK : "receives (url_id)"
    SHORTURL ||--o{ SHORTURL_TAGS : ""
    TAG ||--o{ SHORTURL_TAGS : ""

    USER {
        bigint id PK
        varchar username UK "unique ignoring case at sign-up"
        varchar email UK "required"
        varchar password "Argon2 hash"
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
        datetime archived_at "nullable, set by the nightly job"
        bool disabled_by_moderator "default false, only moderators change it"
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

`SHORTURL_TAGS` is the join table Django creates for the `ShortURL.tags` many-to-many field. SimpleJWT's blacklist app adds `OutstandingToken` and `BlacklistedToken` through its own migrations.

### Field decisions

| Field | Definition | Why |
|---|---|---|
| `User.email` | `EmailField(unique=True)` | Required and unique; `AbstractUser` defines it as optional |
| `User.is_premium` | Property, not a column | Derived from `tier` to avoid two sources of truth |
| `ShortURL.short_code` | `unique=True` | The unique constraint already creates an index |
| `ShortURL.custom_alias` | `null=True, blank=True, unique=True` | Empty aliases stored as `NULL`, because Postgres treats NULLs as distinct |
| `ShortURL.owner` | `ForeignKey(..., on_delete=CASCADE, related_name="urls")` | Every URL belongs to a user |
| `ShortURL.expires_at` | `null=True` | `NULL` means "never expires" |
| `ShortURL.archived_at` | `null=True`, no index | Only the nightly job filters on it |
| `ShortURL.disabled_by_moderator` | `BooleanField(default=False)` | Separate from `is_active`, so a moderator's block can't be undone by the owner |
| `ShortURL.created_at` | `auto_now_add=True, db_index=True` | Default sort key for lists |
| `ShortURL.click_count` | No index | Changes on every click; an index would slow the hottest write and rule out Postgres's cheaper HOT updates |
| `Click.url` | `ForeignKey(..., on_delete=CASCADE, related_name="clicks")` | Clicks are meaningless without their URL |
| `Click.ip_address` | `GenericIPAddressField(null=True)` | Postgres `inet`; an empty or invalid IP is stored as `NULL` |

## Tiers and Permissions

| Feature | Free | Premium | Admin |
|---|---|---|---|
| Active URLs | Max 10 | Unlimited | Unlimited |
| Custom aliases | `403` | Allowed | Allowed |
| Analytics | `403` | Allowed | Allowed |
| Moderation endpoints | `403` | `403` | Allowed |
| Edit or delete other users' URLs through the owner API | Never | Never | Never |

- **"Active" means enabled and not expired.** The Free limit is checked whenever a URL becomes active: on create, on re-enabling, and on extending an expired URL.
- **The limit holds under parallel requests.** The service locks the user's row (`select_for_update()`) before counting, so two requests at 9 can't both insert (write skew).
- **Ownership is enforced twice:** the owner-scoped queryset, and `IsOwnerOrReadOnly` as a second safety net.
- **`IsPremium` and `IsAdminTier` are checked before any lookup,** so a `403` never reveals whether a code exists.
- **Sign-up is always Free** (`tier` is read-only), and the tier is never in the token, so changes apply on the next request.
- **Downgrades keep existing URLs and aliases;** the Free limit applies when a URL next becomes active.

### Admin tier: moderation

The Admin tier is the API's moderation role. It's separate from Django's `is_staff` (admin site access) and `is_superuser` (all permissions): least privilege.

- **URLs:** see every user's URLs, filter by owner or domain (`?domain=evil.example`), and switch a URL off or on. Only `is_active` is writable, so a moderator can't change where a link points. There's no delete: deactivating is reversible.
- **Users:** list users and move them between Free and Premium.
- **No privilege escalation:** the Admin tier can't be assigned through the API, and Admin accounts (including the moderator's own) can't be changed there. Admins are created in the Django admin by a superuser, so one stolen admin token can't create more admins.
- **Blocks stick:** switching a link off sets `disabled_by_moderator`. The owner's API refuses to reactivate it (`403`, code `disabled_by_moderator`); only a moderator can lift it. Owners can still edit or delete the link. Without this, an abusive owner could simply switch the link back on.
- **Audit trail:** every moderation action is logged as a security event with who, the target, and the before and after values.
- Moderation reuses the owner's update service, so the Free limit and cache invalidation apply to it too.

### Custom aliases

Premium users can set `custom_alias`: 3 to 30 letters, digits, hyphens, or underscores. Aliases and generated codes share `/<code>/`, so an alias can't equal an existing alias or short code, and generated codes skip existing aliases. A race on the same alias is caught by the database's unique constraint and answered with `400`. Reserved words (`admin`, `api`, `static`, `health`, `docs`, `metrics`, in any case) are rejected because those paths are matched before the redirect.

## Analytics

`GET /api/v1/analytics/{code}/?days=7`, for Premium owners, returns `total_clicks` (all-time), `clicks_in_period`, a `daily` series with every day present (`0` for days without clicks), and `by_country`.

- **Whole calendar days** ending today, starting at local midnight, so the oldest bar isn't a partial day.
- **Three queries** however many clicks: totals (conditional aggregation), the daily series (`TruncDate`, grouped in SQL), and the country breakdown.
- **Eventually consistent** with the redirect: a click appears once the worker has stored it.
- **Location comes from MaxMind GeoLite2,** looked up by the worker when it stores the click (the file is memory-mapped, so a lookup takes microseconds). Private and unknown addresses, and every click when no database is configured, show as `"Unknown"`.

## Rate Limits

| Who / what | Limit | Counted per | Throttle |
|---|---|---|---|
| Anonymous API requests | 60 per minute | Client IP | DRF `AnonRateThrottle` (global) |
| Logged-in API requests | 120 per minute | User id | DRF `UserRateThrottle` (global) |
| Redirect | 300 per minute | Client IP | `RedirectRateThrottle` |
| Login | 5 **failed** attempts per minute | Client IP | `LoginIPThrottle` |
| Login | 10 **failed** attempts per hour | Username, from any IP | `LoginUsernameThrottle` |
| Refresh and logout | 30 per minute | User id from the verified token (client IP for invalid tokens) | `RefreshThrottle` |
| Register | 10 attempts per hour | Client IP | scoped |
| Password change | 5 attempts per hour | User id | scoped |

- **How anonymous users are limited:** they have no user id, so the key is the **client IP**. With `NUM_PROXIES=0` it's the connecting address and `X-Forwarded-For` is ignored (clients can forge it); behind N proxies you control, it's the address your proxy recorded. Logged-in users are counted by user id, so changing network doesn't reset their limit and users behind one NAT don't share it.
- **Every endpoint has a limit,** not only `POST`s. Login, refresh, and logout don't use the general anonymous limit: everyone behind one campus IP refreshes every few minutes (5-minute access tokens), so a per-IP count of successful requests would lock them all out. Login counts failed attempts only (spamming successful logins requires a valid password); refresh and logout are counted per user, read from the verified token's signature and expiry (no database query), and invalid tokens per IP.
- **A view's own `throttle_classes` replaces the global list.** That's why each of these views sets its list explicitly: removing the line would silently fall back to the global per-IP limit.
- **Login counts failed attempts only,** so many people behind one IP can log in correctly; the per-username limit stops guessing spread across many IPs.
- **The redirect limit is the highest** (a link shared across a campus means many genuine clicks from one IP); throttled visits record no click, so it also stops click inflation.
- **Register** stops scripts from multiplying the Free quota with throwaway accounts. **Password change** stops a stolen access token from being used to guess the current password.
- **Counts live in Redis,** shared by every process and container.
- **Algorithm:** the login limits use **atomic fixed-window counters** (see [Login under load](#login-under-load)). The other limits use DRF's sliding window log (a list of timestamps per key): exact, with no burst at window boundaries, but not atomic (see Known limitations).

### Login under load

The reviewer's load test found two problems with login. Both are fixed on the same principle: decide with cheap checks first, and only then run the expensive hash.

| Finding | What the test showed | Cause |
|---|---|---|
| 1. The failed-login limit leaked under concurrency | 200 wrong passwords at once from one IP: 20 passwords checked instead of 5, and only 16 of 20 failures recorded | **Check-then-act:** the throttle read the count, Argon2 ran, then the failure was written (`get`, change in Python, `set`), so simultaneous requests all saw the old count and overwrote each other's writes (**lost updates**) |
| 3. A login flood starved redirects | ~23 logins/s, each from a new IP with a new username (so neither per-person limit applied): redirects fell from 368/s to 11/s, p95 latency rose from 64 ms to 2,300 ms, memory reached 1.68 GB | Every login runs Argon2 (Django hashes even for unknown usernames, to prevent user enumeration), at about 100 MiB each with Django's defaults; logins and redirects share the same 4 Gunicorn threads |

**Order of checks on `POST /api/v1/auth/login/`:**

```mermaid
flowchart LR
    A[Request] --> B{Per-IP ticket<br/>INCR}
    B -- over 5/min --> X1[429]
    B --> C{Per-username ticket<br/>INCR}
    C -- over 10/hour --> X2[429, IP ticket returned]
    C --> D{Hash slot free<br/>in this process?}
    D -- no --> X3[503 + Retry-After, tickets returned]
    D --> E[Argon2]
    E -- wrong password --> F[401, tickets kept]
    E -- right password --> G[200 + tokens, tickets returned]
```

1. **Atomic reservations (Finding 1).** Each limit reserves a slot with Redis `INCR` before the password is checked. `INCR` is a single atomic command, so simultaneous requests get different numbers and only the first five go on to Argon2. A wrong password keeps its slot; a right password, invalid input, or a busy `503` gives it back (`DECR`), so only failures count. `LoginView.check_throttles` stops at the first refusal and returns the slots already taken: DRF's default asks every throttle, so a request refused per IP would still have used up the victim's per-username attempts. *Trade-off:* a fixed window (the key holds `time // duration`) allows up to twice the limit across a window boundary (5 at 10:00:59, 5 more at 10:01:00). An atomic sliding window would need a Redis sorted set and a Lua script; a bounded worst case of 10 is a large improvement on "as many as there are threads".
2. **One hash at a time per worker process (Finding 3).** A `threading.BoundedSemaphore` (`accounts/services/hashing.py`, `PASSWORD_HASH_SLOTS`, default 1) wraps the hash in login and sign-up. It's taken **without waiting**: a request that finds it busy gets `503` with `Retry-After: 1` at once, because a thread waiting for the slot would still be unavailable to redirects. So at most one thread per process hashes, the other three keep serving redirects, and Argon2 memory is bounded at `workers × slots × memory per hash`. It's per process rather than in Redis because it limits concurrency, which a process can count for itself: it scales with `WEB_CONCURRENCY` automatically, can't get stuck after a crash, and needs no Redis-down policy. Password change isn't wrapped: it needs a logged-in account and is limited to 5 per hour per user. *Trade-off:* during a flood, real users may be asked to retry login or sign-up; redirects, the API for logged-in users, and token refresh (no hashing) are unaffected.
3. **OWASP Argon2 parameters.** `accounts.hashers.OWASPArgon2PasswordHasher` uses OWASP's baseline for Argon2id (19 MiB, 2 iterations, parallelism 1) instead of Django's defaults (100 MiB, 2 iterations, parallelism 8). It keeps the algorithm name `argon2`, so existing hashes still verify and are re-hashed with the new parameters at the user's next login. Measured on a 2-CPU Linux machine:

   | Parameters | Time per hash | Peak memory (process) |
   |---|---|---|
   | Django default: m=100 MiB, t=2, p=8 | 148 ms | 115 MB |
   | OWASP: m=19 MiB, t=2, p=1 (used) | 23 ms | 33 MB |
   | OWASP alternative: m=46 MiB, t=1, p=1 | 31 ms | 60 MB |

   A cheaper hash also means one slot gets through about six times more logins per second before anyone sees a `503`. *Trade-off:* less memory per guess makes offline cracking of a stolen database cheaper; OWASP's baseline is judged sufficient, and the 15-character minimum password length matters more.

**Evidence.** `accounts/tests/test_login_concurrency.py` reproduces both findings with threads and production rates (the relaxed test rates hide these bugs): 20 simultaneous wrong passwords from one IP now check exactly 5, and a flood from different IPs never runs more than one hash at a time. Before the fix, the first test failed with 20 checks instead of 5.

**Before/after under the reviewer's load test** (the reviewer is asked to re-run it; the "after" column is filled in from that run):

| | Before | After |
|---|---|---|
| Passwords checked, 200 simultaneous wrong attempts from one IP | 20 | *to be measured* (expected 5 or fewer) |
| Redirects/s during the login flood | 11 (368 without the flood) | *to be measured* |
| Redirect p95 during the flood | 2,300 ms | *to be measured* |
| Memory during the flood | 1.68 GB | *to be measured* |

**Production path.** These are defences inside the application. In production, two more layers would sit in front:

- **A rate limit at the reverse proxy** on `/api/v1/auth/` per IP (for example nginx `limit_req`, or a Traefik RateLimit middleware if a gateway is added in Module 9), so a flood is turned away before it reaches Gunicorn at all.
- **Separate login workers:** a second web service from the same image, with the proxy routing `/api/v1/auth/` to it. A login flood can then use up only that service's threads and memory, never the redirect workers'.

## Security Decisions

- **JWT before session authentication,** so unauthenticated requests get `401` with `WWW-Authenticate: Bearer`. Session authentication stays for the Django admin and is CSRF-protected. Basic authentication was removed (password on every request, slow hash every time).
- **Short access tokens, fixed refresh tokens, no rotation.** Access tokens can't be revoked statelessly, so they live 5 minutes. Refresh tokens aren't rotated: SimpleJWT gives a rotated token a fresh expiry and has no reuse detection, so a thief who refreshes first could keep a session alive indefinitely. A fixed refresh token dies after 1 day at the latest.
- **Logout** blacklists the refresh token. **Password change** requires the current password, blacklists all the user's refresh tokens in the same transaction, and invalidates access tokens through the password-hash claim (`CHECK_REVOKE_TOKEN`).
- **Passwords:** Argon2id with OWASP's baseline parameters (19 MiB, 2 iterations, parallelism 1; see [Login under load](#login-under-load)); memory-hard, far more costly to crack on GPUs than PBKDF2. Existing PBKDF2 hashes, and Argon2 hashes with Django's default parameters, upgrade automatically at the next login.
- **Production settings (`USE_TLS=True`):** HTTPS redirect (`/health` exempt for the container probe), HSTS for one year, secure session and CSRF cookies. The proxy's `X-Forwarded-Proto` is trusted only when `NUM_PROXIES` is set, the same rule as client IPs. HSTS preload is a deliberate per-domain decision, so its check is silenced with that reason. CI runs `manage.py check --deploy` and fails on any warning.
- **Email:** printed to the console in development; SMTP from environment variables in production (Django 6.1 refuses development backends in its deploy check).
- **URL inputs are sanitised:** only `http`/`https`; no control characters; no embedded credentials (`https://paypal.com@evil.example` really points to `evil.example`); no links back to this service (any `ALLOWED_HOSTS` pattern or a loopback address).
- **No secrets in logs** (see Logging), and **every Redis failure in the API** becomes a clean `503` rather than a `500` with internal details.

### Common vulnerabilities and where they're handled

| Vulnerability (OWASP) | Handled by |
|---|---|
| Broken access control: IDOR (reading others' objects) | Owner-scoped querysets (`404`) + `IsOwnerOrReadOnly` |
| Broken access control: privilege escalation | `tier` read-only at sign-up; moderation can't assign or change Admin |
| Broken access control: mass assignment | Explicit serializer fields; read-only `tier`, `owner`, moderation fields |
| Authentication failures: brute force, credential stuffing | Failed-login limits per IP and per username; long passwords; Argon2 |
| Authentication failures: weak passwords | Django validators, 15-character minimum |
| JWT pitfalls (`alg: none`, weak key, no expiry) | SimpleJWT verifies the algorithm; separate optional signing key; 5-minute access tokens |
| CSRF | Bearer tokens aren't sent automatically by browsers; session (admin) requests are CSRF-protected |
| Sensitive data exposure | HTTPS settings; no tokens, passwords, or query strings in logs |

### Known limitations

- **Credential stuffing** (one attempt per account across many accounts and IPs) isn't stopped by rate limits; it would need breached-password checks or MFA.
- **Shared IPs** share the anonymous and failed-login limits, and an attacker can use up a victim's per-username attempts for up to an hour (temporary, never permanent).
- **Most rate limits aren't atomic.** DRF's sliding window log reads, modifies, and writes the cache, so simultaneous requests can overshoot a limit slightly. Login uses atomic counters because each overshoot there buys a password guess and an Argon2 hash; elsewhere the overshoot is harmless.
- **The login limits use fixed windows,** so up to twice the limit is possible across a window boundary.
- **During a login or sign-up flood, real users may get `503` and have to retry** (the price of keeping redirects fast). Without a proxy-level limit, the flood still reaches Django.
- **Refresh tokens are stored in full** in `OutstandingToken`; someone with database read access could use them until they expire (1 day).

## Dependency Notes

- **psycopg 3 instead of the brief's `psycopg2-binary`:** psycopg 3 is the maintained successor, and Django supports it directly. `psycopg2` is in maintenance mode.
- **Django 6.1 with SimpleJWT 5.5.1:** SimpleJWT's release notes list support up to Django 5.2. The full test suite passes on 6.1; check for a newer SimpleJWT release before production.
- **`django-redis`** (as the brief asks) rather than Django's built-in Redis backend: it adds connection-pool and timeout options, and `ttl()`, which the tests use.

## Development Notes

### Creating migrations after model changes

In development the project folder is mounted into the container, so migration files created there appear in your repository:

```bash
docker compose exec -u root web python manage.py makemigrations
docker compose exec web python manage.py migrate
```

The explicit `migrate` is needed because Gunicorn's `--reload` restarts the app but not the container, so the startup migration doesn't run again. To check that models and migration files agree: `makemigrations --check --dry-run`.

### Development vs production

| | Development | Production |
|---|---|---|
| Command | `docker compose up -d` | `docker compose -f docker-compose.yml up -d` |
| Code changes | Picked up automatically by `web` (bind mount + `--reload`); `docker compose restart worker beat` for task code | Require an image rebuild |
| Gunicorn workers | 1 (with 4 threads) | `WEB_CONCURRENCY` |
| `DEBUG` / `USE_TLS` | `True` / `False` | `False` / `True` |

The `Dockerfile` is multi-stage and runs as a non-root user. `docker-entrypoint.sh` applies migrations, then starts Gunicorn with `exec`, so it receives `docker stop`'s shutdown signal directly. The worker and Beat use the same image without the entrypoint. With several web replicas, migrations would run as a separate one-off job before deploying.

### Measuring performance

The request log's `duration_ms` field is the server-side time. For the numbers in the README: 60 redirects with `curl`, then the median of their log lines, skipping the first requests on each thread (they open their database and Redis connections). Query counts come from `CaptureQueriesContext` in `manage.py shell`. The test client can't measure connection behaviour, because it keeps the database connection open across requests.

### Tooling and CI

- **pre-commit:** file checks, Ruff (lint and format), mypy with Django and DRF stubs. The mypy hook loads Django's settings, so every package Django imports at startup must be in its `additional_dependencies`.
- **Tests:** Django's test runner on PostgreSQL 16 and Redis 7. Celery tasks run inline in tests (eager mode), which is why one test imports Celery's Redis transport directly: eager mode never touches the broker. Cache keys get a `test` prefix, general rate limits are relaxed (the whole suite runs from one IP), and passwords use a fast hasher; the tests of each limit set their own rate, and the shared-network test patches in the production rates (relaxed rates once hid a lockout). Tests that depend on `NUM_PROXIES` pin it, so a developer's `.env` can't change their result. The suite empties Redis database 0, so running it also clears the development cache.
- **Coverage:** branch coverage, 99%. CI fails below the minimum 96%, which only ever goes up. Settings are excluded (their environment branches can't all run in one process) and verified by the deploy check instead.
- **CI** (GitHub Actions): pre-commit, `check`, `check --deploy --fail-level WARNING`, migrations check, tests with coverage (table in the run summary), and a Docker build.
- **Before every push:** `git diff --name-only` (nothing unstaged that belongs to the change) and `git status --short` (nothing important untracked). Pre-commit and CI only see what's committed.
