"""Resolve a nick!user@host prefix to a person, with a confidence."""

import hashlib
import hmac
import ipaddress
import secrets
from typing import NamedTuple

from camosur.brain.app import App
from camosur.brain.config import Config, Owner
from camosur.brain.transport import IRC
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold
from camosur.shared.events import NOTICE
from camosur.shared.keys import guest_pk, split_pk

CERTAIN = "certain"
PROBABLE = "probable"
NONE = "none"
RECONNECT_WINDOW_SECONDS = 7 * 86400
CLAIM_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def generate_claim_code() -> tuple[str, str]:
    """Returns `(XXXX-XXXX-XXXX, sha256_hex)` for one-time owner claiming."""
    chars = "".join(secrets.choice(CLAIM_ALPHABET) for _ in range(12))
    code = f"{chars[:4]}-{chars[4:8]}-{chars[8:12]}"
    return code, hashlib.sha256(code.encode("ascii")).hexdigest()


def verify_claim_code(code: str, expected_hash: str) -> bool:
    """Constant-time verification of a user-supplied claim code."""
    normalized = code.strip().upper()
    digest = hashlib.sha256(normalized.encode("utf-8", errors="ignore")).hexdigest()
    return hmac.compare_digest(digest, expected_hash)


def effective_owner(config: Config, runtime: dict, auth: dict, network: str) -> Owner:
    """Merges configured owner masks and accounts for `network` with claimed ones."""
    claimed_masks = tuple(auth.get("owner_masks") or ())
    claimed_accounts = tuple(auth.get("owner_accounts") or ())
    base = config.owner_for(network)
    handle = base.handle
    if (
        (claimed_masks or claimed_accounts)
        and handle in ("", "owner")
        and runtime.get("owner_handle")
    ):
        handle = runtime["owner_handle"]
    return Owner(
        handle,
        (*base.masks, *claimed_masks),
        (*base.accounts, *claimed_accounts),
    )


def claim_mask(prefix: str) -> str:
    """Returns a `*!*ident@network` mask for `prefix`."""
    return IRC.claim_pattern(prefix)


class Identity(NamedTuple):
    handle: str
    confidence: str


def matches(mask: str, prefix: str) -> bool:
    return IRC.matches_identity(mask, prefix)


def is_owner(prefix: str, owner: Owner, account: str | None = None) -> bool:
    return IRC.is_owner(prefix, owner, account=account)


def resolve(
    prefix: str,
    owner: Owner,
    masks: dict[str, list[str]],
    seens: dict[str, dict],
    now: float,
    network: str | None = None,
    account: str | None = None,
) -> Identity:
    if is_owner(prefix, owner, account=account):
        return Identity(owner.handle, CERTAIN)
    for handle, handle_masks in masks.items():
        if any(matches(mask, prefix) for mask in handle_masks):
            return Identity(handle, CERTAIN)
    for handle, seen in seens.items():
        if _continues(prefix, seen, network):
            return Identity(handle, CERTAIN)
    handle = _reconnect(prefix, seens, now, network)
    if handle:
        return Identity(handle, PROBABLE)
    return Identity(guest_pk(casefold(_userhost(prefix), "ascii")), NONE)


def probable_key(prefix: str, network: str = "") -> str:
    """`[network:]ident@net`, the identity of a reconnect link."""
    base = f"{_ident(prefix)}@{_network(_host(prefix))[0]}"
    return f"{network}:{base}" if network else base


def suggest_mask(handle: str, prefix: str) -> str:
    network, _ = _network(_host(prefix))
    nick = nick_of(prefix)
    ident = prefix.split("!", 1)[-1].split("@", 1)[0]
    return (
        f"{nick} ({ident}@{network}) looks like {handle}; "
        f"reply: mask add {handle} {claim_mask(prefix)}"
    )


def owner_notice(
    handle: str, prefix: str, members: dict[str, str], owner: Owner
) -> dict | None:
    """The NOTICE asking the owner to confirm a link, or None while the owner is offline."""
    target = online_nick(members, owner)
    if target is None:
        return None
    return {"target": target, "text": suggest_mask(handle, prefix), "kind": NOTICE}


def online_nick(members: dict[str, str], owner: Owner) -> str | None:
    """The nick of the owner among a channel's `members`, or None while they are offline."""
    for userhost in members.values():
        if is_owner(userhost, owner):
            return nick_of(userhost)
    return None


def _same_network(seen: dict, network: str | None) -> bool:
    if not network or not seen.get("channel"):
        return True
    return split_pk(seen["channel"])[0] == network


def _continues(prefix: str, seen: dict, network: str | None = None) -> bool:
    return (
        bool(seen.get("connected"))
        and seen.get("confidence") == CERTAIN
        and _same_network(seen, network)
        and casefold(seen["prefix"]) == casefold(prefix)
    )


def _reconnect(
    prefix: str, seens: dict[str, dict], now: float, network: str | None = None
) -> str | None:
    key = probable_key(prefix)
    recent = [
        (float(seen["seen_at"]), handle)
        for handle, seen in seens.items()
        if _same_network(seen, network)
        and now - float(seen["seen_at"]) <= RECONNECT_WINDOW_SECONDS
        and probable_key(seen["prefix"]) == key
    ]
    return max(recent)[1] if recent else None


def _host(prefix: str) -> str:
    return prefix.rpartition("@")[2]


def _userhost(prefix: str) -> str:
    return prefix.split("!", 1)[-1]


def _ident(prefix: str) -> str:
    return casefold(_userhost(prefix).partition("@")[0].lstrip("~"))


def _network(host: str) -> tuple[str, str]:
    """(network label, mask host part): a /64, a /24, or the hostname itself."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return casefold(host), casefold(host)
    if address.version == 6:
        groups = [f"{int(g, 16):x}" for g in address.exploded.split(":")[:4]]
        net = ":".join(groups)
        return net, f"{net}:*"
    net = ".".join(host.split(".")[:3])
    return net, f"{net}.*"


def known_people(
    app: App,
    network: str | None = None,
    runtime: dict | None = None,
    auth: dict | None = None,
) -> tuple[dict[str, list[str]], dict[str, dict]]:
    """Every person's masks and SEEN for `network`, the inputs to `resolve`."""
    net = network or app.config.default_network
    masks: dict[str, list[str]] = {}
    all_handles: set[str] = set()
    for item in app.store.mask_items():
        all_handles.add(item["handle"])
        if network is None or item.get("network", app.config.default_network) == net:
            masks.setdefault(item["handle"], []).append(item["mask"])
    owner = effective_owner(
        app.config,
        app.store.runtime() if runtime is None else runtime,
        app.store.auth(net) if auth is None else auth,
        net,
    )
    handles = {owner.handle, *all_handles}
    return masks, {h: seen for h in handles if (seen := app.store.seen(h, net))}
