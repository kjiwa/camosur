"""One IRC connection: registration, keepalive, nick and channel state, sending."""

import asyncio
import base64
import contextlib
import logging
from dataclasses import dataclass, field

from camosur.irc import message, numerics
from camosur.irc.ctcp import CtcpAnswerer, name_of
from camosur.irc.ratelimit import RateLimiter

SIGNOFF = "shutting down"
CLOSED = "server closed the connection"
CHANTYPES = "#&"
PRIVMSG = "PRIVMSG"
ACTION = "ACTION"
# WHOX fields, in the order a 354 reply carries them: token, channel, user, host, nick, account.
WHOX_FIELDS = "%tcuhna"
WHOX_TOKEN = "1"
WHOX_LOGGED_OUT = "0"

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class SaslPlain:
    username: str
    password: str = field(repr=False)


@dataclass(frozen=True)
class Identity:
    """Who the client is: the nicks it tries in order, its user name and real name, its
    CTCP VERSION answer and its SASL login."""

    nicks: tuple[str, ...]
    username: str
    realname: str
    version: str
    sasl: SaslPlain | None = None


@dataclass(frozen=True)
class Timing:
    idle_ping: float = 120.0
    motd_wait: float = 30.0
    ison: float = 60.0
    send_interval: float = 2.0
    send_burst: int = 4
    ctcp_interval: float = 5.0


class Client:
    """Protocol half of a bot; subclasses override the hooks below."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        identity: Identity,
        timing: Timing,
        stop: asyncio.Event,
    ):
        self.reader = reader
        self.writer = writer
        self.nicks = identity.nicks
        self.username = identity.username
        self.realname = identity.realname
        self.timing = timing
        self.stop = stop
        self.sasl = identity.sasl
        self.nick = identity.nicks[0]
        self.tried = {message.casefold(self.nick)}
        self.casemapping = "rfc1459"
        self.nicklen: int | None = None
        self.registered = False
        self.is_ready = False
        self.bot_mode = ""
        self.whox = False
        self.motd_timer: asyncio.TimerHandle | None = None
        self.channels: dict[str, str] = {}
        self.members: dict[str, dict[str, str]] = {}
        self.listed: set[str] = set()
        self.available_caps: dict[str, str] = {}
        self.requested_caps: set[str] = set()
        self.enabled_caps: set[str] = set()
        self.sasl_authenticated = False
        self.accounts: dict[str, str] = {}
        self._sasl_sent = False
        self.pinged = False
        self.last_error = ""
        self.limiter = RateLimiter(timing.send_burst, timing.send_interval)
        self.ctcp = CtcpAnswerer(identity.version, timing.ctcp_interval)

    def ready(self) -> None:
        """The server finished its MOTD (or `motd_wait` passed) and the bot mode is set."""

    def channel_event(self, channel: str, kind: str, prefix: str, **attrs) -> None:
        """An event in a joined channel; `channel` is case-folded."""

    def private_event(self, nick: str, kind: str, prefix: str, **attrs) -> None:
        """A private PRIVMSG or ACTION; `nick` is the case-folded sender."""

    def members_changed(self, channel: str, members: dict[str, str]) -> None:
        """The member map (folded nick to prefix) of a joined channel changed."""

    def account_changed(self, channel: str) -> None:
        """A member of a joined channel logged in to or out of an account."""

    def invited(self, channel: str, prefix: str, account: str) -> None:
        """Someone invited the client to `channel`, case-folded; `account` is theirs,
        empty when the server did not say."""

    def ctcp_request(
        self, prefix: str, target: str, command: str, replied: bool
    ) -> None:
        """A CTCP request other than ACTION arrived; `command` is normalised."""

    def nick_changed(self, nick: str) -> None:
        """The client's own nick was confirmed on welcome or changed by NICK."""

    async def run(self, *workers) -> None:
        """Reads the connection, with the caller's coroutines beside it, until
        one ends or `stop` is set (then QUIT)."""
        self.register()
        tasks = [
            asyncio.create_task(self.read_loop()),
            asyncio.create_task(self.periodic(self.timing.ison, self.check_nick)),
            *(asyncio.create_task(worker) for worker in workers),
        ]
        stopper = asyncio.create_task(self.stop.wait())
        try:
            done, _ = await asyncio.wait(
                [*tasks, stopper], return_when=asyncio.FIRST_COMPLETED
            )
            if stopper in done:
                self.send("QUIT", SIGNOFF)
                await self.flush()
            else:
                for task in done:
                    task.result()
        finally:
            if self.motd_timer:
                self.motd_timer.cancel()
            for task in (*tasks, stopper):
                task.cancel()
            await asyncio.gather(*tasks, stopper, return_exceptions=True)
            self.writer.close()
            with contextlib.suppress(OSError):
                await self.writer.wait_closed()

    def fold(self, text: str) -> str:
        return message.casefold(text, self.casemapping)

    def is_channel(self, target: str) -> bool:
        return target[:1] in CHANTYPES

    def send(self, command: str, *params: str) -> None:
        self.writer.write(f"{message.build(command, *params)}\r\n".encode())

    async def flush(self) -> None:
        with contextlib.suppress(OSError):
            await self.writer.drain()

    async def send_text(self, target: str, kind: str, chunk: str) -> None:
        """Sends one PRIVMSG, NOTICE or ACTION line under the send bucket."""
        await self.limiter.acquire()
        if kind == ACTION:
            self.send(PRIVMSG, target, f"\x01ACTION {chunk}\x01")
        else:
            self.send(kind, target, chunk)
        await self.flush()

    def register(self) -> None:
        self.send("CAP", "LS", "302")
        self.send("NICK", self.nick)
        self.send("USER", self.username, "0", "*", self.realname)

    async def read_loop(self) -> None:
        while True:
            try:
                raw = await asyncio.wait_for(
                    self.reader.readline(), self.timing.idle_ping
                )
            except TimeoutError:
                if self.pinged:
                    raise ConnectionError(self.last_error or "server silent") from None
                self.pinged = True
                self.send("PING", self.nick)
                await self.flush()
                continue
            if not raw:
                raise ConnectionError(self.last_error or CLOSED)
            self.pinged = False
            self.handle(message.parse(raw.decode(errors="replace")))
            await self.writer.drain()

    async def periodic(self, interval: float, action) -> None:
        while True:
            await asyncio.sleep(interval)
            if self.registered:
                await action()

    _HANDLERS: dict[str, str] = {
        "PING": "on_ping",
        "CAP": "on_cap",
        "AUTHENTICATE": "on_authenticate",
        "JOIN": "on_join",
        "PART": "on_part",
        "KICK": "on_kick",
        "QUIT": "on_quit",
        "NICK": "on_nick",
        "ACCOUNT": "on_account",
        "INVITE": "on_invite",
        "TOPIC": "on_topic",
        "PRIVMSG": "on_privmsg",
        "ERROR": "on_error",
        numerics.RPL_WELCOME: "on_welcome",
        numerics.RPL_ISUPPORT: "on_isupport",
        numerics.RPL_ISON: "on_ison",
        numerics.RPL_WHOREPLY: "on_who_reply",
        numerics.RPL_WHOSPCRPL: "on_whox_reply",
        numerics.RPL_ENDOFWHO: "on_end_of_who",
        numerics.ERR_CANNOTSENDTOCHAN: "on_send_refused",
        numerics.RPL_LOGGEDIN: "on_sasl_logged_in",
        **dict.fromkeys(numerics.MOTD_DONE_NUMERICS, "on_end_of_motd"),
        **dict.fromkeys(numerics.NICK_REJECTED_NUMERICS, "on_nick_in_use"),
        **dict.fromkeys(numerics.JOIN_REFUSED_NUMERICS, "on_join_refused"),
        **dict.fromkeys(numerics.SASL_SUCCESS_NUMERICS, "on_sasl_success"),
        **dict.fromkeys(numerics.SASL_FAILURE_NUMERICS, "on_sasl_failed"),
    }

    def handle(self, msg: message.Message) -> None:
        method_name = self._HANDLERS.get(msg.command)
        if not method_name:
            return
        try:
            getattr(self, method_name)(msg)
        except IndexError:
            LOG.warning("ignored short %s line", msg.command)

    def on_error(self, msg: message.Message) -> None:
        self.last_error = msg.params[-1]
        LOG.warning("server error reason=%s", self.last_error)

    def on_ping(self, msg: message.Message) -> None:
        self.send("PONG", *msg.params[-1:])

    def on_cap(self, msg: message.Message) -> None:
        sub = msg.params[1].upper()
        if sub == "LS":
            if len(msg.params) >= 4 and msg.params[2] == "*":
                self._parse_caps(msg.params[3])
            else:
                self._parse_caps(msg.params[-1])
                self._request_caps()
        elif sub == "ACK":
            self.enabled_caps.update(msg.params[-1].split())
            if "sasl" in self.enabled_caps and self.sasl is not None:
                self.send("AUTHENTICATE", "PLAIN")
            else:
                self.send("CAP", "END")
        elif sub == "NAK":
            if self.sasl is not None and "sasl" in self.requested_caps:
                raise ConnectionError("SASL capability rejected")
            self.send("CAP", "END")

    def _parse_caps(self, raw: str) -> None:
        for token in raw.split():
            name, _, value = token.partition("=")
            self.available_caps[name] = value

    def _request_caps(self) -> None:
        wanted = [
            cap
            for cap in ("account-notify", "account-tag", "extended-join")
            if cap in self.available_caps
        ]
        if self.sasl is not None:
            mechs = self.available_caps.get("sasl")
            supported = "sasl" in self.available_caps and (
                not mechs or "PLAIN" in {m.upper() for m in mechs.split(",")}
            )
            if not supported:
                LOG.warning("SASL PLAIN not supported by server")
                raise ConnectionError("SASL PLAIN not supported by server")
            wanted.append("sasl")
        if wanted:
            self.requested_caps = set(wanted)
            self.send("CAP", "REQ", " ".join(wanted))
        else:
            self.send("CAP", "END")

    def on_authenticate(self, msg: message.Message) -> None:
        if (
            self.sasl is None
            or self._sasl_sent
            or not msg.params
            or msg.params[0] != "+"
        ):
            return
        self._sasl_sent = True
        raw = f"{self.sasl.username}\x00{self.sasl.username}\x00{self.sasl.password}".encode()
        encoded = base64.b64encode(raw).decode("ascii")
        for i in range(0, len(encoded), 400):
            self.send("AUTHENTICATE", encoded[i : i + 400])
        if len(encoded) % 400 == 0:
            self.send("AUTHENTICATE", "+")

    def on_sasl_logged_in(self, msg: message.Message) -> None:
        account = msg.params[2] if len(msg.params) > 2 else ""
        LOG.info("sasl logged in account=%s", account)

    def on_sasl_success(self, msg: message.Message) -> None:
        self.sasl_authenticated = True
        self.send("CAP", "END")

    def on_sasl_failed(self, msg: message.Message) -> None:
        LOG.warning("sasl failed numeric=%s", msg.command)
        raise ConnectionError("SASL authentication failed")

    def on_welcome(self, msg: message.Message) -> None:
        self.nick = msg.params[0]
        self.registered = True
        self.motd_timer = asyncio.get_running_loop().call_later(
            self.timing.motd_wait, self.become_ready
        )
        self.nick_changed(self.nick)
        LOG.info("registered")

    def on_isupport(self, msg: message.Message) -> None:
        for token in msg.params[1:-1]:
            key, _, value = token.partition("=")
            if key == "CASEMAPPING" and value:
                self.casemapping = value
            elif key == "NICKLEN" and value.isdigit() and int(value) > 0:
                self.nicklen = int(value)
            elif key == "BOT" and len(value) == 1 and value.isalpha():
                self.bot_mode = value
            elif key == "WHOX":
                self.whox = True

    def on_end_of_motd(self, msg: message.Message) -> None:
        self.become_ready()

    def become_ready(self) -> None:
        if self.is_ready:
            return
        # The mode goes out before any JOIN: some servers refuse it once joined.
        if self.bot_mode:
            self.send("MODE", self.nick, f"+{self.bot_mode}")
        self.is_ready = True
        self.ready()

    def on_join_refused(self, msg: message.Message) -> None:
        LOG.warning("join refused numeric=%s channel=%s", msg.command, msg.params[1])

    def on_send_refused(self, msg: message.Message) -> None:
        LOG.warning("send refused numeric=%s target=%s", msg.command, msg.params[1])

    def on_nick_in_use(self, msg: message.Message) -> None:
        if self.registered:
            return
        self.tried.add(self.fold(self.nick))
        fallback = message.next_nick(
            self.nicks, self.tried, self.nicklen, casemapping=self.casemapping
        )
        if fallback is None:
            raise ConnectionError("no free nick")
        self.nick = fallback
        self.send("NICK", fallback)

    def on_ison(self, msg: message.Message) -> None:
        online = {self.fold(nick) for nick in msg.params[-1].split()}
        for candidate in self._preferred_nicks():
            if self.fold(candidate) not in online:
                self.reclaim(candidate)
                return

    def on_who_reply(self, msg: message.Message) -> None:
        channel = self.fold(msg.params[1])
        if channel in self.members:
            user, host, nick = msg.params[2], msg.params[3], msg.params[5]
            self.members[channel][self.fold(nick)] = f"{nick}!{user}@{host}"

    def on_whox_reply(self, msg: message.Message) -> None:
        if len(msg.params) < 7 or msg.params[1] != WHOX_TOKEN:
            return
        channel = self.fold(msg.params[2])
        if channel in self.members:
            user, host, nick, account = msg.params[3:7]
            folded = self.fold(nick)
            self.members[channel][folded] = f"{nick}!{user}@{host}"
            self._set_account(folded, account, WHOX_LOGGED_OUT)

    def on_end_of_who(self, msg: message.Message) -> None:
        channel = self.fold(msg.params[1])
        if channel in self.members:
            self.listed.add(channel)
            self.members_changed(channel, self.members[channel])

    def _set_account(self, folded_nick: str, account: str, logged_out: str) -> None:
        if account and account != logged_out:
            self.accounts[folded_nick] = account
        else:
            self.accounts.pop(folded_nick, None)

    def _account_of(self, msg: message.Message) -> str:
        if "account-tag" in self.enabled_caps:
            return msg.account
        return self.accounts.get(self.fold(msg.nick), "")

    def _account_attrs(self, account: str) -> dict:
        return {"account": account} if account else {}

    def on_join(self, msg: message.Message) -> None:
        channel = self.fold(msg.params[0])
        folded_nick = self.fold(msg.nick)
        if len(msg.params) >= 2:
            self._set_account(folded_nick, msg.params[1], "*")
            account = self.accounts.get(folded_nick, "")
        else:
            account = self._account_of(msg)
        if self.is_me(msg.nick):
            self.channels[channel] = msg.params[0]
            self.members[channel] = {}
            self.listed.discard(channel)
            self.send("WHO", msg.params[0], *self._who_fields())
        elif channel in self.members:
            self.members[channel][folded_nick] = msg.prefix
            self.members_changed(channel, self.members[channel])
        self.channel_event(channel, "JOIN", msg.prefix, **self._account_attrs(account))

    def _who_fields(self) -> tuple[str, ...]:
        return (f"{WHOX_FIELDS},{WHOX_TOKEN}",) if self.whox else ()

    def on_part(self, msg: message.Message) -> None:
        channel = self.fold(msg.params[0])
        account = self._account_of(msg)
        self.channel_event(
            channel,
            "PART",
            msg.prefix,
            **text_of(msg.params, 1),
            **self._account_attrs(account),
        )
        self.drop_member(channel, msg.nick)

    def on_kick(self, msg: message.Message) -> None:
        channel = self.fold(msg.params[0])
        victim = msg.params[1]
        account = self._account_of(msg)
        self.channel_event(
            channel,
            "KICK",
            msg.prefix,
            target=victim,
            **text_of(msg.params, 2),
            **self._account_attrs(account),
        )
        self.drop_member(channel, victim)

    def on_quit(self, msg: message.Message) -> None:
        nick = self.fold(msg.nick)
        account = self._account_of(msg)
        for channel in self.channels_of(nick):
            self.channel_event(
                channel,
                "QUIT",
                msg.prefix,
                **text_of(msg.params, 0),
                **self._account_attrs(account),
            )
            self.drop_member(channel, msg.nick)
        self._reclaim_if_preferred(nick)

    def on_nick(self, msg: message.Message) -> None:
        old, new = self.fold(msg.nick), msg.params[0]
        renamed_me = self.is_me(msg.nick)
        account = self._account_of(msg)
        if old in self.accounts:
            self.accounts[self.fold(new)] = self.accounts.pop(old)
        for channel in self.channels_of(old):
            self.channel_event(
                channel,
                "NICK",
                msg.prefix,
                new_nick=new,
                **self._account_attrs(account),
            )
            members = self.members[channel]
            members.pop(old)
            members[self.fold(new)] = new + msg.prefix[len(msg.nick) :]
            self.members_changed(channel, members)
        if renamed_me:
            self.nick = new
            self.nick_changed(self.nick)
        else:
            self._reclaim_if_preferred(old)

    def on_account(self, msg: message.Message) -> None:
        if not msg.params:
            return
        folded = self.fold(msg.nick)
        self._set_account(folded, msg.params[0], "*")
        for channel in self.channels_of(folded):
            self.account_changed(channel)

    def on_invite(self, msg: message.Message) -> None:
        if self.is_me(msg.params[0]):
            self.invited(self.fold(msg.params[1]), msg.prefix, self._account_of(msg))

    def on_topic(self, msg: message.Message) -> None:
        channel = self.fold(msg.params[0])
        if channel in self.channels:
            account = self._account_of(msg)
            self.channel_event(
                channel,
                "TOPIC",
                msg.prefix,
                **text_of(msg.params, 1),
                **self._account_attrs(account),
            )

    def on_privmsg(self, msg: message.Message) -> None:
        if not msg.has_host or len(msg.params) < 2:
            return
        target, text = msg.params[:2]
        kind = PRIVMSG
        payload = message.ctcp(text)
        if payload:
            command, argument = payload
            if command != ACTION:
                self.handle_ctcp(msg, target, command, argument)
                return
            kind, text = ACTION, argument
        account = self._account_of(msg)
        if self.is_channel(target):
            channel = self.fold(target)
            if channel in self.channels:
                self.channel_event(
                    channel,
                    kind,
                    msg.prefix,
                    text=text,
                    **self._account_attrs(account),
                )
        elif self.is_me(target):
            self.private_event(
                self.fold(msg.nick),
                kind,
                msg.prefix,
                text=text,
                **self._account_attrs(account),
            )

    def handle_ctcp(
        self, msg: message.Message, target: str, command: str, argument: str
    ) -> None:
        """Answers a private VERSION, CLIENTINFO or PING; every request is reported."""
        name = name_of(command)
        answer = self.ctcp.reply(name, argument) if self.is_me(target) else None
        if answer is not None:
            self.send("NOTICE", msg.nick, f"\x01{answer}\x01")
        self.ctcp_request(msg.prefix, target, name, answer is not None)

    def is_me(self, nick: str) -> bool:
        return self.fold(nick) == self.fold(self.nick)

    def channels_of(self, folded_nick: str) -> list[str]:
        return [c for c, members in self.members.items() if folded_nick in members]

    def drop_member(self, channel: str, nick: str) -> None:
        if self.is_me(nick):
            self.channels.pop(channel, None)
            self.listed.discard(channel)
            for member in self.members.pop(channel, {}):
                if not self.channels_of(member):
                    self.accounts.pop(member, None)
            return
        folded = self.fold(nick)
        members = self.members.get(channel)
        if members is not None and members.pop(folded, None):
            self.members_changed(channel, members)
        if not self.channels_of(folded):
            self.accounts.pop(folded, None)

    def _preferred_nicks(self) -> list[str]:
        current = self.fold(self.nick)
        seen: set[str] = set()
        preferred: list[str] = []
        for raw in self.nicks:
            candidate = raw if self.nicklen is None else raw[: self.nicklen]
            folded = self.fold(candidate)
            if folded == current:
                break
            if folded not in seen:
                seen.add(folded)
                preferred.append(candidate)
        return preferred

    def _reclaim_if_preferred(self, freed_folded: str) -> None:
        for candidate in self._preferred_nicks():
            if self.fold(candidate) == freed_folded:
                self.reclaim(candidate)
                return

    def reclaim(self, nick: str | None = None) -> None:
        target = self.nicks[0] if nick is None else nick
        if self.registered and not self.is_me(target):
            self.send("NICK", target)

    async def check_nick(self) -> None:
        wanted = self._preferred_nicks()
        if wanted:
            self.send("ISON", *wanted)
            await self.flush()


def text_of(params: tuple[str, ...], index: int) -> dict:
    return {"text": params[index]} if len(params) > index else {}
