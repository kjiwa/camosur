"""One IRC connection as the relay's app half: events out, outbox in."""

import asyncio
import contextlib
import logging
import re

from camosur import irc
from camosur.irc import message, nick_of
from camosur.relay.botlist import BotlistAnswerer, trigger_of
from camosur.relay.config import NetworkConfig, ident_username
from camosur.relay.store import STORE_ERRORS
from camosur.shared.events import ACT, NOTICE, OUTBOX_KINDS, SAY
from camosur.shared.keys import chan_pk, priv_pk

MAX_CHUNKS = 4
TARGET = re.compile(r"[^\s,:\x00-\x1f\x7f]{1,64}")
KIND_OF = {"PRIVMSG": SAY, "ACTION": ACT}
VERB_OF = {SAY: "PRIVMSG", ACT: "ACTION", NOTICE: "NOTICE"}
# With these and WHOX the session knows every member's account, and an inviter's.
ACCOUNT_CAPS = frozenset({"extended-join", "account-notify", "account-tag"})

LOG = logging.getLogger("relay")


class Session(irc.Client):
    """Maps IRC events to stored events and drains the outbox onto the wire."""

    def __init__(self, relay, network: NetworkConfig, reader, writer):
        super().__init__(
            reader,
            writer,
            identity=irc.Identity(
                nicks=network.nicks,
                username=ident_username(network),
                realname=network.realname,
                version=f"camosur {relay.config.version}",
                sasl=network.sasl_credentials(relay.env),
            ),
            timing=relay.link,
            stop=relay.stop,
        )
        self.relay = relay
        self.network = network
        self.wake_reconcile = asyncio.Event()
        self.owner_accounts = {message.casefold(a) for a in network.owner_accounts}
        self.unaccompanied: set[str] = set()
        self.ctcp_store_limiter = irc.RateLimiter(
            relay.timing.ctcp_store_burst, relay.timing.ctcp_store_interval
        )
        self.botlist = (
            BotlistAnswerer(
                network.maintainer,
                network.description,
                network.botlist_commands or (),
                relay.timing.botlist_interval,
            )
            if network.botlist
            else None
        )

    async def run(self) -> None:
        local_port: int | None = None
        if self.network.ident:
            local_port = self.relay.ident.register_link(
                self.writer.get_extra_info("sockname"),
                self.writer.get_extra_info("peername"),
                ident_username(self.network),
            )
        timing = self.relay.timing
        try:
            await super().run(
                self.reconcile_loop(), self.periodic(timing.outbox, self.send_outbox)
            )
        finally:
            self.relay.set_connected(self.network.name, False)
            if local_port is not None:
                self.relay.ident.unregister_link(local_port)

    def on_welcome(self, msg: message.Message) -> None:
        super().on_welcome(msg)
        self.relay.set_connected(self.network.name, True)
        self.relay.emit_link(self.network.name, True)
        self.report_waiting()

    def nick_changed(self, nick: str) -> None:
        self.relay.emit_nick(self.network.name, nick)

    def ready(self) -> None:
        missing = sorted(ACCOUNT_CAPS - self.enabled_caps) + ["WHOX"] * (not self.whox)
        if self.network.supervised and missing:
            LOG.warning(
                "supervision cannot see every account network=%s missing=%s",
                self.network.name,
                ",".join(missing),
            )
        self.wake_reconcile.set()

    def channel_event(self, channel, kind, prefix, **attrs) -> None:
        if kind == "PRIVMSG" and self.botlist is not None:
            trigger = trigger_of(str(attrs.get("text", "")))
            if trigger is not None:
                answer = self.botlist.reply(trigger)
                if answer is not None:
                    self.send("NOTICE", nick_of(prefix), answer)
                LOG.info(
                    "botlist command=%s replied=%s network=%s",
                    trigger,
                    answer is not None,
                    self.network.name,
                )
                return
        self.relay.emit(
            self.chan_key(channel), KIND_OF.get(kind, kind), prefix, **attrs
        )

    def private_event(self, nick, kind, prefix, **attrs) -> None:
        self.relay.emit(self.priv_key(nick), KIND_OF.get(kind, kind), prefix, **attrs)

    def members_changed(self, channel, members) -> None:
        self.relay.emit_members(self.chan_key(channel), members)
        self.supervise(channel)

    def account_changed(self, channel) -> None:
        self.supervise(channel)

    def supervise(self, channel: str) -> None:
        """Leaves a channel of a supervised network once no owner is in it."""
        if (
            not self.network.supervised
            or channel not in self.listed
            or channel in self.unaccompanied
            or self.accompanied(channel)
        ):
            return
        self.unaccompanied.add(channel)
        self.send("PART", self.channels[channel])
        self.report_waiting()
        self.log_supervision("part", channel)

    def accompanied(self, channel: str) -> bool:
        return any(
            self.is_owner_account(self.accounts.get(nick, ""))
            for nick in self.members[channel]
            if not self.is_me(nick)
        )

    def is_owner_account(self, account: str) -> bool:
        return bool(account) and message.casefold(account) in self.owner_accounts

    def log_supervision(self, action: str, channel: str) -> None:
        LOG.info(
            "supervision action=%s channel=%s network=%s",
            action,
            channel,
            self.network.name,
        )

    def invited(self, channel, prefix, account) -> None:
        if channel in self.unaccompanied and self.is_owner_account(account):
            self.unaccompanied.discard(channel)
            self.report_waiting()
            self.log_supervision("join", channel)
            self.wake_reconcile.set()

    def report_waiting(self) -> None:
        self.relay.emit_waiting(self.network.name, sorted(self.unaccompanied))

    def ctcp_request(self, prefix, target, command, replied) -> None:
        """Records requests up to a per-minute cap."""
        stored = self.ctcp_store_limiter.try_acquire()
        LOG.info(
            "ctcp command=%s replied=%s stored=%s network=%s",
            command,
            replied,
            stored,
            self.network.name,
        )
        if stored:
            self.relay.emit_ctcp(
                self.network.name, prefix, command=command, target=target
            )

    async def reconcile_loop(self) -> None:
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    self.wake_reconcile.wait(), self.relay.timing.reconcile
                )
            self.wake_reconcile.clear()
            if self.is_ready:
                await self.reconcile()

    async def reconcile(self) -> None:
        try:
            wanted = await self.relay.call(
                self.relay.store.joined_channels, self.network.name
            )
        except STORE_ERRORS:
            LOG.warning("channel list read failed")
            return
        if self.botlist is not None and self.network.botlist_commands is None:
            try:
                self.botlist.commands = await self.relay.call(self.relay.store.commands)
            except STORE_ERRORS:
                LOG.warning("botlist commands read failed")
        wanted_by_key = {self.fold(name): name for name in wanted}
        if not self.unaccompanied <= wanted_by_key.keys():
            self.unaccompanied &= wanted_by_key.keys()
            self.report_waiting()
        for key, name in wanted_by_key.items():
            if key not in self.channels and key not in self.unaccompanied:
                self.send("JOIN", name)
        for key, name in list(self.channels.items()):
            if key not in wanted_by_key:
                self.send("PART", name)
        await self.flush()

    async def send_outbox(self) -> None:
        try:
            items = await self.relay.call(
                self.relay.store.due_outbox, self.network.name
            )
            for item in items:
                if await self.relay.call(self.relay.store.claim, item):
                    await self.deliver(item)
        except STORE_ERRORS:
            LOG.warning("outbox poll failed")

    async def deliver(self, item: dict) -> None:
        kind = str(item.get("kind", SAY))
        target = str(item.get("target", ""))
        chunks = message.split(message.clean(str(item.get("text", ""))))
        if kind not in OUTBOX_KINDS or not TARGET.fullmatch(target) or not chunks:
            LOG.warning("dropped malformed outbox item")
            return
        if self.is_channel(target) and self.fold(target) not in self.channels:
            LOG.warning(
                "dropped outbox line for unjoined channel=%s network=%s",
                target,
                self.network.name,
            )
            return
        pk = self.outbound_pk(target)
        if len(chunks) > MAX_CHUNKS:
            LOG.warning("outbox text truncated from %d chunks", len(chunks))
        activity = item.get("activity")
        attrs = {"activity": activity} if activity else {}
        if reply_to := item.get("reply_to"):
            attrs["reply_to"] = reply_to
        if item.get("opener"):
            attrs["opener"] = True
        for chunk in chunks[:MAX_CHUNKS]:
            await self.send_text(target, VERB_OF[kind], chunk)
            self.relay.emit(pk, kind, self.nick, text=chunk, self_line=True, **attrs)

    def outbound_pk(self, target: str) -> str:
        folded = self.fold(target)
        return (
            self.chan_key(folded) if self.is_channel(target) else self.priv_key(folded)
        )

    def chan_key(self, folded: str) -> str:
        return chan_pk(self.network.name, folded)

    def priv_key(self, folded: str) -> str:
        return priv_pk(self.network.name, folded)
