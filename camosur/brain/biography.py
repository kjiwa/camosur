"""What camosur may remember about itself: which proposed facts are kept, and for how long."""

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import date

from camosur.brain import lines, memory
from camosur.brain.transport import fold as casefold

ABOUT, LATELY = "about", "lately"
SAID, LIVED = "said", "lived"
MAX_CHARS = 2000  # Letta's default persona block (Packer et al. 2023)
LATELY_DAYS = 14  # the follow-up horizon in reflect/prompts.py
MAX_LATELY = 5  # the cap on life notes per person per channel in reflect/revise.py

_HYPOTHETICAL = re.compile(r"\bif i\b", re.IGNORECASE)


@dataclass(frozen=True)
class Fact:
    id: int
    kind: str
    text: str
    said: str  # YYYY-MM-DD
    told: tuple[str, ...]  # the channels it was said in, empty when only imagined
    source: str


@dataclass(frozen=True)
class Proposal:
    kind: str
    text: str
    source: str
    evidence: str = ""
    replaces: int | None = None
    told: tuple[str, ...] = ()  # set by `admit`


@dataclass(frozen=True)
class Admission:
    add: tuple[Proposal, ...]
    remove: tuple[int, ...]
    full: int


def screen(
    p: Proposal, own_lines: Sequence[str], room_nicks: Collection[str]
) -> str | None:
    """The reason to drop `p`, or None."""
    if p.kind not in (ABOUT, LATELY) or p.source not in (SAID, LIVED):
        return "kind"
    if not p.text.strip() or len(p.text) > memory.MAX_NOTE_CHARS:
        return "length"
    if reason := _evidence_reason(p, own_lines):
        return reason
    if memory.contains_identifier(p.text):
        return "identifier"
    if lines.names(casefold(p.text), tuple(casefold(n) for n in room_nicks)):
        return "nick"
    return None


def _evidence_reason(p: Proposal, own_lines: Sequence[str]) -> str | None:
    if p.source != SAID:
        return None
    if not memory.is_quote(p.evidence, own_lines):
        return "evidence"
    return "hypothetical" if _HYPOTHETICAL.search(p.evidence) else None


def admit(
    facts: Sequence[Fact], kept: Sequence[Proposal], today: str, channel: str = ""
) -> Admission:
    """What to add and remove for `kept`, proposed from `channel` ("" for a lived one)."""
    about, lately = usable(facts, today)
    stored = [*about, *lately]
    add: list[Proposal] = []
    remove: list[int] = []
    full = 0
    for p in kept:
        if _same(p, add):
            continue
        replaced = _same(p, stored)
        if replaced and not _refreshes(p, replaced, channel):
            continue
        replaced = replaced or _target(p, stored)
        p = replace(p, told=_told_after(p, replaced, channel))
        rest = [f for f in stored if f is not replaced]
        if p.kind == ABOUT and _chars(rest, add) + len(p.text) > MAX_CHARS:
            full += 1
            continue
        if p.kind == LATELY:
            room = _make_room(p, rest, add)
            if room is None:
                continue
            rest, add, evicted = room
            remove += evicted
        if replaced:
            remove.append(replaced.id)
        stored = rest
        add.append(p)
    return Admission(tuple(add), tuple(remove), full)


def usable(facts: Sequence[Fact], today: str) -> tuple[list[Fact], list[Fact]]:
    """The `about` facts, and the `lately` facts still young enough to mention."""
    about = [f for f in facts if f.kind == ABOUT]
    lately = [f for f in facts if f.kind == LATELY and _age(f, today) <= LATELY_DAYS]
    return about, lately


def _age(fact: Fact, today: str) -> int:
    return (date.fromisoformat(today) - date.fromisoformat(fact.said)).days


def _same[T: (Fact, Proposal)](p: Proposal, among: Sequence[T]) -> T | None:
    text = casefold(p.text)
    return next(
        (x for x in among if x.kind == p.kind and casefold(x.text) == text), None
    )


def _refreshes(p: Proposal, same: Fact, channel: str) -> bool:
    """Saying a passing fact again renews it, and saying any fact in a room that has not
    heard it records that room."""
    return p.source == SAID and (p.kind == LATELY or channel not in same.told)


def _told_after(p: Proposal, replaced: Fact | None, channel: str) -> tuple[str, ...]:
    if p.source == LIVED:
        return ()
    heard = replaced.told if replaced else ()
    return tuple(dict.fromkeys((*heard, *([channel] if channel else []))))


def _target(p: Proposal, stored: Sequence[Fact]) -> Fact | None:
    """The fact `p` corrects. What was imagined never corrects what was said."""
    found = next((f for f in stored if f.id == p.replaces and f.kind == p.kind), None)
    if found and p.source == LIVED and found.source == SAID:
        return None
    return found


def _chars(stored: list[Fact], add: list[Proposal]) -> int:
    return sum(len(x.text) for x in (*stored, *add) if x.kind == ABOUT)


def _make_room(
    p: Proposal, stored: list[Fact], add: list[Proposal]
) -> tuple[list[Fact], list[Proposal], list[int]] | None:
    """`stored` and `add` with room for one more `lately`, and the ids evicted for it;
    None when only said facts fill the cap and `p` was imagined."""
    held = sorted((f for f in stored if f.kind == LATELY), key=lambda f: (f.said, f.id))
    new = [x for x in add if x.kind == LATELY]
    if len(held) + len(new) < MAX_LATELY:
        return stored, add, []
    # A stable sort: within a source, the oldest stored goes before this batch's.
    victim = min([*held, *new], key=lambda x: x.source != LIVED)
    if p.source == LIVED and victim.source == SAID:
        return None
    if isinstance(victim, Fact):
        return [f for f in stored if f is not victim], add, [victim.id]
    return stored, [x for x in add if x is not victim], []
