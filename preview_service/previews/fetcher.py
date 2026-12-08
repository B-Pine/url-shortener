"""Fetch the start of an HTML page safely.

Every hop (the first request and each redirect) goes through resolve_target(),
and the connection is made to the checked IP address, never to the name.
No retries here: the main app's Celery task is the one place that retries,
so attempts don't multiply across layers.
"""

import time
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx
from django.conf import settings

from .errors import TargetRejected, TargetTimeout, TargetUnavailable
from .ssrf import Target, resolve_target

HTML_TYPES = {"text/html", "application/xhtml+xml"}
USER_AGENT = "url-shortener-preview/1.0 (+link previews)"


@dataclass(frozen=True)
class Page:
    url: str  # after redirects
    html: str  # "" when the page isn't HTML


def make_client() -> httpx.Client:
    return httpx.Client(
        follow_redirects=False,  # followed by hand, so every hop is checked
        trust_env=False,  # ignore HTTP_PROXY etc. in the environment
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
    )


# One pooled client per process: reuses connections and TLS sessions.
CLIENT = make_client()


def fetch_page(url: str, client: httpx.Client | None = None) -> Page:
    client = client or CLIENT
    deadline = time.monotonic() + settings.PREVIEW_TOTAL_TIMEOUT
    for _ in range(settings.PREVIEW_MAX_REDIRECTS + 1):
        target = resolve_target(url)
        try:
            with client.stream(
                "GET",
                pinned_url(target),
                headers={"Host": host_header(target)},
                timeout=timeout_until(deadline),
                # TLS: send the real name (SNI) and check the certificate
                # against it, even though we connect to an IP address.
                extensions={"sni_hostname": target.hostname},
            ) as response:
                if response.is_redirect:
                    location = response.headers.get("Location")
                    if not location:
                        raise TargetRejected("The site sent a redirect without a location.")
                    url = urljoin(url, location)
                    continue
                if response.status_code >= 500:
                    raise TargetUnavailable(f"The site answered {response.status_code}.")
                if response.status_code >= 400:
                    raise TargetRejected(f"The site answered {response.status_code}.")
                content_type = response.headers.get("Content-Type", "")
                if content_type.split(";")[0].strip().lower() not in HTML_TYPES:
                    return Page(url=url, html="")
                body = read_limited(response, deadline)
                encoding = response.charset_encoding or "utf-8"
                try:
                    return Page(url=url, html=body.decode(encoding, errors="replace"))
                except LookupError:  # unknown charset name
                    return Page(url=url, html=body.decode("utf-8", errors="replace"))
        except httpx.TimeoutException as exc:
            raise TargetTimeout("The site was too slow.") from exc
        except httpx.TransportError as exc:
            raise TargetUnavailable("Couldn't connect to the site.") from exc
    raise TargetRejected("The site redirected too many times.")


def pinned_url(target: Target) -> httpx.URL:
    """The same URL, with the checked IP address in place of the name."""
    return httpx.URL(target.url).copy_with(host=str(target.ip), port=target.port)


def host_header(target: Target) -> str:
    default = {"http": 80, "https": 443}[target.scheme]
    return target.hostname if target.port == default else f"{target.hostname}:{target.port}"


def timeout_until(deadline: float) -> httpx.Timeout:
    """Per-step timeouts, never longer than what's left of the total budget.

    httpx's read timeout restarts with every chunk received, so a site that
    drips one byte a second would never trip it; the total deadline does.
    """
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TargetTimeout("The site was too slow.")
    return httpx.Timeout(
        connect=min(settings.PREVIEW_CONNECT_TIMEOUT, remaining),
        read=min(settings.PREVIEW_READ_TIMEOUT, remaining),
        write=min(settings.PREVIEW_CONNECT_TIMEOUT, remaining),
        pool=min(settings.PREVIEW_CONNECT_TIMEOUT, remaining),
    )


def read_limited(response: httpx.Response, deadline: float) -> bytes:
    """Read at most PREVIEW_MAX_BYTES (the <head> is at the start), within the deadline."""
    limit = settings.PREVIEW_MAX_BYTES
    chunks: list[bytes] = []
    size = 0
    for chunk in response.iter_bytes():
        if time.monotonic() > deadline:
            raise TargetTimeout("The site was too slow.")
        chunks.append(chunk)
        size += len(chunk)
        if size >= limit:
            break
    return b"".join(chunks)[:limit]
