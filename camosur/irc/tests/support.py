import asyncio
import contextlib

from camosur import irc
from camosur.irc import message


class FakeServer:
    """Accepts one client at a time and answers like a small IRC server."""

    def __init__(
        self,
        taken=(),
        members=None,
        bot_token=None,
        motd="376",
        caps="",
        nicklen=9,
        accounts=None,
    ):
        self.bot_token = bot_token
        self.accounts = accounts
        self.motd = motd
        self.caps = caps
        self.nicklen = nicklen
        self.taken = {t.lower() for t in taken}
        self.members = members or {}
        self.lines = []
        self.nick = None
        self.user_seen = False
        self.welcomed = False
        self.writer = None
        self.connections = 0

    async def start(self):
        self.server = await asyncio.start_server(self.on_client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self):
        self.server.close()
        if self.writer:
            self.writer.close()

    async def on_client(self, reader, writer):
        self.connections += 1
        self.writer = writer
        self.nick, self.user_seen, self.welcomed = None, False, False
        while line := await reader.readline():
            text = line.decode().rstrip("\r\n")
            self.lines.append(text)
            self.react(message.parse(text))

    def send(self, line):
        self.writer.write(f"{line}\r\n".encode())

    def react(self, msg):
        handler = getattr(self, f"on_{msg.command.lower()}", None)
        if handler:
            handler(msg)

    def on_cap(self, msg):
        if not self.caps:
            return
        sub = msg.params[0].upper()
        if sub == "LS":
            self.send(f":srv CAP * LS :{self.caps}")
        elif sub == "REQ":
            self.send(f":srv CAP * ACK :{msg.params[-1]}")

    def on_nick(self, msg):
        new = msg.params[0]
        if new.lower() in self.taken:
            self.send(f":srv 433 * {new} :Nickname is already in use")
        elif self.welcomed:
            self.send(f":{self.nick}!~u@h NICK :{new}")
            self.nick = new
        else:
            self.nick = new
            self.welcome()

    def on_user(self, msg):
        self.user_seen = True
        self.welcome()

    def welcome(self):
        if self.nick and self.user_seen and not self.welcomed:
            self.welcomed = True
            self.send(f":srv 001 {self.nick} :welcome")
            tokens = f"NICKLEN={self.nicklen} CASEMAPPING=rfc1459"
            if self.bot_token:
                tokens += f" BOT={self.bot_token}"
            if self.accounts is not None:
                tokens += " WHOX"
            self.send(f":srv 005 {self.nick} {tokens} :ok")
            self.send(f":srv {self.motd} {self.nick} :end of MOTD")

    def on_ping(self, msg):
        self.send(f":srv PONG srv :{msg.params[0]}")

    def on_ison(self, msg):
        online = [
            n for param in msg.params for n in param.split() if n.lower() in self.taken
        ]
        self.send(f":srv 303 {self.nick} :{' '.join(online)}")

    def on_join(self, msg):
        self.send(f":{self.nick}!~u@h JOIN :{msg.params[0]}")

    def on_who(self, msg):
        channel = msg.params[0]
        token = msg.params[1].partition(",")[2] if len(msg.params) > 1 else ""
        for nick, (user, host) in self.members.get(channel, {}).items():
            if token:
                account = self.accounts.get(nick, "0")
                self.send(
                    f":srv 354 {self.nick} {token} {channel} {user} {host} {nick} {account}"
                )
            else:
                self.send(
                    f":srv 352 {self.nick} {channel} {user} {host} srv {nick} H :0 x"
                )
        self.send(f":srv 315 {self.nick} {channel} :End of WHO list")

    def on_part(self, msg):
        self.send(f":{self.nick}!~u@h PART {msg.params[0]}")

    async def until(self, predicate, timeout=3.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while not predicate():
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError(f"timed out; saw {self.lines}")
            await asyncio.sleep(0.01)


async def wait_for(predicate, timeout=3.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out")
        await asyncio.sleep(0.01)


def scenario(coroutine):
    asyncio.run(coroutine())


FAST = irc.Timing(motd_wait=0.6, ison=0.05, idle_ping=5, send_interval=0.001)
NICKS = ("camosur", "camosur_", "camosur^")


class Recorder(irc.Client):
    """A client that joins `join` once ready and records every hook call."""

    def __init__(self, reader, writer, stop, join=(), sasl=None, nicks=NICKS):
        super().__init__(
            reader,
            writer,
            identity=irc.Identity(nicks, "camosur", "camosur", "camosur test", sasl),
            timing=FAST,
            stop=stop,
        )
        self.join = join
        self.channel_events = []
        self.private_events = []
        self.channel_attrs = []
        self.private_attrs = []
        self.member_maps = {}
        self.ctcp_requests = []
        self.nick_changes = []
        self.account_changes = []
        self.invites = []

    def ready(self):
        for channel in self.join:
            self.send("JOIN", channel)

    def channel_event(self, channel, kind, prefix, **attrs):
        self.channel_events.append((channel, kind, attrs.get("text")))
        self.channel_attrs.append((channel, kind, prefix, dict(attrs)))

    def private_event(self, nick, kind, prefix, **attrs):
        self.private_events.append((nick, kind, attrs.get("text")))
        self.private_attrs.append((nick, kind, prefix, dict(attrs)))

    def members_changed(self, channel, members):
        self.member_maps[channel] = dict(members)

    def ctcp_request(self, prefix, target, command, replied):
        self.ctcp_requests.append((prefix, target, command, replied))

    def nick_changed(self, nick):
        self.nick_changes.append(nick)

    def account_changed(self, channel):
        self.account_changes.append(channel)

    def invited(self, channel, prefix, account):
        self.invites.append((channel, prefix, account))

    def kinds(self, channel):
        return [kind for chan, kind, _ in self.channel_events if chan == channel]


@contextlib.asynccontextmanager
async def connected(server, join=(), sasl=None, nicks=NICKS):
    await server.start()
    reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
    stop = asyncio.Event()
    client = Recorder(reader, writer, stop, join, sasl=sasl, nicks=nicks)
    task = asyncio.create_task(client.run())
    try:
        yield client
    finally:
        stop.set()
        await asyncio.wait_for(task, 5)
        await server.stop()
