"""SSRF guard for outbound integration URLs.

Every URL the backend connects to on a tenant's behalf — MCP servers,
OpenAPI spec/server URLs, OAuth-adjacent fetches — must pass
:func:`validate_external_url` first, and again immediately before each
connection (which is what protects against DNS rebinding: the addresses
validated here are the ones resolved at validation time, so callers
validate as late as possible).

Policy: only ``http``/``https``; the hostname must resolve, and *every*
resolved address must be a public address. Loopback, private (RFC 1918),
link-local (including the cloud metadata range 169.254.0.0/16),
multicast, reserved, and unspecified addresses are rejected unless the
operator explicitly sets ``ALLOW_PRIVATE_MCP_URLS=true`` for local
self-hosted development.
"""

import ipaddress
import logging
import socket
from urllib.parse import urlparse

import sentry_sdk

logger = logging.getLogger(__name__)


class SsrfBlockedError(ValueError):
    """Raised when a URL fails SSRF validation."""


def _allow_private() -> bool:
    try:
        from backend.config import get_config

        return bool(get_config().allow_private_mcp_urls)
    except Exception:
        import os

        return os.environ.get("ALLOW_PRIVATE_MCP_URLS", "false").lower() == "true"


def _resolve(hostname: str) -> list[str]:
    """Resolve a hostname to a list of IP strings (seam for tests)."""
    infos = socket.getaddrinfo(hostname, None)
    addresses: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr:
            addr = str(sockaddr[0])
            if addr not in addresses:
                addresses.append(addr)
    return addresses


_ALWAYS_BLOCKED_HOSTS = frozenset(
    {"metadata.google.internal", "metadata", "instance-data"}
)


_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_NAT64_NET = ipaddress.ip_network("64:ff9b::/96")


def _unwrap_ip(ip_text: str):
    ip = ipaddress.ip_address(ip_text)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_always_blocked_ip(ip_text: str) -> bool:
    try:
        ip = _unwrap_ip(ip_text)
    except ValueError:
        return True  # Unparseable resolver output: fail closed.
    if ip.is_loopback:
        return False
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip in _NAT64_NET:
        return True
    return bool(
        ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _is_blocked_ip(ip_text: str) -> bool:
    try:
        ip = _unwrap_ip(ip_text)
    except ValueError:
        return True  # Unparseable resolver output: fail closed.
    if not ip.is_global:
        return True
    return bool(ip.is_loopback or ip.is_private or _is_always_blocked_ip(ip_text))


def validate_external_url(url: str, *, allow_private: bool | None = None) -> str:
    """Validate an outbound URL and return it unchanged.

    Raises :class:`SsrfBlockedError` (a ``ValueError``) when the scheme
    is not http/https, the hostname is missing or unresolvable, or any
    resolved address is non-public. ``allow_private`` overrides the
    ``ALLOW_PRIVATE_MCP_URLS`` config when explicitly passed.
    """
    if not url or not isinstance(url, str):
        raise SsrfBlockedError("URL is required.")
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise SsrfBlockedError(
            f"URL scheme must be http or https, got {parsed.scheme!r}."
        )
    hostname = parsed.hostname
    if not hostname:
        raise SsrfBlockedError("URL must include a hostname.")
    if hostname.rstrip(".").lower() in _ALWAYS_BLOCKED_HOSTS:
        raise SsrfBlockedError(f"URL host {hostname!r} is disallowed.")
    if allow_private is None:
        allow_private = _allow_private()
    try:
        addresses = _resolve(hostname)
    except OSError as e:
        sentry_sdk.capture_exception(e)
        raise SsrfBlockedError(
            f"Hostname {hostname!r} could not be resolved."
        ) from e
    if not addresses:
        raise SsrfBlockedError(f"Hostname {hostname!r} could not be resolved.")
    checker = _is_always_blocked_ip if allow_private else _is_blocked_ip
    for address in addresses:
        if checker(address):
            raise SsrfBlockedError(
                f"URL host {hostname!r} resolves to a disallowed address ({address})."
            )
    return url


_NEO4J_SCHEMES = frozenset(
    {"bolt", "bolt+s", "bolt+ssc", "neo4j", "neo4j+s", "neo4j+ssc"}
)
_QDRANT_SCHEMES = frozenset({"http", "https"})


def _check_literal_ip(hostname: str, *, allow_private: bool) -> bool:
    """If hostname is a literal IP, validate it and return True; else False."""
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        return False
    checker = _is_always_blocked_ip if allow_private else _is_blocked_ip
    if checker(hostname):
        raise SsrfBlockedError(
            f"URL host {hostname!r} is a disallowed IP address."
        )
    return True


def _validate_byod_uri(
    raw_uri: str,
    *,
    allowed_schemes: frozenset[str],
    allow_private: bool,
    resolve_dns: bool,
) -> str:
    """Validate a tenant-supplied BYOD database URI against SSRF & path escapes."""
    if not raw_uri or not isinstance(raw_uri, str):
        raise SsrfBlockedError("BYOD URI is required.")
    cleaned = raw_uri.strip()
    if cleaned.startswith(("/", "./", "../", ":")) or cleaned.lower().startswith("file:"):
        raise SsrfBlockedError("Local filesystem paths are not allowed for BYOD URIs.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in allowed_schemes:
        raise SsrfBlockedError(
            f"Disallowed BYOD URI scheme {parsed.scheme!r}."
        )
    hostname = parsed.hostname
    if not hostname:
        raise SsrfBlockedError("BYOD URI must include a hostname.")
    if hostname.rstrip(".").lower() in _ALWAYS_BLOCKED_HOSTS:
        raise SsrfBlockedError(f"BYOD host {hostname!r} is disallowed.")
    if not allow_private and hostname.lower() == "localhost":
        raise SsrfBlockedError("Loopback BYOD host is disallowed.")

    is_literal = _check_literal_ip(hostname, allow_private=allow_private)
    if is_literal or not resolve_dns or allow_private:
        return cleaned

    try:
        addresses = _resolve(hostname)
    except OSError as e:
        sentry_sdk.capture_exception(e)
        raise SsrfBlockedError(
            f"Hostname {hostname!r} could not be resolved."
        ) from e
    if not addresses:
        raise SsrfBlockedError(f"Hostname {hostname!r} could not be resolved.")
    for address in addresses:
        if _is_blocked_ip(address):
            raise SsrfBlockedError(
                f"BYOD host {hostname!r} resolves to a disallowed address ({address})."
            )
    return cleaned


def validate_byod_qdrant_url(
    url: str, *, allow_private: bool = False, resolve_dns: bool = True
) -> str:
    """Validate a tenant-supplied BYOD Qdrant URL (http/https only, no local paths)."""
    return _validate_byod_uri(
        url,
        allowed_schemes=_QDRANT_SCHEMES,
        allow_private=allow_private,
        resolve_dns=resolve_dns,
    )


def validate_byod_neo4j_uri(
    uri: str, *, allow_private: bool = False, resolve_dns: bool = True
) -> str:
    """Validate a tenant-supplied BYOD Neo4j URI (bolt/neo4j schemes only)."""
    return _validate_byod_uri(
        uri,
        allowed_schemes=_NEO4J_SCHEMES,
        allow_private=allow_private,
        resolve_dns=resolve_dns,
    )
