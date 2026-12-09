class FetchError(Exception):
    """Why a page couldn't be previewed. The view turns it into a JSON error.

    The status tells the caller (the main app's Celery task) whether trying
    again can help: 422 = no (the URL or the site's answer won't change),
    502/504 = maybe (the site was down or slow).
    """

    status_code = 502
    reason = "target_unavailable"

    def __init__(self, message):
        super().__init__(message)
        self.message = message


class BlockedURL(FetchError):
    """The URL points somewhere this service must never fetch (SSRF)."""

    status_code = 422
    reason = "blocked_url"


class TargetRejected(FetchError):
    """The site answered, but with something retrying won't fix (4xx, redirect loop)."""

    status_code = 422
    reason = "target_rejected"


class UnknownHost(TargetRejected):
    """The site's name doesn't exist in DNS (NXDOMAIN): asking again won't help."""

    reason = "unknown_host"


class TargetUnavailable(FetchError):
    """Couldn't connect, DNS failed, TLS failed, or the site answered 5xx."""


class TargetTimeout(FetchError):
    """The site was too slow."""

    status_code = 504
    reason = "target_timeout"
