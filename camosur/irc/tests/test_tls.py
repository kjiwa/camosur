import asyncio
import hashlib
import socket
import ssl

import pytest

from camosur.irc import open_tls


class TlsStream:
    def __init__(self, der):
        self.der = der
        self.closed = False
        self.written = []

    def get_extra_info(self, name):
        return self if name == "ssl_object" else None

    def getpeercert(self, binary_form=False):
        return self.der

    def write(self, data):
        self.written.append(data)

    def close(self):
        self.closed = True

    async def wait_closed(self):
        self.waited_closed = True


def fake_open_connection(monkeypatch, stream):
    calls = []
    families = []

    async def open_connection(host, port, ssl, family):
        calls.append(ssl)
        families.append(family)
        return object(), stream

    monkeypatch.setattr(asyncio, "open_connection", open_connection)
    return calls, families


def test_pinned_fingerprint_match_connects(monkeypatch):
    der = b"leaf-cert"
    stream = TlsStream(der)
    calls, _families = fake_open_connection(monkeypatch, stream)
    _reader, writer = asyncio.run(
        open_tls("a.test", socket.AF_INET6, hashlib.sha256(der).hexdigest())
    )
    assert writer is stream and not stream.closed
    assert calls[0].verify_mode == ssl.CERT_NONE and not calls[0].check_hostname


def test_pinned_fingerprint_mismatch_refuses_before_registration(monkeypatch, caplog):
    stream = TlsStream(b"other-cert")
    fake_open_connection(monkeypatch, stream)
    with pytest.raises(ssl.SSLError):
        asyncio.run(
            open_tls(
                "a.test", socket.AF_INET6, hashlib.sha256(b"leaf-cert").hexdigest()
            )
        )
    assert stream.closed and stream.written == []
    assert "fingerprint mismatch for a.test" in caplog.text


@pytest.mark.parametrize("family", [socket.AF_INET, socket.AF_INET6])
def test_open_tls_connects_over_the_configured_family(monkeypatch, family):
    _calls, families = fake_open_connection(monkeypatch, TlsStream(b"leaf-cert"))
    asyncio.run(open_tls("a.test", family))
    assert families == [family]


def test_no_fingerprint_keeps_default_verification(monkeypatch):
    stream = TlsStream(b"leaf-cert")
    calls, _families = fake_open_connection(monkeypatch, stream)
    asyncio.run(open_tls("a.test", socket.AF_INET6))
    assert calls[0].verify_mode == ssl.CERT_REQUIRED and calls[0].check_hostname


def test_pinned_fingerprint_missing_peer_cert_raises_ssl_error_and_waits_closed(
    monkeypatch,
):
    stream = TlsStream(None)
    stream.waited_closed = False
    fake_open_connection(monkeypatch, stream)
    with pytest.raises(ssl.SSLError):
        asyncio.run(
            open_tls(
                "a.test", socket.AF_INET6, hashlib.sha256(b"leaf-cert").hexdigest()
            )
        )
    assert stream.closed and stream.waited_closed
