"""Parsing `!seen` queries, per-channel last-seen lookup, and deterministic fallbacks."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple
from zoneinfo import ZoneInfo

from camosur.brain import outbox
from camosur.brain.limits import screen
from camosur.brain.slap.parse import find_member
from camosur.brain.transport import fold as casefold
from camosur.brain.turn.session import Session
from camosur.shared.events import ACT, SAY

SEEN_PREFIX = re.compile(r"^!seen(?:\s+|$)", re.IGNORECASE)
MAX_NICK_CHARS = 32


def parse_seen(text: str) -> str:
    """Extracts the target nick from a `!seen <nick>` command line."""
    body = SEEN_PREFIX.sub("", text.lstrip(), count=1).strip()
    if not body:
        return ""
    token = body.split(None, 1)[0].rstrip(":,")
    return "".join(ch for ch in token if ch >= " " and ch != "\x7f")[:MAX_NICK_CHARS]


def _count(number: int, unit: str) -> str:
    return f"{number} {unit}{'s' if number != 1 else ''}"


def _ago(major: str, minor: int, minor_unit: str) -> str:
    """`major` ago, with the smaller unit when there is any of it."""
    if minor:
        return f"{major}, {_count(minor, minor_unit)} ago"
    return f"{major} ago"


def format_elapsed(seconds: float) -> str:
    """Formats a duration in seconds as a concise ASCII phrase."""
    secs = max(0, int(seconds))
    if secs < 10:
        return "just now"
    if secs < 60:
        return f"{_count(secs, 'second')} ago"
    if secs < 3600:
        return f"{_count(secs // 60, 'minute')} ago"
    if secs < 86400:
        return _ago(_count(secs // 3600, "hour"), (secs % 3600) // 60, "minute")
    days = secs // 86400
    if days < 7:
        return _ago(_count(days, "day"), (secs % 86400) // 3600, "hour")
    return f"{days} days ago"


def format_timestamp(epoch: float, zone: ZoneInfo) -> str:
    """Formats an epoch timestamp in `zone` as ASCII `YYYY-MM-DD HH:MM TZ`."""
    dt = datetime.fromtimestamp(epoch, zone)
    tz = dt.tzname() or "UTC"
    return f"{dt:%Y-%m-%d %H:%M} {tz}"


@dataclass(frozen=True)
class SeenFact:
    status: str
    nick: str
    query: str
    kind: str = ""
    elapsed: str = ""
    local_time: str = ""
    text: str = ""
    target: str = ""
    by: str = ""
    old_nick: str = ""
    renamed_elapsed: str = ""
    renamed_local: str = ""


def _record_times(rec: dict, now: float, zone: ZoneInfo) -> tuple[str, str]:
    if "seen_at" not in rec:
        return "", ""
    at = float(rec["seen_at"])
    return format_elapsed(now - at), format_timestamp(at, zone)


class _Rename(NamedTuple):
    """The nick change that led from the queried nick to the one reported."""

    old_nick: str = ""
    elapsed: str = ""
    local_time: str = ""


_NOT_RENAMED = _Rename()


def _from_record(
    status: str,
    nick: str,
    query: str,
    rec: dict,
    now: float,
    zone: ZoneInfo,
    rename: _Rename = _NOT_RENAMED,
) -> SeenFact:
    elapsed, local_time = _record_times(rec, now, zone)
    return SeenFact(
        status=status,
        nick=nick,
        query=query,
        kind=rec.get("kind", ""),
        elapsed=elapsed,
        local_time=local_time,
        text=rec.get("text", ""),
        target=rec.get("target", ""),
        by=rec.get("by", ""),
        old_nick=rename.old_nick or rec.get("old_nick", ""),
        renamed_elapsed=rename.elapsed,
        renamed_local=rename.local_time,
    )


def lookup(session: Session, sender_nick: str, raw_nick: str) -> SeenFact:
    """Looks up `raw_nick` in this channel's member and last-seen records only."""
    if casefold(raw_nick) in {casefold(n) for n in session.nicks}:
        return SeenFact("self", session.nick, raw_nick)
    if casefold(raw_nick) == casefold(sender_nick):
        return SeenFact("requester", sender_nick, raw_nick)
    return _recorded(session, raw_nick)


def _recorded(session: Session, raw_nick: str) -> SeenFact:
    """What the channel's members and last-seen records say about `raw_nick`."""
    members = session.store.members(session.pk)
    zone = session.store.channel_zone(session.pk, session.app.config.zone)
    present = find_member(members, raw_nick)
    if present is not None:
        rec = session.store.channel_seen(session.pk, present)
        return _from_record("present", present, raw_nick, rec, session.now, zone)
    rec = session.store.channel_seen(session.pk, raw_nick)
    if not rec:
        return SeenFact("never", raw_nick, raw_nick)
    return _renamed(session, members, zone, raw_nick, rec) or _from_record(
        "seen", rec.get("nick", raw_nick), raw_nick, rec, session.now, zone
    )


def _renamed(
    session: Session, members: dict, zone: ZoneInfo, raw_nick: str, rec: dict
) -> SeenFact | None:
    """The fact under the nick `rec` says `raw_nick` changed to; None when it changed to
    no other nick, or nothing is known of that one."""
    new_nick = rec.get("new_nick")
    if (
        rec.get("kind") != "nick"
        or not new_nick
        or casefold(new_nick) == casefold(raw_nick)
    ):
        return None
    rename = _Rename(rec.get("nick", raw_nick), *_record_times(rec, session.now, zone))
    present = find_member(members, new_nick)
    if present is not None:
        new_rec = session.store.channel_seen(session.pk, present)
        return _from_record(
            "present_renamed", present, raw_nick, new_rec, session.now, zone, rename
        )
    new_rec = session.store.channel_seen(session.pk, new_nick)
    if not new_rec:
        return None
    nick = new_rec.get("nick", new_nick)
    return _from_record("seen", nick, raw_nick, new_rec, session.now, zone, rename)


def fact_block(fact: SeenFact, sender_nick: str, channel: str) -> str:
    """Formats `fact` inside a `<seen_data>` untrusted-data block for the user prompt."""
    lines = [
        f"channel: {channel}",
        f"requester: {sender_nick}",
        f"query: {fact.query}",
        f"status: {fact.status}",
        f"nick: {fact.nick}",
    ]
    for label, value in (
        ("old_nick", fact.old_nick),
        ("renamed_elapsed", fact.renamed_elapsed),
        ("renamed_local", fact.renamed_local),
        ("kind", fact.kind),
        ("elapsed", fact.elapsed),
        ("local_time", fact.local_time),
        ("target", fact.target),
        ("by", fact.by),
        ("text", fact.text),
    ):
        if value:
            lines.append(f"{label}: {value}")
    return "<seen_data>\n" + "\n".join(lines) + "\n</seen_data>"


def _present_line(fact: SeenFact, channel: str) -> str:
    if fact.elapsed and fact.kind in (SAY, ACT):
        return f"{fact.nick} is in {channel} right now (last spoke {fact.elapsed})."
    return f"{fact.nick} is in {channel} right now."


_STATUS_LINES: dict[str, Callable[[SeenFact, str], str]] = {
    "self": lambda fact, channel: f"I'm right here in {channel}.",
    "requester": lambda fact, channel: f"You're right here in {channel}, {fact.nick}.",
    "present": _present_line,
    "present_renamed": lambda fact, channel: (
        f"{fact.old_nick or fact.query} changed nick to {fact.nick} "
        f"({fact.renamed_elapsed}) and is in {channel} right now."
    ),
    "never": lambda fact, channel: f"I haven't seen {fact.query} in {channel}.",
}


def _reason(text: str) -> str:
    return f" ({text})" if text else ""


def _last_seen(fact: SeenFact, channel: str, when: str, text: str) -> str:
    return f"was last seen in {channel} {when}"


# What a nick was last seen doing, by record kind; `text` is empty when it is left out.
_DEEDS: dict[str, Callable[[SeenFact, str, str, str], str]] = {
    SAY: lambda fact, channel, when, text: (
        _last_seen(fact, channel, when, text) + (f' saying "{text}"' if text else "")
    ),
    ACT: lambda fact, channel, when, text: (
        _last_seen(fact, channel, when, text)
        + (f": * {fact.nick} {text}" if text else "")
    ),
    "join": lambda fact, channel, when, text: f"joined {channel} {when}",
    "part": lambda fact, channel, when, text: f"left {channel} {when}{_reason(text)}",
    "quit": lambda fact, channel, when, text: f"quit {when}{_reason(text)}",
    "kick": lambda fact, channel, when, text: (
        f"kicked{f' {fact.target}' if fact.target else ''} from {channel} {when}"
    ),
    "kicked": lambda fact, channel, when, text: (
        f"was kicked from {channel}{f' by {fact.by}' if fact.by else ''} "
        f"{when}{_reason(text)}"
    ),
}


def _sighting_line(fact: SeenFact, channel: str, *, include_text: bool) -> str:
    when = f"{fact.elapsed} ({fact.local_time})" if fact.elapsed else "earlier"
    if fact.kind == "nick" and fact.old_nick:
        return f"{fact.nick} changed nick from {fact.old_nick} in {channel} {when}."
    prefix = (
        f"{fact.old_nick} changed nick to {fact.nick} ({fact.renamed_elapsed}); "
        if fact.old_nick and fact.renamed_elapsed
        else ""
    )
    deed = _DEEDS.get(fact.kind, _last_seen)
    text = fact.text if include_text else ""
    return f"{prefix}{fact.nick} {deed(fact, channel, when, text)}."


def _format_fallback(fact: SeenFact, channel: str, *, include_text: bool) -> str:
    if status_line := _STATUS_LINES.get(fact.status):
        return status_line(fact, channel)
    return _sighting_line(fact, channel, include_text=include_text)


def fallback_line(fact: SeenFact, channel: str) -> outbox.Line:
    """Deterministic, ASCII-only, screened fallback reply for `fact`."""
    for include_text in (True, False):
        candidate = _format_fallback(fact, channel, include_text=include_text)
        if screen(candidate):
            return outbox.Line(SAY, candidate)
    return outbox.Line(SAY, f"I don't have a clean record for that nick in {channel}.")
