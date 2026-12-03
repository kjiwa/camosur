"""Channel !botlist and !rollcall answers (tilde.chat RFC 2), rate limited."""

from camosur.irc.ratelimit import RateLimiter

BOTLIST = "!botlist"
ROLLCALL = "!rollcall"
TRIGGERS = frozenset({BOTLIST, ROLLCALL})


def trigger_of(text: str) -> str | None:
    """Returns '!botlist' or '!rollcall' for an exact trigger line, else None."""
    token = text.strip().lower()
    return token if token in TRIGGERS else None


class BotlistAnswerer:
    def __init__(
        self,
        maintainer: str,
        description: str = "",
        commands: tuple[str, ...] = (),
        interval: float = 5.0,
    ):
        self.maintainer = maintainer
        self.description = description
        self.commands = commands
        self.limiter = RateLimiter(1, interval)

    def reply(self, trigger: str) -> str | None:
        """The NOTICE text for `trigger`, or None when rate-limited or unknown."""
        text = self.answer(trigger)
        if text is not None and self.limiter.try_acquire():
            return text
        return None

    def answer(self, trigger: str) -> str | None:
        if trigger == BOTLIST:
            parts = [f"Maintainer: {self.maintainer}"]
            if self.description:
                parts.append(self.description)
            if self.commands:
                parts.append(f"Commands: {', '.join(self.commands)}")
            return " | ".join(parts)
        if trigger == ROLLCALL:
            if self.commands:
                return f"Commands: {', '.join(self.commands)}"
            return "No public commands"
        return None
