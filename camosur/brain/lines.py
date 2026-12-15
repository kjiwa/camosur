"""Chat lines: who said them, when, and whether they name the persona."""

import re
from collections.abc import Iterable
from datetime import datetime
from functools import lru_cache
from typing import TYPE_CHECKING, NamedTuple

from camosur.brain.config import DEFAULT_IGNORE_PREFIXES, Config
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold
from camosur.shared.events import ACT, SAY
from camosur.shared.keys import CHAN_PREFIX, EVENT_PREFIX, PRIV_PREFIX

if TYPE_CHECKING:
    from camosur.brain.rhythm import Rhythm

HUMAN_KINDS = (SAY, ACT)
NICK_CHARS = r"A-Za-z0-9_\-\[\]\\`^{|}"
NICK_PREFIX = re.compile(rf"[{NICK_CHARS}]+[:,]\s")
# Kummerfeld et al. 2019: 99.8% of linked messages and 100% of adjacent replies fall within 1 h.
ADJACENT_SELF_WINDOW = 3600


def effective_nicks(configured: tuple[str, ...], active: str | None) -> tuple[str, ...]:
    """`active` first, then `configured` without case-folded duplicates."""
    if not active:
        return configured
    folded = casefold(active)
    return (active, *(n for n in configured if casefold(n) != folded))


def is_own(
    event: dict,
    config: Config,
    network: str | None = None,
    *,
    extra_nicks: Iterable[str] = (),
) -> bool:
    nick = nick_of(event["source"])
    nicks = config.nicks_for(network) if network else config.all_nicks
    own = {casefold(n) for n in (*nicks, *extra_nicks)}
    return bool(event.get("self")) or casefold(nick) in own


def nicks_in(events: Iterable[dict]) -> set[str]:
    """IRC nicks of speakers in human-message `events`."""
    return {
        nick
        for event in events
        if event.get("kind") in HUMAN_KINDS and event.get("source")
        for nick in (nick_of(event["source"]),)
        if nick
    }


def names(text: str, nicks: tuple[str, ...]) -> bool:
    """True when `text` has one of `nicks` as a word, as in `nick: hi` or `hi nick`."""
    return any(_find(text, nick) for nick in nicks)


def _find(text: str, nick: str) -> re.Match | None:
    pattern = rf"(?<![{NICK_CHARS}]){re.escape(nick)}(?![{NICK_CHARS}])"
    return re.search(pattern, text, re.IGNORECASE)


def _prefixed(match: re.Match, text: str) -> bool:
    """True when the nick is written as `nick:` or `nick,`."""
    return text[match.end() : match.end() + 1] in (":", ",")


def any_names(events: list[dict], nicks: tuple[str, ...]) -> bool:
    return any(names(e["text"], nicks) for e in events)


def seen_nicks(recent: list[dict]) -> tuple[str, ...]:
    return tuple(nick_of(e["source"]) for e in recent if "!" in e["source"])


def asks_room(text: str, seen: tuple[str, ...]) -> bool:
    """A question to the room: ends in `?`, has no `nick:` prefix and names no nick of `seen`."""
    text = text.strip()
    return text.endswith("?") and not _singles_out(text, seen)


def _singles_out(text: str, seen: tuple[str, ...]) -> bool:
    """True when `text` has a `nick:` prefix or names a nick of `seen`."""
    return bool(NICK_PREFIX.match(text)) or names(text, seen)


class Audience(NamedTuple):
    kind: str
    nick: str = ""


SELF = "self"
OTHER = "other"
ROOM = "room"


class _Link(NamedTuple):
    """A line that names someone, the line the exchange has reached, and who it is with."""

    naming: dict
    anchor: dict
    target: Audience


def audience(
    event: dict, recent: list[dict], nicks: tuple[str, ...], rhythm: "Rhythm"
) -> Audience:
    """Who `event` is for: `nicks` or another nick seen in `recent` when its text names one;
    else whoever the author is in a live exchange with, judged at the event's own time;
    else the room. Lines of `recent` at or after `event` are ignored."""
    humans, seen = _history(event, recent)
    author = nick_of(event["source"])
    named = _addressee(event["text"], author, nicks, seen)
    if named:
        return named
    links = (
        _outgoing(humans, author, nicks, seen),
        _incoming(humans, author, seen),
    )
    link = max(filter(None, links), key=lambda x: sk_of(x.anchor), default=None)
    if link and _live(event, humans, link, rhythm):
        return link.target
    return Audience(ROOM)


def answers_room_question(
    event: dict, recent: list[dict], nicks: tuple[str, ...]
) -> bool:
    """True when `event` names no one and is the first human line after camosur's latest
    line, one open to the room, however long ago in `recent`."""
    humans, seen = _history(event, recent)
    if not humans or not _open_to_room(humans[-1], seen):
        return False
    return not _addressee(event["text"], nick_of(event["source"]), nicks, seen)


def _history(event: dict, recent: list[dict]) -> tuple[list[dict], tuple[str, ...]]:
    """The human-kind lines of `recent` before `event`, oldest first, and the nicks seen
    by then."""
    before = sorted((e for e in recent if e["sk"] < event["sk"]), key=sk_of)
    return [e for e in before if e["kind"] in HUMAN_KINDS], seen_nicks(before)


def _open_to_room(line: dict, seen: tuple[str, ...]) -> bool:
    """True for a camosur line that replies to no one and either asks the room or opens a
    conversation without naming anyone. An opener often asks without a `?`."""
    if not line.get("self") or line.get("reply_to"):
        return False
    if line.get("opener"):
        return not _singles_out(line["text"], seen)
    return asks_room(line["text"], seen)


def _addressee(
    text: str, speaker: str, nicks: tuple[str, ...], seen: tuple[str, ...]
) -> Audience | None:
    """`nicks` when `text` names one, else the first nick of `seen` it names (written `nick:` or
    `nick,` first), never the speaker's own."""
    if names(text, nicks):
        return Audience(SELF)
    skip = {casefold(speaker), *(casefold(n) for n in nicks)}
    candidates = {n for n in seen if casefold(n) not in skip}
    found = [
        (not _prefixed(m, text), m.start(), n)
        for n in candidates
        if (m := _find(text, n))
    ]
    return Audience(OTHER, min(found)[2]) if found else None


def _outgoing(
    humans: list[dict], author: str, nicks: tuple[str, ...], seen: tuple[str, ...]
) -> _Link | None:
    """The author's latest line naming someone, with the target's first reply after it."""
    for naming in reversed(humans):
        if naming.get("self") or not _by(naming, author):
            continue
        target = _addressee(naming["text"], author, nicks, seen)
        if target:
            replies = (e for e in humans if e["sk"] > naming["sk"] and _is(e, target))
            return _Link(naming, next(replies, naming), target)
    return None


def _targets_author(event: dict, author: str) -> bool:
    reply_to = event.get("reply_to")
    return bool(reply_to) and casefold(reply_to) == casefold(author)


def _incoming(humans: list[dict], author: str, seen: tuple[str, ...]) -> _Link | None:
    """The latest line by someone else that names or targets the author. A line by camosur
    counts when it records `reply_to` for them; names them and is an opener, asks (ends in
    `?`) or opens with `nick:`; or is its latest line and open to the room. A remark that
    merely names someone does not make them its partner."""
    latest = next((e for e in reversed(humans) if e.get("self")), None)
    for naming in reversed(humans):
        if _by(naming, author):
            continue
        if naming.get("self"):
            if (
                _targets_author(naming, author)
                or (
                    names(naming["text"], (author,))
                    and (naming.get("opener") or _invites(naming["text"], author))
                )
                or (naming is latest and _open_to_room(naming, seen))
            ):
                return _Link(naming, naming, Audience(SELF))
            continue
        if names(naming["text"], (author,)):
            return _Link(naming, naming, _speaker(naming))
    return None


def _invites(text: str, nick: str) -> bool:
    found = _find(text, nick)
    return text.rstrip().endswith("?") or bool(found and _prefixed(found, text))


def _live(event: dict, humans: list[dict], link: _Link, rhythm: "Rhythm") -> bool:
    """True when the anchor is within the thread window of `event` (extended to 1 h for
    an adjacent reply to camosur) and at most `rhythm.thread_lines` human lines by others
    fall between the naming line and it; a line for camosur allows none."""
    author = nick_of(event["source"])
    age = epoch_of(event["sk"]) - epoch_of(link.anchor["sk"])
    between = sum(
        1
        for e in humans
        if e["sk"] > link.naming["sk"] and not e.get("self") and not _by(e, author)
    )
    later_other_self = any(
        e.get("self")
        and e["sk"] > link.naming["sk"]
        and e.get("reply_to")
        and not _targets_author(e, author)
        for e in humans
    )
    if link.target.kind == SELF and between:
        return False
    adjacent_self = (
        link.target.kind == SELF
        and bool(link.naming.get("self"))
        and not later_other_self
    )
    window = (
        max(rhythm.thread, ADJACENT_SELF_WINDOW) if adjacent_self else rhythm.thread
    )
    return age <= window and between <= rhythm.thread_lines


def _speaker(event: dict) -> Audience:
    return Audience(OTHER, nick_of(event["source"]))


def _by(event: dict, nick: str) -> bool:
    return casefold(nick_of(event["source"])) == casefold(nick)


def _is(event: dict, target: Audience) -> bool:
    if target.kind == SELF:
        return bool(event.get("self"))
    return not event.get("self") and _by(event, target.nick)


def last_self_epoch(recent: list[dict]) -> float:
    selves = [epoch_of(e["sk"]) for e in recent if e.get("self")]
    return max(selves, default=0.0)


def last_self_sk(recent: list[dict]) -> str:
    return max((e["sk"] for e in recent if e.get("self")), default="")


@lru_cache(maxsize=64)
def ignore_pattern(prefixes: tuple[str, ...]) -> re.Pattern[str] | None:
    """Compiles literal prefixes into `^(?:p1|p2...)[A-Za-z]` so prose like `...` or `.5` passes."""
    ordered = sorted({p for p in prefixes if p}, key=len, reverse=True)
    if not ordered:
        return None
    joined = "|".join(re.escape(p) for p in ordered)
    return re.compile(rf"^(?:{joined})[A-Za-z]")


def is_ignored_command(
    text: str, prefixes: tuple[str, ...] = DEFAULT_IGNORE_PREFIXES
) -> bool:
    """True when `text` opens with an ignored bot-command prefix followed by a letter."""
    pattern = ignore_pattern(tuple(prefixes))
    return bool(pattern and pattern.match(text.lstrip()))


def is_chat_event(
    event: dict, ignore_prefixes: tuple[str, ...] = DEFAULT_IGNORE_PREFIXES
) -> bool:
    """True for banter/chat events, excluding other activities and ignored bot commands."""
    activity = event.get("activity")
    if activity and activity != "chat":
        return False
    if (
        not event.get("self")
        and event.get("kind") in HUMAN_KINDS
        and is_ignored_command(event.get("text", ""), ignore_prefixes)
    ):
        return False
    return True


def chat_events(
    events: Iterable[dict],
    ignore_prefixes: tuple[str, ...] = DEFAULT_IGNORE_PREFIXES,
) -> list[dict]:
    return [e for e in events if is_chat_event(e, ignore_prefixes)]


def is_conversation_event(item: dict) -> bool:
    """True for a line in a channel or a DM, as opposed to CTCP records and state."""
    return item["pk"].startswith((CHAN_PREFIX, PRIV_PREFIX)) and item["sk"].startswith(
        EVENT_PREFIX
    )


def sk_of(event: dict) -> str:
    return event["sk"]


def epoch_of(sk: str) -> float:
    return datetime.fromisoformat(sk.split("#")[1]).timestamp()


def local_time(config: Config, epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, config.zone).replace(tzinfo=None)
