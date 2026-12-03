"""Atomic, idempotent migration from global SELF/STATE & legacy keys to scoped keys."""

import time
from dataclasses import dataclass

from camosur.irc import casefold
from shared.keys import (
    BUDGET_KEY,
    CHANNEL,
    CTCP,
    CTCP_PREFIX,
    EVENT_PREFIX,
    LEGACY_SEEN,
    LOCK_PREFIX,
    PERSON_PREFIX,
    RUNTIME_KEY,
    SELF,
    STATE_KEY,
    chan_pk,
    net_pk,
    priv_pk,
    seen_sk,
    split_id,
    split_pk,
)
from shared.sqlite import Db

PAGES_TTL_SECONDS = 86400
RUNTIME_FIELDS = ("served", "reflected_night", "claim_hash", "owner_handle")
BUDGET_FIELDS = ("hard_until", "signed_off")
PRESENCE_FIELDS = ("here", "until", "window_end", "rested_until", "since")
PK_MAP_FIELDS = (
    "answered",
    "opened",
    "caught_up",
    "signoff_pending",
    "rhythm",
    "reflected",
)


@dataclass(frozen=True)
class MigrationReport:
    state_split: int = 0
    channels_moved: int = 0
    locks_moved: int = 0
    ctcp_moved: int = 0
    seen_moved: int = 0

    @property
    def total(self) -> int:
        return (
            self.state_split
            + self.channels_moved
            + self.locks_moved
            + self.ctcp_moved
            + self.seen_moved
        )


def _strip(item: dict) -> dict:
    return {k: v for k, v in item.items() if k not in ("pk", "sk")}


def _discover_networks(
    db: Db,
    networks: tuple[str, ...],
    default_network: str,
    state: dict | None,
    channel_items: list[dict],
) -> tuple[str, ...]:
    found: set[str] = {default_network, *networks}
    for item in channel_items:
        net = item.get("network") or split_id(item["sk"])[0]
        if net:
            found.add(net)
    if state:
        for key in ("owner_masks", "owner_accounts"):
            val = state.get(key)
            if isinstance(val, dict):
                found.update(k for k in val if k)
        for field in PK_MAP_FIELDS:
            mapping = state.get(field)
            if isinstance(mapping, dict):
                for pk in mapping:
                    net, _ = split_pk(pk)
                    if net:
                        found.add(net)
    return tuple(sorted(found))


def _migrate_state(
    db: Db,
    state_item: dict,
    all_networks: tuple[str, ...],
    default_network: str,
    now: int,
    dry_run: bool,
) -> int:
    state = _strip(state_item)
    runtime = {k: state[k] for k in RUNTIME_FIELDS if k in state}
    budget = {k: state[k] for k in BUDGET_FIELDS if k in state}
    presence = {k: state[k] for k in PRESENCE_FIELDS if k in state}
    pk_states: dict[str, dict] = {}
    for field in PK_MAP_FIELDS:
        mapping = state.get(field)
        if isinstance(mapping, dict):
            for pk, value in mapping.items():
                pk_states.setdefault(pk, {})[field] = value

    raw_masks = state.get("owner_masks")
    raw_accounts = state.get("owner_accounts")
    auth_by_net: dict[str, dict] = {}
    if isinstance(raw_masks, dict):
        for net, masks in raw_masks.items():
            auth_by_net.setdefault(net, {})["owner_masks"] = list(masks or ())
    elif isinstance(raw_masks, list) and raw_masks:
        auth_by_net.setdefault(default_network, {})["owner_masks"] = list(raw_masks)
    if isinstance(raw_accounts, dict):
        for net, accts in raw_accounts.items():
            auth_by_net.setdefault(net, {})["owner_accounts"] = list(accts or ())

    raw_pages = state.get("pages")
    pages_by_pk: dict[str, list] = {}
    if isinstance(raw_pages, dict):
        for sender, lines in raw_pages.items():
            if lines:
                pages_by_pk[priv_pk(default_network, casefold(sender))] = list(lines)

    if not dry_run:
        if runtime:
            db.update(*RUNTIME_KEY, runtime)
        if budget:
            db.update(*BUDGET_KEY, budget)
        if presence:
            for net in all_networks:
                db.update(net_pk(net), "PRESENCE", presence)
        for net, fields in auth_by_net.items():
            if fields:
                db.update(net_pk(net), "AUTH", fields)
        for pk, fields in pk_states.items():
            if fields:
                db.update(pk, "STATE", fields)
        for pk, lines in pages_by_pk.items():
            db.put(pk, "PAGES", {"lines": lines, "expires": now + PAGES_TTL_SECONDS})
        db.delete(*STATE_KEY)
    return 1


def _migrate_channels(db: Db, items: list[dict], dry_run: bool) -> int:
    if not dry_run:
        for item in items:
            net = item.get("network") or split_id(item["sk"])[0]
            name = item.get("name") or split_id(item["sk"])[1]
            pk = chan_pk(net, casefold(name))
            fields = {**_strip(item), "network": net, "name": name}
            db.update(pk, "META", fields)
            db.delete(CHANNEL, item["sk"])
    return len(items)


def _migrate_locks(db: Db, items: list[dict], dry_run: bool) -> int:
    if not dry_run:
        for item in items:
            target_pk = item["sk"].removeprefix(LOCK_PREFIX)
            db.put(target_pk, "LOCK", _strip(item))
            db.delete(SELF, item["sk"])
    return len(items)


def _migrate_ctcp(
    db: Db, items: list[dict], default_network: str, dry_run: bool
) -> int:
    if not dry_run:
        for item in items:
            net = item.get("network") or default_network
            new_sk = CTCP_PREFIX + item["sk"].removeprefix(EVENT_PREFIX)
            db.put(net_pk(net), new_sk, _strip(item))
            db.delete(CTCP, item["sk"])
    return len(items)


def _migrate_seen(
    db: Db, items: list[dict], default_network: str, dry_run: bool
) -> int:
    if not dry_run:
        for item in items:
            channel = item.get("channel", "")
            net = split_pk(channel)[0] if channel else ""
            net = net or default_network
            db.put(item["pk"], seen_sk(net), _strip(item))
            db.delete(item["pk"], LEGACY_SEEN)
    return len(items)


def migrate(
    db: Db,
    networks: tuple[str, ...] = (),
    default_network: str = "efnet",
    dry_run: bool = False,
) -> MigrationReport:
    """Migrates legacy SQLite items to scoped keys in one atomic transaction."""
    with db.transaction():
        state_item = db.get(*STATE_KEY)
        channel_items = db.between(CHANNEL)
        lock_items = db.prefixed(SELF, LOCK_PREFIX)
        ctcp_items = db.between(CTCP)
        seen_items = db.with_pk_prefix(PERSON_PREFIX, LEGACY_SEEN)

        if not (state_item or channel_items or lock_items or ctcp_items or seen_items):
            return MigrationReport()

        all_networks = _discover_networks(
            db, networks, default_network, state_item, channel_items
        )
        now = int(time.time())
        state_split = (
            _migrate_state(db, state_item, all_networks, default_network, now, dry_run)
            if state_item
            else 0
        )
        channels_moved = (
            _migrate_channels(db, channel_items, dry_run) if channel_items else 0
        )
        locks_moved = _migrate_locks(db, lock_items, dry_run) if lock_items else 0
        ctcp_moved = (
            _migrate_ctcp(db, ctcp_items, default_network, dry_run) if ctcp_items else 0
        )
        seen_moved = (
            _migrate_seen(db, seen_items, default_network, dry_run) if seen_items else 0
        )
        return MigrationReport(
            state_split=state_split,
            channels_moved=channels_moved,
            locks_moved=locks_moved,
            ctcp_moved=ctcp_moved,
            seen_moved=seen_moved,
        )
