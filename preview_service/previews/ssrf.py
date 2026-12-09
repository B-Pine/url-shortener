"""SSRF protection: decide whether a URL may be fetched, and pin its address.

SSRF (server-side request forgery): users choose the URL, but *this server*
fetches it, from inside our network. Without checks, a "URL to preview" like
http://redis:6379/ or http://169.254.169.254/ (the cloud metadata service,
which hands out credentials) makes us attack our own infrastructure.

The rule is checked on the resolved IP address, never on the hostname text:
names can point anywhere ("redis", "localtest.me" -> 127.0.0.1), and an IP can
be written many ways (2130706433, 0x7f.1, ::ffff:127.0.0.1).
"""

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

from .errors import BlockedURL, TargetUnavailable, UnknownHost

ALLOWED_SCHEMES = {"http", "https"}
# Only the standard web ports: stops probing internal services (6379, 5432...).
# Trade-off: the rare site on another port gets no preview.
ALLOWED_PORTS = {80, 443}
DEFAULT_PORTS = {"http": 80, "https": 443}

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
# DNS answers that are final: the name doesn't exist, or has no address.
# Anything else (EAI_AGAIN "temporary failure", EAI_FAIL...) may work later.
PERMANENT_DNS_ERRORS = {socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)}


@dataclass(frozen=True)
class Target:
    url: str
    scheme: str
    hostname: str
    port: int
    ip: IPAddress


def is_public_address(ip: IPAddress) -> bool:
    """True only for addresses on the public internet.

    is_global is False for loopback, private ranges (10/8, 172.16/12 including
    Docker's networks, 192.168/16), link-local 169.254/16 (cloud metadata),
    carrier-grade NAT 100.64/10, "this host" 0.0.0.0, reserved ranges and the
    IPv6 equivalents. IPv4 hidden inside IPv6 (::ffff:127.0.0.1) is unwrapped
    first, and multicast is refused separately.
    """
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def resolve_target(url: str) -> Target:
    """Check the URL and return the one public IP address to connect to.

    Every address the name resolves to must be public: a name listing one
    public and one private address could otherwise be connected to the
    private one. The caller connects to the returned IP itself (never
    resolving the name again), so DNS can't answer "public" for this check
    and "127.0.0.1" a moment later for the real connection (DNS rebinding).

    Limitation: the system resolver has no timeout we can set; a very slow DNS
    answer is cut off by Gunicorn's worker timeout.
    """
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise BlockedURL("Only http and https URLs can be previewed.")
    if parts.username is not None or parts.password is not None:
        raise BlockedURL("URLs with credentials can't be previewed.")
    hostname = parts.hostname
    if not hostname:
        raise BlockedURL("The URL has no host.")
    try:
        port = parts.port or DEFAULT_PORTS[scheme]
    except ValueError as exc:
        raise BlockedURL("The URL has an invalid port.") from exc
    if port not in ALLOWED_PORTS:
        raise BlockedURL("Only ports 80 and 443 can be previewed.")

    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except UnicodeError as exc:  # not a valid host name at all (e.g. a label over 63 chars)
        raise UnknownHost("The site's name isn't a valid host name.") from exc
    except socket.gaierror as exc:
        if exc.errno in PERMANENT_DNS_ERRORS:
            raise UnknownHost("The site's name doesn't exist.") from exc
        raise TargetUnavailable("The site's name couldn't be resolved right now.") from exc

    addresses = []
    for info in infos:
        address = ipaddress.ip_address(str(info[4][0]).split("%")[0])  # drop IPv6 zone id
        if not is_public_address(address):
            raise BlockedURL("The URL points to a private or reserved address.")
        addresses.append(address)
    if not addresses:  # pragma: no cover  (getaddrinfo raises instead of returning nothing)
        raise TargetUnavailable("The site's name couldn't be resolved.")

    return Target(url=url, scheme=scheme, hostname=hostname, port=port, ip=addresses[0])
