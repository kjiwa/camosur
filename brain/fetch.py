"""Hardened stdlib-only HTTPS fetch helper shared by link titles and !weather."""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
from collections.abc import Callable, Iterable
from typing import NamedTuple
from urllib.parse import urljoin, urlsplit

DEFAULT_TIMEOUT = 4.0
DEFAULT_MAX_BYTES = 128 * 1024
MAX_REDIRECTS = 3
CHUNK_SIZE = 8192
_HTTPS_PORT = 443
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_DEFAULT_USER_AGENT = "camosur"


class FetchError(Exception):
    """Raised when an HTTPS fetch fails validation, network I/O, or size/redirect caps."""


class Response(NamedTuple):
    url: str
    status: int
    content_type: str
    body: bytes
    truncated: bool = False


def _is_public_ip(raw_ip: str) -> bool:
    """True only if `raw_ip` is globally routable and not private/loopback/link-local/ULA."""
    cleaned = raw_ip.split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return (
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def _validate_url(url: str) -> tuple[str, int, str]:
    """Validates `url` is `https://` on port 443 with no embedded credentials."""
    parts = urlsplit(url)
    if parts.scheme.lower() != "https":
        raise FetchError(f"unsupported scheme {parts.scheme!r}; only https is allowed")
    if parts.username is not None or parts.password is not None:
        raise FetchError("embedded credentials in URL are not allowed")
    if not parts.hostname:
        raise FetchError("URL missing hostname")
    try:
        port = parts.port
    except ValueError as err:
        raise FetchError(f"invalid port: {err}") from err
    if port is not None and port != _HTTPS_PORT:
        raise FetchError(f"unsupported port {port}; only {_HTTPS_PORT} is allowed")
    target = parts.path or "/"
    if parts.query:
        target = f"{target}?{parts.query}"
    return parts.hostname, _HTTPS_PORT, target


def _resolve_public(
    host: str,
    port: int,
    resolver: Callable[..., list[tuple]],
) -> list[tuple[int, str]]:
    """Resolves `host`, refuses if any returned IP is non-public, and orders IPv6 first."""
    try:
        infos = resolver(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except OSError as err:
        raise FetchError(f"DNS resolution failed for {host}: {err}") from err
    if not infos:
        raise FetchError(f"no addresses resolved for {host}")
    v6: list[tuple[int, str]] = []
    v4: list[tuple[int, str]] = []
    seen: set[tuple[int, str]] = set()
    for family, _socktype, _proto, _canonname, sockaddr in infos:
        if not sockaddr:
            continue
        ip = sockaddr[0]
        if not _is_public_ip(ip):
            raise FetchError(f"refused non-public address {ip} for {host}")
        item = (family, ip)
        if item in seen:
            continue
        seen.add(item)
        if family == socket.AF_INET6:
            v6.append(item)
        elif family == socket.AF_INET:
            v4.append(item)
    ordered = v6 + v4
    if not ordered:
        raise FetchError(f"no usable IPv6/IPv4 addresses for {host}")
    return ordered


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection that dials a pre-validated IP while verifying TLS for `host`."""

    def __init__(
        self,
        host: str,
        port: int,
        addresses: list[tuple[int, str]],
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host, port=port, timeout=timeout, context=context)
        self._addresses = addresses

    def connect(self) -> None:
        last_err: OSError | None = None
        for family, ip in self._addresses:
            raw_sock: socket.socket | None = None
            try:
                raw_sock = socket.socket(family, socket.SOCK_STREAM)
                raw_sock.settimeout(self.timeout)
                sockaddr = (
                    (ip, self.port, 0, 0)
                    if family == socket.AF_INET6
                    else (ip, self.port)
                )
                raw_sock.connect(sockaddr)
                self.sock = self._context.wrap_socket(
                    raw_sock, server_hostname=self.host
                )
                return
            except OSError as err:
                last_err = err
                if raw_sock is not None:
                    try:
                        raw_sock.close()
                    except OSError:
                        pass
        raise last_err or OSError(f"could not connect to {self.host}")


def _read_capped(
    resp: http.client.HTTPResponse,
    max_bytes: int,
    allow_truncate: bool,
    deadline: float,
    clock: Callable[[], float],
) -> tuple[bytes, bool]:
    chunks: list[bytes] = []
    total = 0
    truncated = False
    while True:
        if clock() >= deadline:
            raise FetchError("fetch timed out while reading response")
        chunk = resp.read(CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            if not allow_truncate:
                raise FetchError(f"response exceeded {max_bytes} bytes")
            excess = total - max_bytes
            chunks.append(chunk[: len(chunk) - excess])
            truncated = True
            break
        chunks.append(chunk)
    return b"".join(chunks), truncated


def _media_type(content_type: str) -> str:
    return content_type.split(";", 1)[0].strip().lower()


def _default_connect(
    host: str,
    port: int,
    target: str,
    addresses: list[tuple[int, str]],
    headers: dict[str, str],
    timeout: float,
    ssl_context: ssl.SSLContext,
) -> http.client.HTTPResponse:
    conn = _PinnedHTTPSConnection(host, port, addresses, timeout, ssl_context)
    try:
        conn.request("GET", target, headers=headers)
        return conn.getresponse()
    except BaseException:
        conn.close()
        raise


def fetch(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_redirects: int = MAX_REDIRECTS,
    accept: str = "*/*",
    allow_truncate: bool = False,
    user_agent: str = _DEFAULT_USER_AGENT,
    allowed_content_types: Iterable[str] | None = None,
    resolver: Callable[..., list[tuple]] = socket.getaddrinfo,
    connect_fn: Callable[..., http.client.HTTPResponse] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Response:
    """Fetches an `https://` URL with SSRF protection, IPv6 preference, and strict caps."""
    allowed_types = (
        frozenset(ct.strip().lower() for ct in allowed_content_types)
        if allowed_content_types is not None
        else None
    )
    deadline = clock() + timeout
    ssl_context = ssl.create_default_context()
    connector = connect_fn or _default_connect
    current = url
    visited: set[str] = set()

    for hop in range(max_redirects + 1):
        if current in visited:
            raise FetchError(f"redirect loop detected at {current}")
        visited.add(current)

        remaining = deadline - clock()
        if remaining <= 0:
            raise FetchError("fetch timed out")

        host, port, target = _validate_url(current)
        addresses = _resolve_public(host, port, resolver)
        headers = {
            "Host": host,
            "Accept": accept,
            "Accept-Encoding": "identity",
            "User-Agent": user_agent,
            "Connection": "close",
        }
        try:
            resp = connector(
                host, port, target, addresses, headers, remaining, ssl_context
            )
        except FetchError:
            raise
        except (OSError, ssl.SSLError, http.client.HTTPException) as err:
            raise FetchError(f"request failed for {host}: {err}") from err

        try:
            status = resp.status
            if status in _REDIRECT_STATUSES:
                location = resp.getheader("Location")
                if not location:
                    raise FetchError(f"redirect {status} missing Location header")
                if hop >= max_redirects:
                    raise FetchError(f"exceeded {max_redirects} redirects")
                current = urljoin(current, location)
                continue

            content_type = resp.getheader("Content-Type") or ""
            media = _media_type(content_type)
            if allowed_types is not None and media not in allowed_types:
                raise FetchError(f"disallowed content-type {media!r}")

            body, truncated = _read_capped(
                resp, max_bytes, allow_truncate, deadline, clock
            )
            return Response(
                url=current,
                status=status,
                content_type=content_type,
                body=body,
                truncated=truncated,
            )
        finally:
            try:
                resp.close()
            except OSError:
                pass

    raise FetchError(f"exceeded {max_redirects} redirects")
