"""Channels: joined state and chattiness, plus each pk's event history and members."""

import uuid
from collections.abc import Callable, Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from camosur.brain.config import DEFAULT_CHATTINESS
from camosur.brain.store.base import Base
from camosur.brain.store.common import strip
from camosur.brain.transport import fold as casefold
from camosur.shared.keys import (
    CHAN_PREFIX,
    CTCP_PREFIX,
    EVENT_PREFIX,
    OPENER_PREFIX,
    ROOM_NOTE_SK,
    chan_pk,
    channel_id,
    channel_seen_sk,
    net_pk,
    opener_sk,
)

RECENT_EVENTS = 50


class Channels(Base):
    def conversation_events(self) -> list[dict]:
        return self.db.conversation_events()

    def delete_channel_seen(self, pk: str, nick: str) -> None:
        self.db.delete(pk, channel_seen_sk(casefold(nick)))

    def first_lines(self, pk: str) -> dict[str, str]:
        return self.db.first_lines(pk)

    def chat_lines(self, pk: str) -> list[dict]:
        return self.db.chat_lines(pk, self.clock())

    def recent_events(
        self, pk: str, since_iso: str, limit: int = RECENT_EVENTS
    ) -> list[dict]:
        """The newest `limit` events at or after `since_iso`, oldest first."""
        newest = self.db.between(
            pk,
            f"{EVENT_PREFIX}{since_iso}",
            f"{EVENT_PREFIX}~",
            newest=True,
            limit=limit,
        )
        return newest[::-1]

    def ctcp_commands(self, since_iso: str, networks: Iterable[str] = ()) -> list[str]:
        """The command of each CTCP request at or after `since_iso`."""
        return [
            item.get("command", "?")
            for network in networks
            for item in self.db.between(
                net_pk(network),
                f"{CTCP_PREFIX}{since_iso}",
                f"{CTCP_PREFIX}~",
            )
        ]

    def members(self, pk: str) -> dict[str, str]:
        item = self.db.get(pk, "MEMBERS")
        return dict(item["members"]) if item else {}

    def joined_items(self, networks: Iterable[str]) -> list[dict]:
        """META items of the joined channels on `networks`, the configured ones."""
        return [
            item
            for item in self.channel_items()
            if item.get("joined") and item["network"] in networks
        ]

    def channels(
        self,
        networks: Iterable[str],
        default_for: Callable[[str], int] | None = None,
    ) -> dict[str, dict]:
        """Joined channels on `networks` by case-folded channel id, each with its `network`, `name` and `chattiness`."""
        return {
            channel_id(item["network"], casefold(item["name"])): {
                "network": item["network"],
                "name": item["name"],
                "chattiness": (
                    int(item["chattiness"])
                    if "chattiness" in item
                    else (
                        default_for(item["network"])
                        if default_for is not None
                        else DEFAULT_CHATTINESS
                    )
                ),
            }
            for item in self.joined_items(networks)
        }

    def channel_pks(self, networks: Iterable[str]) -> list[str]:
        """The event pk of every joined channel on `networks`."""
        return [
            chan_pk(channel["network"], casefold(channel["name"]))
            for channel in self.channels(networks).values()
        ]

    def channel_meta(self, pk: str) -> dict:
        """The channel META item for `pk`, or empty dict when missing."""
        return self.db.get(pk, "META") or {}

    def channel_zone(self, pk: str, default: ZoneInfo) -> ZoneInfo:
        """Per-channel timezone from META, falling back to `default`."""
        tz_name = self.channel_meta(pk).get("timezone")
        if not tz_name:
            return default
        try:
            return ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError, KeyError):
            return default

    def channel_seen(self, pk: str, nick: str) -> dict:
        """Per-channel last-seen record for `nick`, or empty dict when missing."""
        return strip(self.db.get(pk, channel_seen_sk(casefold(nick))))

    def put_channel_seen(self, pk: str, nick: str, record: dict) -> None:
        """Stores a per-channel last-seen record without TTL."""
        self.db.put(pk, channel_seen_sk(casefold(nick)), record)

    def channel_items(self) -> list[dict]:
        """Every channel META item, joined or not."""
        return self.db.with_pk_prefix(CHAN_PREFIX, "META")

    def put_channel(
        self,
        network: str,
        name: str,
        fields: dict,
        remove: tuple[str, ...] = (),
    ) -> None:
        """Sets each field in place and drops `remove` keys, creating the item when missing."""
        self.db.update(
            chan_pk(network, casefold(name)),
            "META",
            {**fields, "network": network, "name": name},
            remove=remove,
        )

    def recent_openers(self, pk: str, since_iso: str, limit: int = 10) -> list[dict]:
        """The newest `limit` sent openers at or after `since_iso`, oldest first."""
        newest = self.db.between(
            pk,
            f"{OPENER_PREFIX}{since_iso}",
            f"{OPENER_PREFIX}~",
            newest=True,
            limit=limit,
        )
        return newest[::-1]

    def put_opener(
        self,
        pk: str,
        epoch: float,
        text: str,
        seeds: tuple[str, ...] = (),
        expires: int | None = None,
    ) -> None:
        item: dict = {"text": text, "seeds": list(seeds)}
        if expires is not None:
            item["expires"] = expires
        self.db.put(pk, opener_sk(epoch, uuid.uuid4().hex[:8]), item)

    def room_note(self, pk: str) -> str:
        item = self.db.get(pk, ROOM_NOTE_SK)
        return str(item.get("text", "")) if item else ""

    def put_room_note(self, pk: str, text: str, day: str) -> None:
        if text:
            self.db.put(pk, ROOM_NOTE_SK, {"text": text, "date": day})
        else:
            self.db.delete(pk, ROOM_NOTE_SK)
