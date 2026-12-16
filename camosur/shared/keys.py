"""Sort-key formats the relay writes and the brain reads."""

import re
from datetime import UTC, datetime

from camosur.shared.events import ACT, SAY

EVENT_PREFIX = "EV#"
EVENT_END = "EV$"  # the first sort key past every EV# key
TURN_PREFIX = "TURN#"
DROPPED_PREFIX = "DROPPED#"
EVENT_TTL_SECONDS = 30 * 86400
CHAN_PREFIX = "CHAN#"
PRIV_PREFIX = "PRIV#"
NET_PREFIX = "NET#"
PERSON_PREFIX = "PERSON#"
GUEST_PREFIX = "GUEST#"
CTCP_PREFIX = "CTCP#"
OPENER_PREFIX = "OPENER#"
SEEN_PREFIX = "SEEN#"
NICK_SK = "NICK"
LINK_SK = "LINK"
WAITING_SK = "WAITING"

SELF = "SELF"
OUTBOX = "OUTBOX"
MASK = "MASK"
ROOM_NOTE_SK = "ROOM_NOTE"

RUNTIME_KEY = (SELF, "RUNTIME")
BUDGET_KEY = (SELF, "BUDGET")
SCHEDULE_KEY = (SELF, "SCHEDULE")
COMMANDS_KEY = (SELF, "COMMANDS")
PAGE_KEY = (SELF, "PAGE_KEY")


NETWORK = re.compile(r"[a-z0-9-]+")


def check_network(network: str) -> str:
    if not NETWORK.fullmatch(network):
        raise ValueError(f"network {network!r} must match [a-z0-9-]+")
    return network


def channel_id(network: str, name: str) -> str:
    """`<network>#<name>`; a name may itself contain #, so split on the first."""
    return f"{check_network(network)}#{name}"


def split_id(value: str) -> tuple[str, str]:
    network, _, name = value.partition("#")
    return network, name


def chan_pk(network: str, folded: str) -> str:
    return f"{CHAN_PREFIX}{channel_id(network, folded)}"


def priv_pk(network: str, folded: str) -> str:
    return f"{PRIV_PREFIX}{channel_id(network, folded)}"


def net_pk(network: str) -> str:
    return f"{NET_PREFIX}{check_network(network)}"


def split_pk(pk: str) -> tuple[str, str]:
    """The network and the folded channel or nick of a CHAN# or PRIV# pk."""
    return split_id(pk.removeprefix(CHAN_PREFIX).removeprefix(PRIV_PREFIX))


def guest_pk(userhost: str) -> str:
    return f"{GUEST_PREFIX}{userhost}"


def person_pk(handle: str) -> str:
    """A guest handle is already a pk; a known person lives under PERSON#."""
    return handle if handle.startswith(GUEST_PREFIX) else f"{PERSON_PREFIX}{handle}"


def iso(epoch: float) -> str:
    """UTC timestamp that sorts as time: 2026-11-20T16:00:00.123Z."""
    moment = datetime.fromtimestamp(epoch, UTC)
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{moment.microsecond // 1000:03d}Z"


def event_sk(epoch: float, seq: int) -> str:
    return f"{EVENT_PREFIX}{iso(epoch)}#{seq:06d}"


def event_expiry(pk: str, kind: str, epoch: float) -> dict[str, int]:
    """The `expires` field of an event: none for a line said in a channel, which is kept."""
    if pk.startswith(CHAN_PREFIX) and kind in (SAY, ACT):
        return {}
    return {"expires": int(epoch) + EVENT_TTL_SECONDS}


def ctcp_sk(epoch: float, seq: int) -> str:
    return f"{CTCP_PREFIX}{iso(epoch)}#{seq:06d}"


def opener_sk(epoch: float, item_id: str) -> str:
    return f"{OPENER_PREFIX}{iso(epoch)}#{item_id}"


def seen_sk(network: str) -> str:
    return f"{SEEN_PREFIX}{check_network(network)}"


def channel_seen_sk(folded_nick: str) -> str:
    return f"{SEEN_PREFIX}{folded_nick}"


def outbox_sk(epoch: float, item_id: str) -> str:
    """Sorts by the time the line is due."""
    return f"{iso(epoch)}#{item_id}"


def outbox_due_bound(epoch: float) -> str:
    return f"{iso(epoch)}#~"
