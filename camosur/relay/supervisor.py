"""The relay: session backoff, ordered event writes and the SiteUp metric."""

import asyncio
import contextlib
import logging
import math
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from camosur import irc
from camosur.relay.config import Config, NetworkConfig, Timing
from camosur.relay.ident import IDENT_PORT, IdentServer
from camosur.relay.session import Session
from camosur.relay.store import STORE_ERRORS, Store
from camosur.shared.events import Event

LOG = logging.getLogger("relay")
QUEUE_MAXSIZE = 1000
STOPPED = "relay stopped"


def peer_of(writer: asyncio.StreamWriter) -> str:
    peer = writer.get_extra_info("peername")
    return str(peer[0]) if peer else "unknown"


Opener = Callable[
    [NetworkConfig, str], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]
]


@dataclass(frozen=True)
class Seams:
    """Overrides of how `Relay` reaches the network, the clock and the environment; None
    selects the real one."""

    opener: Opener | None = None
    timing: Timing | None = None
    link: irc.Timing | None = None
    ident_port: int = IDENT_PORT
    env: Mapping[str, str] | None = None
    queue_maxsize: int = QUEUE_MAXSIZE


LIVE_SEAMS = Seams()


class Relay:
    """Runs one session loop per network with backoff and writes events in order."""

    def __init__(
        self,
        config: Config,
        store: Store,
        metric: Callable[..., None],
        written: Callable[[], None] | None = None,
        seams: Seams = LIVE_SEAMS,
    ):
        for net in config.networks.values():
            net.sasl_credentials(seams.env)
        self.config = config
        self.store = store
        self.metric = metric
        self.opener = seams.opener or self.open_pinned
        self.timing = seams.timing or Timing()
        self.link = seams.link or irc.Timing()
        self.ident = IdentServer(config, self.timing, seams.ident_port)
        self.written = written
        self.env = seams.env
        self.stop = asyncio.Event()
        self.connected_networks: set[str] = set()
        self.exit_code = 0
        self.seq = 0
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=seams.queue_maxsize)

    @property
    def connected(self) -> bool:
        return bool(self.config.networks) and len(self.connected_networks) == len(
            self.config.networks
        )

    def set_connected(self, network: str, value: bool) -> None:
        if value:
            self.connected_networks.add(network)
        else:
            self.connected_networks.discard(network)

    async def call(self, function, *args):
        return await asyncio.to_thread(function, *args)

    def _enqueue(self, item: tuple) -> None:
        if self.queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self.queue.get_nowait()
                self.queue.task_done()
            LOG.warning("relay queue full; dropped oldest item")
        self.queue.put_nowait(item)

    def emit(self, pk: str, kind: str, source: str, **attrs) -> None:
        """Queues one event; `self_line` marks lines the relay itself sent."""
        self.seq += 1
        event = Event(kind, source, **attrs).to_item()
        self._enqueue(("event", pk, time.time(), self.seq, event))

    def emit_ctcp(self, network: str, source: str, **attrs) -> None:
        """Queues one CTCP request for `network`."""
        self.seq += 1
        event = Event("CTCP", source, **attrs).to_item()
        self._enqueue(("ctcp", network, time.time(), self.seq, event))

    def emit_members(self, pk: str, members: dict[str, str]) -> None:
        self._enqueue(("members", pk, dict(members)))

    def emit_nick(self, network: str, nick: str) -> None:
        self._enqueue(("nick", network, nick))

    def emit_link(self, network: str, connected: bool, error: str = "") -> None:
        self._enqueue(("link", network, connected, error, time.time()))

    def emit_waiting(self, network: str, channels: list[str]) -> None:
        self._enqueue(("waiting", network, channels))

    async def run(self) -> int:
        background = [
            asyncio.create_task(self.write_events()),
            asyncio.create_task(self.report_metric()),
        ]
        try:
            await self.ident.start()
            await asyncio.gather(
                *(self.connect_loop(net) for net in self.config.networks.values())
            )
        finally:
            self.ident.close()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.queue.join(), 5)
            for task in background:
                task.cancel()
            await asyncio.gather(*background, return_exceptions=True)
        return self.exit_code

    async def pause(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.stop.wait(), seconds)

    async def write_events(self) -> None:
        while True:
            item = await self.queue.get()
            try:
                await self.call(self.store_item, item)
                if item[0] == "event" and self.written:
                    self.written()
            except STORE_ERRORS:
                LOG.warning("event write failed")
            finally:
                self.queue.task_done()

    def store_item(self, item: tuple) -> None:
        if item[0] == "event":
            self.store.put_event(*item[1:])
        elif item[0] == "ctcp":
            self.store.put_ctcp(*item[1:])
        elif item[0] == "nick":
            self.store.put_nick(*item[1:])
        elif item[0] == "link":
            self.store.put_link(*item[1:])
        elif item[0] == "waiting":
            self.store.put_waiting(*item[1:])
        else:
            self.store.put_members(*item[1:])

    async def report_metric(self) -> None:
        period = self.timing.metric
        offset = min(self.timing.metric_offset, period / 2)
        last_slot: float | None = None
        while True:
            now = time.time()
            slot = (math.floor((now - offset) / period) + 1) * period
            if last_slot is not None and slot <= last_slot:
                slot = last_slot + period
            await asyncio.sleep(max(0.0, slot + offset - now))
            last_slot = slot
            try:
                await self.call(self.metric, int(self.connected), slot)
            except STORE_ERRORS:
                LOG.warning("metric write failed")

    def open_pinned(self, network: NetworkConfig, host: str):
        port = network.port(host)
        if network.uses_tls(host):
            if port == irc.PORT:
                return irc.open_tls(
                    host,
                    network.family,
                    network.fingerprints.get(host),
                )
            return irc.open_tls(
                host,
                network.family,
                network.fingerprints.get(host),
                port=port,
            )
        return irc.open_plain(host, network.family, port=port)

    async def connect_loop(self, network: NetworkConfig) -> None:
        timing = self.timing
        backoff = timing.backoff_min
        attempt = 0
        while not self.stop.is_set():
            host = network.servers[attempt % len(network.servers)]
            attempt += 1
            started = time.monotonic()
            reason = STOPPED
            try:
                reader, writer = await asyncio.wait_for(
                    self.opener(network, host), timing.connect_timeout
                )
                LOG.info(
                    "connected network=%s host=%s peer=%s",
                    network.name,
                    host,
                    peer_of(writer),
                )
                await Session(self, network, reader, writer).run()
            except (OSError, ValueError) as error:
                LOG.warning(
                    "session ended network=%s error=%s detail=%s",
                    network.name,
                    type(error).__name__,
                    error,
                )
                reason = str(error) or type(error).__name__
            finally:
                self.emit_link(network.name, False, reason)
            if self.stop.is_set():
                return
            if time.monotonic() - started > timing.stable:
                backoff = timing.backoff_min
            await self.pause(backoff)
            backoff = min(backoff * 2, timing.backoff_max)
