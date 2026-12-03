"""CTCP answers: a short set, rate limited."""

from camosur.irc import message
from camosur.irc.ratelimit import RateLimiter

COMMAND_MAX = 16
PING_MAX = 32
CLIENTINFO = "ACTION CLIENTINFO PING VERSION"


def name_of(command: str) -> str:
    """The request's command reduced to uppercase alphanumerics, "?" when none remain."""
    name = "".join(ch for ch in command if ch.isalnum())[:COMMAND_MAX]
    return name.upper() or "?"


class CtcpAnswerer:
    def __init__(self, version: str, interval: float):
        self.version = version
        self.limiter = RateLimiter(1, interval)

    def reply(self, name: str, argument: str) -> str | None:
        """The answer to send, or None for an unanswered command or a spent bucket."""
        answer = self.answer(name, argument)
        if answer is not None and self.limiter.try_acquire():
            return answer
        return None

    def answer(self, name: str, argument: str) -> str | None:
        if name == "VERSION":
            return f"VERSION {self.version}"
        if name == "CLIENTINFO":
            return f"CLIENTINFO {CLIENTINFO}"
        if name == "PING":
            echo = message.clean(argument).encode()[:PING_MAX]
            return f"PING {echo.decode(errors='ignore')}".rstrip()
        return None
