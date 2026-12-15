"""Tests for camosur.brain.fetch: hardened stdlib HTTPS helper."""

from __future__ import annotations

import io
import socket

import pytest

from camosur.brain import fetch


class FakeResponse:
    def __init__(
        self,
        status: int = 200,
        body: bytes = b"ok",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self._stream = io.BytesIO(body)
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.closed = False

    def getheader(self, name: str, default: str | None = None) -> str | None:
        return self._headers.get(name.lower(), default)

    def read(self, amt: int = -1) -> bytes:
        return self._stream.read(amt)

    def close(self) -> None:
        self.closed = True


def _public_v6_and_v4(host, port, family, socktype):
    return [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
        (
            socket.AF_INET6,
            socket.SOCK_STREAM,
            6,
            "",
            ("2606:2800:220:1:248:1893:25c8:1946", port, 0, 0),
        ),
    ]


def test_fetch_success_orders_ipv6_first_and_sets_safe_headers():
    seen: dict = {}

    def connect_fn(host, port, target, addresses, headers, timeout, ssl_context):
        seen["host"] = host
        seen["port"] = port
        seen["target"] = target
        seen["addresses"] = addresses
        seen["headers"] = headers
        return FakeResponse(
            200,
            b'{"title": "Test"}',
            {"Content-Type": "application/json; charset=utf-8"},
        )

    resp = fetch.fetch(
        "https://example.com/oembed?url=a",
        env=fetch.FetchEnv(
            resolver=_public_v6_and_v4,
            connect_fn=connect_fn,
        ),
    )
    assert resp.status == 200
    assert resp.content_type == "application/json; charset=utf-8"
    assert resp.body == b'{"title": "Test"}'
    assert resp.truncated is False
    assert seen["addresses"][0][0] == socket.AF_INET6
    assert seen["addresses"][1][0] == socket.AF_INET
    assert seen["headers"]["Accept-Encoding"] == "identity"
    assert seen["headers"]["Connection"] == "close"
    assert "Cookie" not in seen["headers"]


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://example.com/",
        "file:///etc/passwd",
        "ftp://example.com/a",
        "https://user:pass@example.com/",
        "https://example.com:8443/",
        "https://example.com:80/",
        "https:///nohost",
    ],
)
def test_fetch_rejects_disallowed_urls(bad_url):
    with pytest.raises(fetch.FetchError):
        fetch.fetch(
            bad_url,
            env=fetch.FetchEnv(
                resolver=_public_v6_and_v4, connect_fn=lambda *a: FakeResponse()
            ),
        )


@pytest.mark.parametrize(
    ("family", "ip"),
    [
        (socket.AF_INET, "127.0.0.1"),
        (socket.AF_INET, "10.0.0.1"),
        (socket.AF_INET, "172.16.0.1"),
        (socket.AF_INET, "192.168.1.1"),
        (socket.AF_INET, "169.254.169.254"),
        (socket.AF_INET, "0.0.0.0"),
        (socket.AF_INET6, "::1"),
        (socket.AF_INET6, "fc00::1"),
        (socket.AF_INET6, "fd12:3456::1"),
        (socket.AF_INET6, "fe80::1%eth0"),
        (socket.AF_INET6, "::ffff:127.0.0.1"),
        (socket.AF_INET6, "::ffff:10.0.0.1"),
    ],
)
def test_fetch_refuses_non_public_addresses(family, ip):
    def mixed_resolver(host, port, fam, st):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
            (family, socket.SOCK_STREAM, 6, "", (ip, port)),
        ]

    called = False

    def connect_fn(*args):
        nonlocal called
        called = True
        return FakeResponse()

    with pytest.raises(fetch.FetchError, match="non-public"):
        fetch.fetch(
            "https://example.com/",
            env=fetch.FetchEnv(resolver=mixed_resolver, connect_fn=connect_fn),
        )
    assert called is False


def test_fetch_follows_redirects_and_revalidates_each_hop():
    responses = {
        ("short.example", "/abc"): FakeResponse(
            302, b"", {"Location": "https://www.example.com/watch?v=1"}
        ),
        ("www.example.com", "/watch?v=1"): FakeResponse(
            301, b"", {"Location": "/final"}
        ),
        ("www.example.com", "/final"): FakeResponse(
            200, b"<html><title>Hi</title></html>", {"Content-Type": "text/html"}
        ),
    }

    def connect_fn(host, port, target, addresses, headers, timeout, ssl_context):
        return responses[(host, target)]

    resp = fetch.fetch(
        "https://short.example/abc",
        env=fetch.FetchEnv(
            resolver=_public_v6_and_v4,
            connect_fn=connect_fn,
        ),
    )
    assert resp.url == "https://www.example.com/final"
    assert resp.body == b"<html><title>Hi</title></html>"


def test_fetch_rejects_redirect_to_http_or_private_ip():
    def connect_fn(host, port, target, addresses, headers, timeout, ssl_context):
        return FakeResponse(302, b"", {"Location": "http://example.com/insecure"})

    with pytest.raises(fetch.FetchError, match="only https"):
        fetch.fetch(
            "https://example.com/start",
            env=fetch.FetchEnv(
                resolver=_public_v6_and_v4,
                connect_fn=connect_fn,
            ),
        )


def test_fetch_detects_redirect_loop_and_cap():
    def loop_connect(host, port, target, addresses, headers, timeout, ssl_context):
        next_target = "/b" if target == "/a" else "/a"
        return FakeResponse(302, b"", {"Location": next_target})

    with pytest.raises(fetch.FetchError, match="loop"):
        fetch.fetch(
            "https://example.com/a",
            env=fetch.FetchEnv(
                resolver=_public_v6_and_v4,
                connect_fn=loop_connect,
            ),
        )

    step = 0

    def chain_connect(host, port, target, addresses, headers, timeout, ssl_context):
        nonlocal step
        step += 1
        return FakeResponse(302, b"", {"Location": f"/hop/{step}"})

    with pytest.raises(fetch.FetchError, match="redirects"):
        fetch.fetch(
            "https://example.com/start",
            max_redirects=2,
            env=fetch.FetchEnv(
                resolver=_public_v6_and_v4,
                connect_fn=chain_connect,
            ),
        )


def test_fetch_enforces_size_cap_and_allows_truncation_when_requested():
    payload = b"x" * 100

    with pytest.raises(fetch.FetchError, match="exceeded"):
        fetch.fetch(
            "https://example.com/",
            policy=fetch.BodyPolicy(max_bytes=50, allow_truncate=False),
            env=fetch.FetchEnv(
                resolver=_public_v6_and_v4,
                connect_fn=lambda *a: FakeResponse(200, payload),
            ),
        )

    resp = fetch.fetch(
        "https://example.com/",
        policy=fetch.BodyPolicy(max_bytes=50, allow_truncate=True),
        env=fetch.FetchEnv(
            resolver=_public_v6_and_v4,
            connect_fn=lambda *a: FakeResponse(200, payload),
        ),
    )
    assert resp.truncated is True
    assert resp.body == b"x" * 50


def test_fetch_checks_allowed_content_types():
    with pytest.raises(fetch.FetchError, match="content-type"):
        fetch.fetch(
            "https://example.com/file.bin",
            policy=fetch.BodyPolicy(allowed_content_types=("text/html",)),
            env=fetch.FetchEnv(
                resolver=_public_v6_and_v4,
                connect_fn=lambda *a: FakeResponse(
                    200, b"binary", {"Content-Type": "application/octet-stream"}
                ),
            ),
        )


def test_fetch_enforces_timeout():
    ticks = iter([0.0, 5.0])
    with pytest.raises(fetch.FetchError, match="timed out"):
        fetch.fetch(
            "https://example.com/",
            timeout=4.0,
            env=fetch.FetchEnv(
                resolver=_public_v6_and_v4,
                connect_fn=lambda *a: FakeResponse(),
                clock=lambda: next(ticks),
            ),
        )
