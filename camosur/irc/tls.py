"""TLS to the IRC server, optionally pinned to a leaf certificate."""

import asyncio
import contextlib
import hashlib
import hmac
import logging
import socket
import ssl

PORT = 6697
PLAIN_PORT = 6667

LOG = logging.getLogger(__name__)


def pinned_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


async def open_tls(
    host: str,
    family: socket.AddressFamily,
    fingerprint: str | None = None,
    port: int = PORT,
):
    """Connects over TLS; with a fingerprint, trusts only that leaf certificate."""
    context = pinned_context() if fingerprint else ssl.create_default_context()
    reader, writer = await asyncio.open_connection(
        host, port, ssl=context, family=family
    )
    if fingerprint:
        ssl_obj = writer.get_extra_info("ssl_object")
        der = ssl_obj.getpeercert(binary_form=True) if ssl_obj is not None else None
        if der is None or not hmac.compare_digest(
            hashlib.sha256(der).hexdigest(), fingerprint
        ):
            LOG.warning("fingerprint mismatch for %s", host)
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
            raise ssl.SSLError("fingerprint mismatch")
    return reader, writer


async def open_plain(
    host: str,
    family: socket.AddressFamily,
    port: int = PLAIN_PORT,
):
    """Connects over plain TCP without TLS."""
    return await asyncio.open_connection(host, port, family=family)
