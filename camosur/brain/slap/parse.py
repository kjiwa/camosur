"""Parsing `!slap` commands, channel member lookup, and cleaning model slap replies."""

import re

from camosur.brain import outbox
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold
from camosur.shared.events import ACT, SAY

SLAP_PREFIX = re.compile(r"^!slap(?:\s+|$)", re.IGNORECASE)
WITH_RE = re.compile(r"^with\s+(.+)$", re.IGNORECASE)
TROUT_RE = re.compile(r"^(?:a\s+)?(?:large\s+)?trout$", re.IGNORECASE)
MAX_PROP_CHARS = 120
MAX_NICK_CHARS = 32


def _clean_prop(raw: str) -> str:
    cleaned = "".join(ch for ch in raw if ch >= " " and ch != "\x7f").split()
    return " ".join(cleaned)[:MAX_PROP_CHARS].strip()


def parse_slap(text: str) -> tuple[str, str]:
    """Extracts `(raw_nick, prop)` from a `!slap` command line."""
    body = SLAP_PREFIX.sub("", text.lstrip(), count=1).strip()
    if not body:
        return "", ""
    parts = body.split(None, 1)
    raw_nick = "".join(
        ch for ch in parts[0].rstrip(":,") if ch >= " " and ch != "\x7f"
    )[:MAX_NICK_CHARS]
    if len(parts) == 1:
        return raw_nick, ""
    match = WITH_RE.match(parts[1].strip())
    if not match:
        return raw_nick, ""
    return raw_nick, _clean_prop(match.group(1))


def find_member(members: dict[str, str], raw_nick: str) -> str | None:
    """Returns the current display nick in `members` matching `raw_nick` case-insensitively."""
    target = casefold(raw_nick)
    for key, prefix in members.items():
        display = nick_of(prefix) if prefix else key
        if casefold(key) == target or casefold(display) == target:
            return display or key
    return None


def clean_action(raw: str, nicks: tuple[str, ...]) -> str:
    """Normalizes a model `/me` action into a lowercase-leading verb phrase."""
    for candidate in raw.splitlines():
        line = candidate.strip()
        if not line:
            continue
        if line.startswith("*") and line.endswith("*") and len(line) > 2:
            line = line[1:-1].strip()
        if line.lower().startswith("/me "):
            line = line[4:].strip()
        elif line.startswith("* "):
            line = line[2:].strip()
        for nick in sorted({n for n in nicks if n}, key=len, reverse=True):
            if line.lower().startswith(f"{nick.lower()} "):
                line = line[len(nick) + 1 :].strip()
                break
        if len(line) >= 2 and line[0].isupper() and line[1].islower():
            line = line[0].lower() + line[1:]
        return line
    return ""


def _is_action_line(line: str) -> bool:
    return (
        line.lower().startswith("/me ")
        or line.startswith("* ")
        or (line.startswith("*") and line.endswith("*") and len(line) > 2)
    )


def _strip_outer_quotes(line: str) -> str:
    if len(line) >= 2 and line[0] == '"' and line[-1] == '"' and '"' not in line[1:-1]:
        return line[1:-1].strip()
    return line


def clean_reply(
    raw: str, nicks: tuple[str, ...], *, allow_action: bool
) -> outbox.Line | None:
    """Extracts a single chat or action line from raw model output."""
    for candidate in raw.splitlines():
        line = _strip_outer_quotes(outbox.ECHO.sub("", candidate.strip()).strip())
        if not line:
            continue
        if _is_action_line(line):
            if not allow_action:
                return None
            cleaned = clean_action(line, nicks)
            return outbox.Line(ACT, cleaned) if cleaned else None
        for nick in sorted({n for n in nicks if n}, key=len, reverse=True):
            lowered = line.lower()
            prefix = nick.lower()
            if lowered.startswith(f"{prefix}: ") or lowered.startswith(f"{prefix}, "):
                line = line[len(nick) + 2 :].strip()
                break
        if not line or outbox.COMMAND.match(line):
            return None
        return outbox.Line(SAY, line)
    return None


def parse_action_line(raw: str, nicks: tuple[str, ...]) -> outbox.Line | None:
    """Parses raw model output as a `/me` action line."""
    text = clean_action(raw, nicks)
    return outbox.Line(ACT, text) if text else None
