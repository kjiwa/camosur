"""SQLite access for the relay: events, members, channels, outbox."""

import sqlite3
import time
from collections.abc import Callable

from camosur.irc import CLOSED
from camosur.shared.keys import (
    CHAN_PREFIX,
    COMMANDS_KEY,
    EVENT_TTL_SECONDS,
    LINK_SK,
    NICK_SK,
    OUTBOX,
    WAITING_SK,
    ctcp_sk,
    event_expiry,
    event_sk,
    iso,
    net_pk,
    outbox_due_bound,
)
from camosur.shared.sqlite import Db

OUTBOX_BATCH = 25

STORE_ERRORS = (sqlite3.Error,)


class Store:
    def __init__(self, db: Db, clock: Callable[[], float] = time.time):
        self.db = db
        self.clock = clock

    def put_event(self, pk: str, epoch: float, seq: int, event: dict) -> None:
        self.db.put(
            pk,
            event_sk(epoch, seq),
            {**event_expiry(pk, event["kind"], epoch), **event},
        )

    def put_ctcp(self, network: str, epoch: float, seq: int, event: dict) -> None:
        self.db.put(
            net_pk(network),
            ctcp_sk(epoch, seq),
            {"expires": int(epoch) + EVENT_TTL_SECONDS, **event},
        )

    def put_members(self, pk: str, members: dict[str, str]) -> None:
        self.db.put(pk, "MEMBERS", {"members": members})

    def put_nick(self, network: str, nick: str) -> None:
        self.db.put(net_pk(network), NICK_SK, {"nick": nick})

    def put_link(self, network: str, connected: bool, error: str, epoch: float) -> None:
        """A silent close keeps the stored reason and time: a G-line is followed by bare EOFs."""
        pk = net_pk(network)
        stored = self.db.get(pk, LINK_SK) or {}
        if (
            not connected
            and error == CLOSED
            and stored.get("connected") is False
            and stored.get("error")
        ):
            return
        self.db.put(
            pk,
            LINK_SK,
            {"connected": connected, "since": iso(epoch), "error": error},
        )

    def put_waiting(self, network: str, channels: list[str]) -> None:
        """The folded channels the relay left until an owner is in them."""
        self.db.put(net_pk(network), WAITING_SK, {"channels": channels})

    def commands(self) -> tuple[str, ...]:
        """Public activity command triggers published by the brain."""
        item = self.db.get(*COMMANDS_KEY)
        if not item:
            return ()
        return tuple(str(cmd) for cmd in item.get("commands", ()))

    def joined_channels(self, network: str) -> list[str]:
        """The names of the channels to be in on `network`."""
        return [
            item["name"]
            for item in self.db.with_pk_prefix(f"{CHAN_PREFIX}{network}#", "META")
            if item.get("joined") is True
        ]

    def due_outbox(self, network: str | None = None) -> list[dict]:
        """Items whose not_before has passed; a sk is `<iso not_before>#<id>`."""
        items = self.db.between(OUTBOX, high=outbox_due_bound(self.clock()))
        if network is not None:
            items = [i for i in items if i.get("network") == network]
        return items[:OUTBOX_BATCH]

    def claim(self, item: dict) -> bool:
        """Deletes the item; only one caller wins, so a line is never sent twice."""
        return self.db.delete(OUTBOX, item["sk"])
