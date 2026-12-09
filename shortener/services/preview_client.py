"""Client for the URL Preview Service (preview_service/), used by the worker.

The service's answer is sorted into what the caller should do next: save it,
give up (the answer won't change), or try again later. The service's data is
checked like any other input: it's another program, and it parses pages that
anyone on the internet wrote.
"""

from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from django.conf import settings

MAX_TITLE = 255
MAX_FAVICON = 2048
MAX_DESCRIPTION = 500


class PreviewError(Exception):
    def __init__(self, message, reason=""):
        super().__init__(message)
        self.reason = reason


class PreviewRejected(PreviewError):
    """Permanent: the URL is blocked (SSRF rules) or the site answered 4xx."""


class PreviewUnavailable(PreviewError):
    """Temporary: the service, or the site behind it, is down or too slow."""


class PreviewMisconfigured(PreviewError):
    """Our setup is wrong (token mismatch, wrong URL): needs a person, not a retry."""


@dataclass(frozen=True)
class Preview:
    title: str
    description: str
    favicon: str


# One pooled client per process. trust_env=False: no proxy from the environment.
CLIENT = httpx.Client(trust_env=False)

# What each answer from the service means for us. 422 = the service's
# "don't retry" (blocked URL, site 4xx); 502/504 = the site was down or slow.
RETRYABLE_STATUSES = {429, 502, 503, 504}
PERMANENT_STATUSES = {400, 422}


def fetch_preview(url: str, client: httpx.Client | None = None) -> Preview:
    client = client or CLIENT
    try:
        response = client.post(
            f"{settings.PREVIEW_SERVICE_URL.rstrip('/')}/api/v1/preview/",
            json={"url": url},
            headers={"Authorization": f"Bearer {settings.PREVIEW_SERVICE_TOKEN}"},
            timeout=httpx.Timeout(
                settings.PREVIEW_READ_TIMEOUT, connect=settings.PREVIEW_CONNECT_TIMEOUT
            ),
        )
    except httpx.TransportError as exc:  # includes every timeout
        raise PreviewUnavailable("The preview service couldn't be reached.") from exc

    status = response.status_code
    if status == 200:
        return _preview_from(_json(response))
    errors = _json(response).get("errors")
    reason = str(errors.get("reason", "")) if isinstance(errors, dict) else ""
    if status in PERMANENT_STATUSES:
        raise PreviewRejected(f"The preview service refused the URL ({status}).", reason)
    if status in RETRYABLE_STATUSES:
        raise PreviewUnavailable(f"The preview service answered {status}.", reason)
    # 401 (token mismatch), 404/405 (wrong address) and anything unexpected.
    raise PreviewMisconfigured(f"Unexpected answer from the preview service: {status}.", reason)


def _json(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _preview_from(data: dict) -> Preview:
    favicon = str(data.get("favicon") or "")
    if urlsplit(favicon).scheme not in ("http", "https") or len(favicon) > MAX_FAVICON:
        favicon = ""
    return Preview(
        title=_text(data.get("title"), MAX_TITLE),
        description=_text(data.get("description"), MAX_DESCRIPTION),
        favicon=favicon,
    )
