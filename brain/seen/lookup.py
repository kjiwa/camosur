"""Parsing `!seen` queries, per-channel last-seen lookup, and deterministic fallbacks."""

import re
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from brain import outbox
from brain.limits import screen
from brain.slap.parse import find_member
from brain.transport import fold as casefold
from brain.turn.session import Session
from shared.events import ACT, SAY

SEEN_PREFIX = re.compile(r"^!seen(?:\s+|$)", re.IGNORECASE)
MAX_NICK_CHARS = 32


def parse_seen(text: str) -> str:
    """Extracts the target nick from a `!seen <nick>` command line."""
    body = SEEN_PREFIX.sub("", text.lstrip(), count=1).strip()
    if not body:
        return ""
    token = body.split(None, 1)[0].rstrip(":,")
    return "".join(ch for ch in token if ch >= " " and ch != "\x7f")[:MAX_NICK_CHARS]


def format_elapsed(seconds: float) -> str:
    """Formats a duration in seconds as a concise ASCII phrase."""
    secs = max(0, int(seconds))
    if secs < 10:
        return "just now"
    if secs < 60:
        return f"{secs} second{'s' if secs != 1 else ''} ago"
    if secs < 3600:
        mins = secs // 60
        return f"{mins} minute{'s' if mins != 1 else ''} ago"
    if secs < 86400:
        hours = secs // 3600
        mins = (secs % 3600) // 60
        base = f"{hours} hour{'s' if hours != 1 else ''}"
        if mins:
            return f"{base}, {mins} minute{'s' if mins != 1 else ''} ago"
        return f"{base} ago"
    days = secs // 86400
    if days < 7:
        hours = (secs % 86400) // 3600
        base = f"{days} day{'s' if days != 1 else ''}"
        if hours:
            return f"{base}, {hours} hour{'s' if hours != 1 else ''} ago"
        return f"{base} ago"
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


def _from_record(
    status: str,
    nick: str,
    query: str,
    rec: dict,
    now: float,
    zone: ZoneInfo,
    *,
    old_nick: str = "",
    renamed_elapsed: str = "",
    renamed_local: str = "",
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
        old_nick=old_nick or rec.get("old_nick", ""),
        renamed_elapsed=renamed_elapsed,
        renamed_local=renamed_local,
    )


def lookup(session: Session, sender_nick: str, raw_nick: str) -> SeenFact:
    """Looks up `raw_nick` in this channel's member and last-seen records only."""
    if casefold(raw_nick) in {casefold(n) for n in session.nicks}:
        return SeenFact("self", session.nick, raw_nick)
    if casefold(raw_nick) == casefold(sender_nick):
        return SeenFact("requester", sender_nick, raw_nick)
    members = session.store.members(session.pk)
    zone = session.store.channel_zone(session.pk, session.app.config.zone)
    present = find_member(members, raw_nick)
    if present is not None:
        rec = session.store.channel_seen(session.pk, present)
        return _from_record("present", present, raw_nick, rec, session.now, zone)
    rec = session.store.channel_seen(session.pk, raw_nick)
    if not rec:
        return SeenFact("never", raw_nick, raw_nick)
    if (
        rec.get("kind") == "nick"
        and rec.get("new_nick")
        and casefold(rec["new_nick"]) != casefold(raw_nick)
    ):
        new_nick = rec["new_nick"]
        ren_elapsed, ren_local = _record_times(rec, session.now, zone)
        old_nick = rec.get("nick", raw_nick)
        present_new = find_member(members, new_nick)
        if present_new is not None:
            new_rec = session.store.channel_seen(session.pk, present_new)
            return _from_record(
                "present_renamed",
                present_new,
                raw_nick,
                new_rec,
                session.now,
                zone,
                old_nick=old_nick,
                renamed_elapsed=ren_elapsed,
                renamed_local=ren_local,
            )
        new_rec = session.store.channel_seen(session.pk, new_nick)
        if new_rec:
            return _from_record(
                "seen",
                new_rec.get("nick", new_nick),
                raw_nick,
                new_rec,
                session.now,
                zone,
                old_nick=old_nick,
                renamed_elapsed=ren_elapsed,
                renamed_local=ren_local,
            )
    return _from_record(
        "seen", rec.get("nick", raw_nick), raw_nick, rec, session.now, zone
    )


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


def _format_fallback(fact: SeenFact, channel: str, *, include_text: bool) -> str:
    if fact.status == "self":
        return f"I'm right here in {channel}."
    if fact.status == "requester":
        return f"You're right here in {channel}, {fact.nick}."
    if fact.status == "present":
        if fact.elapsed and fact.kind in (SAY, ACT):
            return f"{fact.nick} is in {channel} right now (last spoke {fact.elapsed})."
        return f"{fact.nick} is in {channel} right now."
    if fact.status == "present_renamed":
        return (
            f"{fact.old_nick or fact.query} changed nick to {fact.nick} "
            f"({fact.renamed_elapsed}) and is in {channel} right now."
        )
    if fact.status == "never":
        return f"I haven't seen {fact.query} in {channel}."
    when = f"{fact.elapsed} ({fact.local_time})" if fact.elapsed else "earlier"
    prefix = (
        f"{fact.old_nick} changed nick to {fact.nick} ({fact.renamed_elapsed}); "
        if fact.old_nick and fact.renamed_elapsed
        else ""
    )
    snippet = f' saying "{fact.text}"' if include_text and fact.text else ""
    if fact.kind == SAY:
        return f"{prefix}{fact.nick} was last seen in {channel} {when}{snippet}."
    if fact.kind == ACT:
        act_note = f": * {fact.nick} {fact.text}" if include_text and fact.text else ""
        return f"{prefix}{fact.nick} was last seen in {channel} {when}{act_note}."
    if fact.kind == "join":
        return f"{prefix}{fact.nick} joined {channel} {when}."
    if fact.kind == "part":
        reason = f" ({fact.text})" if include_text and fact.text else ""
        return f"{prefix}{fact.nick} left {channel} {when}{reason}."
    if fact.kind == "quit":
        reason = f" ({fact.text})" if include_text and fact.text else ""
        return f"{prefix}{fact.nick} quit {when}{reason}."
    if fact.kind == "kick":
        who = f" {fact.target}" if fact.target else ""
        return f"{prefix}{fact.nick} kicked{who} from {channel} {when}."
    if fact.kind == "kicked":
        by = f" by {fact.by}" if fact.by else ""
        reason = f" ({fact.text})" if include_text and fact.text else ""
        return f"{prefix}{fact.nick} was kicked from {channel}{by} {when}{reason}."
    if fact.kind == "nick" and fact.old_nick:
        return f"{fact.nick} changed nick from {fact.old_nick} in {channel} {when}."
    return f"{prefix}{fact.nick} was last seen in {channel} {when}."


def fallback_line(fact: SeenFact, channel: str) -> outbox.Line:
    """Deterministic, ASCII-only, screened fallback reply for `fact`."""
    for include_text in (True, False):
        candidate = _format_fallback(fact, channel, include_text=include_text)
        if screen(candidate):
            return outbox.Line(SAY, candidate)
    return outbox.Line(SAY, f"I don't have a clean record for that nick in {channel}.")
