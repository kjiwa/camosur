"""Standard-library-only IRC client pieces; `message.ctcp` stays on its module so
the name does not shadow `camosur.irc.ctcp`."""

from camosur.irc import numerics
from camosur.irc.client import CLOSED, Client, Identity, SaslPlain, Timing
from camosur.irc.message import (
    Message,
    build,
    casefold,
    clean,
    next_nick,
    nick_of,
    parse,
    split,
)
from camosur.irc.ratelimit import RateLimiter
from camosur.irc.tls import PLAIN_PORT, PORT, open_plain, open_tls

__all__ = [
    "CLOSED",
    "PLAIN_PORT",
    "PORT",
    "Client",
    "Identity",
    "Message",
    "RateLimiter",
    "SaslPlain",
    "Timing",
    "build",
    "casefold",
    "clean",
    "next_nick",
    "nick_of",
    "numerics",
    "open_plain",
    "open_tls",
    "parse",
    "split",
]
