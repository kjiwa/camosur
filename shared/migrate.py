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


@dataclass(frozen=True)
class _SplitState:
    """The legacy global state, sorted by the key each part moves to."""

    runtime: dict
    budget: dict
    presence: dict
    auth_by_net: dict[str, dict]
    states_by_pk: dict[str, dict]
    pages_by_pk: dict[str, list]


def _pick(state: dict, fields: tuple[str, ...]) -> dict:
    return {k: state[k] for k in fields if k in state}


def _auth_by_net(state: dict, default_network: str) -> dict[str, dict]:
    """Owner masks and accounts per network; a bare list of masks is the default's."""
    raw_masks = state.get("owner_masks")
    if isinstance(raw_masks, list) and raw_masks:
        raw_masks = {default_network: raw_masks}
    auth: dict[str, dict] = {}
    for key, raw in (
        ("owner_masks", raw_masks),
        ("owner_accounts", state.get("owner_accounts")),
    ):
        if isinstance(raw, dict):
            for net, values in raw.items():
                auth.setdefault(net, {})[key] = list(values or ())
    return auth


def _states_by_pk(state: dict) -> dict[str, dict]:
    states: dict[str, dict] = {}
    for field in PK_MAP_FIELDS:
        mapping = state.get(field)
        if isinstance(mapping, dict):
            for pk, value in mapping.items():
                states.setdefault(pk, {})[field] = value
    return states


def _pages_by_pk(state: dict, default_network: str) -> dict[str, list]:
    raw_pages = state.get("pages")
    if not isinstance(raw_pages, dict):
        return {}
    return {
        priv_pk(default_network, casefold(sender)): list(lines)
        for sender, lines in raw_pages.items()
        if lines
    }


def _split_state(state: dict, default_network: str) -> _SplitState:
    return _SplitState(
        runtime=_pick(state, RUNTIME_FIELDS),
        budget=_pick(state, BUDGET_FIELDS),
        presence=_pick(state, PRESENCE_FIELDS),
        auth_by_net=_auth_by_net(state, default_network),
        states_by_pk=_states_by_pk(state),
        pages_by_pk=_pages_by_pk(state, default_network),
    )


def _write_shared(db: Db, split: _SplitState, all_networks: tuple[str, ...]) -> None:
    """The parts that were one value for every channel."""
    if split.runtime:
        db.update(*RUNTIME_KEY, split.runtime)
    if split.budget:
        db.update(*BUDGET_KEY, split.budget)
    if split.presence:
        for net in all_networks:
            db.update(net_pk(net), "PRESENCE", split.presence)


def _write_scoped(db: Db, split: _SplitState, now: int) -> None:
    """The parts that were already maps by network or conversation."""
    for net, fields in split.auth_by_net.items():
        if fields:
            db.update(net_pk(net), "AUTH", fields)
    for pk, fields in split.states_by_pk.items():
        if fields:
            db.update(pk, "STATE", fields)
    for pk, lines in split.pages_by_pk.items():
        db.put(pk, "PAGES", {"lines": lines, "expires": now + PAGES_TTL_SECONDS})


def _migrate_state(
    db: Db,
    state_item: dict,
    all_networks: tuple[str, ...],
    default_network: str,
    now: int,
    dry_run: bool,
) -> int:
    split = _split_state(_strip(state_item), default_network)
    if not dry_run:
        _write_shared(db, split, all_networks)
        _write_scoped(db, split, now)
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
