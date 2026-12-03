"""RFC 1413 ident answers for the relay's live IRC connection."""

import asyncio
import contextlib
import ipaddress
import logging
import re

from relay.config import Config, Timing

IDENT_PORT = 113
IDENT_LINE_MAX = 1000
IDENT_MAX_CONCURRENT = 32
IDENT_QUERY = re.compile(r"\s*(\d{1,5})\s*,\s*(\d{1,5})\s*")

LOG = logging.getLogger("relay")


def same_host(first: str, second: str) -> bool:
    """Compares addresses, reading an IPv4-mapped IPv6 address as its IPv4."""

    def normalize(text: str):
        address = ipaddress.ip_address(text.partition("%")[0])
        return getattr(address, "ipv4_mapped", None) or address

    return normalize(first) == normalize(second)


class IdentServer:
    """Answers ident queries for live IRC connections keyed by local TCP port."""

    def __init__(
        self,
        config: Config,
        timing: Timing,
        port: int,
        max_concurrent: int = IDENT_MAX_CONCURRENT,
    ):
        self.config = config
        self.timing = timing
        self.port = port
        self.server: asyncio.Server | None = None
        self.links: dict[int, tuple[tuple, tuple, str]] = {}
        self._changed = asyncio.Event()
        self._semaphore = asyncio.Semaphore(max_concurrent)

    def register_link(self, sockname: tuple, peername: tuple, username: str) -> int:
        local_port = int(sockname[1])
        self.links[local_port] = (sockname, peername, username)
        self._changed.set()
        return local_port

    def unregister_link(self, local_port: int) -> None:
        self.links.pop(local_port, None)
        self._changed.set()

    async def _wait_for_port(self, lport: int) -> None:
        deadline = asyncio.get_running_loop().time() + self.timing.ident_read
        while lport not in self.links:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return
            self._changed.clear()
            if lport in self.links:
                return
            await asyncio.wait_for(self._changed.wait(), remaining)

    async def start(self) -> None:
        if not self.config.ident:
            return
        try:
            self.server = await asyncio.start_server(
                self.answer_ident, None, self.port, limit=IDENT_LINE_MAX
            )
        except OSError as error:
            # relay.json can reach an instance whose unit predates the
            # capability that allows binding the port.
            LOG.warning("ident unavailable error=%s", type(error).__name__)

    def close(self) -> None:
        if self.server:
            self.server.close()

    async def answer_ident(self, reader, writer) -> None:
        """RFC 1413: names the relay's user only for a live IRC connection,
        and only to the IRC server on its other end."""
        if self._semaphore.locked():
            LOG.warning("ident concurrency limit reached")
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
            return
        async with self._semaphore:
            try:
                line = await asyncio.wait_for(reader.readline(), self.timing.ident_read)
                match = IDENT_QUERY.fullmatch(line.decode("ascii", errors="replace"))
                if match:
                    lport = int(match.group(1))
                    if lport not in self.links:
                        # The IRC server looks us up on accept, while the TLS handshake
                        # that registers the connection is still running.
                        with contextlib.suppress(TimeoutError):
                            await self._wait_for_port(lport)
                result, reply = self.ident_reply(
                    line, writer.get_extra_info("peername")
                )
                if reply:
                    writer.write(f"{reply}\r\n".encode())
                    await writer.drain()
            except (TimeoutError, ValueError, OSError):
                result = "bad-request"
            LOG.info("ident result=%s", result)
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

    def ident_reply(self, line: bytes, querier: tuple) -> tuple[str, str | None]:
        match = IDENT_QUERY.fullmatch(line.decode("ascii", errors="replace"))
        if not match:
            return "bad-request", "0 , 0 : ERROR : INVALID-PORT"
        lport, rport = int(match.group(1)), int(match.group(2))
        ports = f"{lport} , {rport}"
        username = self._match_link(lport, rport, querier[0])
        if username is None:
            return "no-user", f"{ports} : ERROR : NO-USER"
        return "userid", f"{ports} : USERID : UNIX : {username}"

    def _match_link(self, lport: int, rport: int, querier: str) -> str | None:
        link = self.links.get(lport)
        if link is None:
            return None
        (_, local_port, *_), (peer, peer_port, *_), username = link
        if lport == local_port and rport == peer_port and same_host(querier, peer):
            return username
        return None
