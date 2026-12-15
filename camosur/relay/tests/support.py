import asyncio
import contextlib
import socket

from camosur import irc
from camosur.relay.config import Config, NetworkConfig, Timing
from camosur.relay.supervisor import Relay, Seams
from camosur.shared.keys import split_pk

FAST = Timing(
    outbox=0.02,
    reconcile=0.05,
    metric=0.05,
    metric_offset=0.0,
    connect_timeout=2,
    backoff_min=0.05,
    backoff_max=0.2,
    stable=0.05,
    ident_read=0.2,
)
LINK = irc.Timing(motd_wait=0.6, ison=0.05, idle_ping=5, send_interval=0.001)
EFNET = NetworkConfig(
    name="efnet",
    servers=("one.test", "two.test"),
    nicks=("camosur", "camosur_", "camosur^"),
    realname="camosur",
    family=socket.AF_INET6,
    ident=False,
)
CONFIG = Config(networks={"efnet": EFNET}, version="test0000")


class FakeStore:
    def __init__(self):
        self.events = []
        self.members = {}
        self.nicks = {}
        self.links = []
        self.waiting = {}
        self.joined = set()
        self.outbox = []
        self.public_commands = ()
        self.lose_claims = 0

    def put_event(self, pk, epoch, seq, event):
        self.events.append((pk, seq, event))

    def put_ctcp(self, network, epoch, seq, event):
        self.events.append((f"NET#{network}", seq, event))

    def put_members(self, pk, members):
        self.members[split_pk(pk)[1]] = dict(members)

    def put_nick(self, network, nick):
        self.nicks[network] = nick

    def put_link(self, network, connected, error, epoch):
        self.links.append((network, connected, error))

    def put_waiting(self, network, channels):
        self.waiting[network] = list(channels)

    def commands(self):
        return tuple(self.public_commands)

    def joined_channels(self, network):
        return sorted(self.joined)

    def due_outbox(self, network=None):
        if network is None:
            return list(self.outbox)
        return [i for i in self.outbox if i.get("network", "efnet") == network]

    def claim(self, item):
        if self.lose_claims:
            self.lose_claims -= 1
            self.outbox.remove(item)
            return False
        if item in self.outbox:
            self.outbox.remove(item)
            return True
        return False

    def kinds(self, pk):
        return [e["kind"] for p, _, e in self.events if p == pk]


@contextlib.asynccontextmanager
async def running(store, server, opener=None, config=CONFIG, written=None, **seams):
    metrics = []
    await server.start()

    async def connect(network, host):
        return await asyncio.open_connection("127.0.0.1", server.port)

    relay = Relay(
        config,
        store,
        lambda value, _ts=None: metrics.append(value),
        written,
        Seams(opener or connect, FAST, LINK, **seams),
    )
    relay.metrics = metrics
    task = asyncio.create_task(relay.run())
    try:
        yield relay
    finally:
        relay.stop.set()
        await asyncio.wait_for(task, 5)
        await server.stop()
    relay.result = task.result()
