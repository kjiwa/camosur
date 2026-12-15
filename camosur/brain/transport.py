"""Transport abstraction seam for chat platforms (IRC default, future Slack/Discord)."""

import ipaddress
import re
from dataclasses import dataclass
from typing import Protocol

from camosur.brain.config import Owner
from camosur.irc import casefold, nick_of
from camosur.shared.events import NOTICE

MAX_IRC_CHANNEL = 50


class TransportProfile(Protocol):
    """Platform-specific identifier folding, identity matching, channel rules, and limits."""

    channel_rule: str
    owner_reply_kind: str
    max_message_bytes: int
    supports_action: bool

    def fold(self, value: str, mapping: str = "rfc1459") -> str: ...

    def display_name(self, source: str) -> str: ...

    def matches_identity(self, pattern: str, source: str) -> bool: ...

    def is_owner(
        self, source: str, owner: Owner, account: str | None = None
    ) -> bool: ...

    def guest_id(self, source: str) -> str: ...

    def claim_pattern(self, source: str) -> str: ...

    def valid_channel(self, raw: str) -> bool: ...


def _host(prefix: str) -> str:
    return prefix.rpartition("@")[2]


def _userhost(prefix: str) -> str:
    return prefix.split("!", 1)[-1]


def _ident(prefix: str) -> str:
    return casefold(_userhost(prefix).partition("@")[0].lstrip("~"))


def _network_mask(host: str) -> str:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return casefold(host)
    if address.version == 6:
        groups = [f"{int(g, 16):x}" for g in address.exploded.split(":")[:4]]
        return f"{':'.join(groups)}:*"
    return f"{'.'.join(host.split('.')[:3])}.*"


@dataclass(frozen=True)
class IrcProfile:
    """Default IRC transport profile backed by `camosur.irc`."""

    channel_rule: str = "use # or & and up to 50 characters"
    owner_reply_kind: str = NOTICE
    max_message_bytes: int = 400
    supports_action: bool = True

    def fold(self, value: str, mapping: str = "rfc1459") -> str:
        return casefold(value, mapping)

    def display_name(self, source: str) -> str:
        return nick_of(source)

    def matches_identity(self, pattern: str, source: str) -> bool:
        regex = "".join(
            ".*" if c == "*" else "." if c == "?" else re.escape(c)
            for c in casefold(pattern)
        )
        return re.fullmatch(regex, casefold(source), re.DOTALL) is not None

    def is_owner(self, source: str, owner: Owner, account: str | None = None) -> bool:
        if owner.accounts:
            acct = (account or "").strip()
            if not acct or acct == "*":
                return False
            return casefold(acct) in {casefold(a) for a in owner.accounts}
        return any(self.matches_identity(mask, source) for mask in owner.masks)

    def guest_id(self, source: str) -> str:
        return casefold(_userhost(source), "ascii")

    def claim_pattern(self, source: str) -> str:
        return f"*!*{_ident(source)}@{_network_mask(_host(source))}"

    def valid_channel(self, raw: str) -> bool:
        return (
            raw[:1] in ("#", "&")
            and len(raw) <= MAX_IRC_CHANNEL
            and not any(c in " ,\x07" for c in raw)
        )


IRC = IrcProfile()


def fold(value: str, mapping: str = "rfc1459") -> str:
    """Folds an identifier using the default transport profile."""
    return IRC.fold(value, mapping)


def display_name(source: str) -> str:
    """Extracts the display name from a transport source using the default profile."""
    return IRC.display_name(source)
