"""Code rules applied to the model's JSON: what notes and follow-ups may be kept."""

import json
import re
from collections import defaultdict
from collections.abc import Collection, Sequence
from datetime import date, timedelta

from camosur.brain import biography, identity, lines, memory
from camosur.brain.reflect import log_drop
from camosur.brain.reflect.model import (
    Followup,
    Memory,
    MomentProposal,
    Person,
    Revised,
    Revision,
)
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold

MAX_STYLE = 5
MAX_LIFE = 5
MAX_LIFE_TOTAL = 10
NEW_FOLLOWUPS = 2
OPEN_FOLLOWUPS = 3
DUE_DAYS = (1, 14)


_FENCE = re.compile(r"^\s*```[A-Za-z]*\s*|\s*```\s*$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
# A moment opens with what was done ("insisted ..."), so a bit is never stored as a claim.
_PAST_TENSE = re.compile(
    r"(?:(?!(?:jared|alfred|wilfred|winifred|ahmed|mohammed|hundred|sacred|naked|wicked|hatred)\b)"
    r"\w{3,}(?<!e)ed|agreed|lied|owed|used|tied|died|freed"
    r"|said|told|swore|made|kept|held|ran|won|lost|bet|drew|sang|wrote|took|gave"
    r"|got|went|fought|found|thought|brought|put)\b",
    re.IGNORECASE,
)


def sanitize_note(text: str) -> str:
    return " ".join(_CONTROL.sub(" ", text).split())


def said_by_nick(lines: list[dict]) -> dict[str, list[str]]:
    """Casefolded nick -> the texts that nick said."""
    said: dict[str, list[str]] = defaultdict(list)
    for event in lines:
        said[casefold(nick_of(event["source"]))].append(event["text"])
    return said


def revise(
    text: str,
    people: list[Person],
    today: date,
    said: dict[str, list[str]],
    own_nicks: tuple[str, ...] = (),
) -> Revision | None:
    """Applies the code rules to the model's notes; None when they are not usable JSON.

    `said` maps casefolded nicks to the lines they said; a style note naming one of
    `own_nicks` is about how the person treats the persona, which is regard's to keep.
    """
    data = parse_object(text)
    if data is None:
        return None
    by_nick = _by_nick(people)
    revised: dict[str, Revised] = {}
    dropped = 0
    for entry in _list(data.get("people")):
        person = by_nick.get(casefold(str(_entry_nick(entry))))
        if person is None:
            log_drop("person", "unknown")
            dropped += 1
            continue
        revised[person.nick], lost = _revise_person(
            entry, person, today, said.get(casefold(person.nick), []), own_nicks
        )
        dropped += lost
    room_note, lost_room = _revise_room(data)
    return Revision(revised, dropped + lost_room, room_note)


def remember(
    text: str,
    people: list[Person],
    said: dict[str, list[str]],
    own: Sequence[str],
    room_nicks: Collection[str],
    known: Sequence[biography.Fact] = (),
) -> Memory | None:
    """Applies the code rules to the model's facts and moments; None when they are not
    usable JSON. `own` is the persona's own lines, `known` the facts it was shown."""
    data = parse_object(text)
    if data is None:
        return None
    facts, facts_dropped = _revise_facts(data, own, room_nicks, known)
    moments, moments_dropped = _moments(data, _by_nick(people), said, room_nicks)
    return Memory(facts, facts_dropped, moments, moments_dropped)


def _by_nick(people: list[Person]) -> dict[str, Person]:
    return {casefold(p.nick): p for p in people}


def _revise_facts(
    data: dict,
    own: Sequence[str],
    room_nicks: Collection[str],
    known: Sequence[biography.Fact],
) -> tuple[tuple[biography.Proposal, ...], int]:
    by_id = {f.id: f for f in known}
    kept: list[biography.Proposal] = []
    lost = 0
    for item in _list(data.get("self")):
        proposal = _proposal(item, by_id)
        reason = biography.screen(proposal, own, room_nicks) if proposal else "invalid"
        if reason:
            log_drop("fact", reason)
            lost += 1
        else:
            kept.append(proposal)
    return tuple(kept), lost


def _proposal(item, by_id: dict[int, biography.Fact]) -> biography.Proposal | None:
    """The fact `item` proposes; one given as `again` is the known fact, said tonight."""
    if not isinstance(item, dict):
        return None
    evidence, replaces = item.get("evidence"), item.get("replaces")
    evidence = evidence if isinstance(evidence, str) else ""
    if "again" in item:
        again = item["again"]
        told = by_id.get(again) if type(again) is int else None
        return told and biography.Proposal(
            told.kind, told.text, biography.SAID, evidence, told.id
        )
    if not isinstance(item.get("text"), str):
        return None
    return biography.Proposal(
        kind=str(item.get("kind", biography.ABOUT)),
        text=sanitize_note(item["text"]),
        source=biography.SAID,
        evidence=evidence,
        replaces=replaces if type(replaces) is int else None,
    )


def _revise_room(data: dict) -> tuple[str | None, int]:
    if "room" not in data:
        return None, 0
    raw = data["room"]
    if not isinstance(raw, str):
        log_drop("room", "invalid")
        return None, 1
    cleaned = sanitize_note(raw)
    if not cleaned:
        return "", 0
    if reason := _style_reason(cleaned):
        log_drop("room", reason)
        return None, 1
    return cleaned, 0


def _entry_nick(entry) -> str:
    return entry.get("nick", "") if isinstance(entry, dict) else ""


def parse_object(text: str) -> dict | None:
    try:
        data = json.loads(_FENCE.sub("", text))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _revise_person(
    entry: dict,
    person: Person,
    today: date,
    said: list[str],
    own_nicks: tuple[str, ...],
) -> tuple[Revised, int]:
    def style_reason(text: str) -> str | None:
        if lines.names(casefold(text), own_nicks):
            return "attitude"
        return _style_reason(text)

    style, lost = _screened(
        "style", _texts(entry, "style", person.style), MAX_STYLE, style_reason
    )
    if person.confidence != identity.CERTAIN:
        return Revised(style, [], []), lost + _refused(entry)
    quotes = _verified(entry, said)
    verified = bool(quotes)
    stored = {casefold(t) for t in person.life}

    def life_reason(text: str) -> str | None:
        if not verified and casefold(text) not in stored:
            return "evidence"
        return _text_reason(text)

    life, lost_life = _screened(
        "life", _texts(entry, "life", person.life), MAX_LIFE, life_reason
    )
    followups, lost_followups = _followups(entry, person.followups, today, verified)
    revised = Revised(style, life, followups, tuple(quotes))
    return revised, lost + lost_life + lost_followups


def _moments(
    data: dict,
    by_nick: dict[str, Person],
    said: dict[str, list[str]],
    room_nicks: Collection[str],
) -> tuple[dict[str, tuple[MomentProposal, ...]], int]:
    kept: dict[str, tuple[MomentProposal, ...]] = {}
    lost = 0
    for item in _list(data.get("moments")):
        person = by_nick.get(casefold(str(_entry_nick(item))))
        proposal = (
            _moment(item, said.get(casefold(person.nick), [])) if person else None
        )
        reason = _moment_reason(proposal, person, room_nicks)
        if reason:
            log_drop("moment", reason)
            lost += 1
        else:
            kept[person.nick] = (*kept.get(person.nick, ()), proposal)
    return kept, lost


def _moment(item, said: list[str]) -> MomentProposal | None:
    if not isinstance(item, dict):
        return None
    if type(item.get("again")) is int:
        return MomentProposal(again=item["again"])
    raw = item.get("text")
    text = sanitize_note(raw) if isinstance(raw, str) else ""
    return MomentProposal(text, tuple(_verified(item, said))) if text else None


def _moment_reason(
    proposal: MomentProposal | None, person: Person | None, room_nicks: Collection[str]
) -> str | None:
    if person is None or proposal is None:
        return _unreadable(person)
    if person.confidence != identity.CERTAIN:
        return "uncertain"
    if proposal.again is not None:
        return None if 1 <= proposal.again <= len(person.moments) else "again"
    if not proposal.evidence:
        return "evidence"
    if reason := _style_reason(proposal.text):
        return reason
    return _attribution_reason(proposal.text, person, room_nicks)


def _attribution_reason(
    text: str, person: Person, room_nicks: Collection[str]
) -> str | None:
    if not _opens_with_a_deed(text, room_nicks):
        return "unattributed"
    others = {casefold(n) for n in room_nicks} - {casefold(person.nick)}
    return "nick" if lines.names(casefold(text), tuple(others)) else None


def _unreadable(person: Person | None) -> str:
    uncertain = person is not None and person.confidence != identity.CERTAIN
    return "uncertain" if uncertain else "invalid"


def _opens_with_a_deed(text: str, room_nicks: Collection[str]) -> bool:
    first = casefold(text.split()[0])
    nick = first in {casefold(n) for n in room_nicks}
    return not nick and _PAST_TENSE.match(text) is not None


def _refused(entry: dict) -> int:
    lost = 0
    for key, kind in (("life", "life"), ("followups", "followup")):
        for _ in _list(entry.get(key)):
            log_drop(kind, "uncertain")
            lost += 1
    return lost


def _verified(entry: dict, said: list[str]) -> list[str]:
    """The quoted evidence strings that appear in one of the person's own lines."""
    quotes = [q.strip() for q in _list(entry.get("evidence")) if isinstance(q, str)]
    return [q for q in quotes if memory.is_quote(q, said)]


def _texts(entry: dict, key: str, current: list[str]) -> list[str]:
    """The model's strings, or `current` when it left the list out."""
    if not isinstance(entry.get(key), list):
        return current
    cleaned = (sanitize_note(x) for x in entry[key] if isinstance(x, str))
    return [c for c in cleaned if c]


def _text_reason(text: str) -> str | None:
    if len(text) > memory.MAX_NOTE_CHARS:
        return "length"
    return "identifier" if memory.contains_identifier(text) else None


def _style_reason(text: str) -> str | None:
    return _text_reason(text) or ("life-topic" if memory.is_life_topic(text) else None)


def _screened(
    kind: str, texts: list[str], limit: int, reason_for
) -> tuple[list[str], int]:
    kept: list[str] = []
    lost = 0
    for text in texts:
        if casefold(text) in {casefold(k) for k in kept}:
            continue
        reason = reason_for(text) or ("cap" if len(kept) >= limit else None)
        if reason:
            log_drop(kind, reason)
            lost += 1
        else:
            kept.append(text)
    return kept, lost


def _followups(
    entry: dict, current: list[str], today: date, verified: bool
) -> tuple[list[Followup], int]:
    """Open ones the model repeats stay; new ones need evidence and a date, and are capped."""
    if not isinstance(entry.get("followups"), list):
        return [Followup(text, "") for text in current], 0
    open_ = {casefold(text) for text in current}
    kept: list[Followup] = []
    new: list[Followup] = []
    lost = 0
    for item in entry["followups"]:
        raw_text = item.get("text") if isinstance(item, dict) else None
        due = _due(item.get("due"), today) if isinstance(item, dict) else None
        text = sanitize_note(raw_text) if isinstance(raw_text, str) else ""
        reason = _followup_reason(text, due, open_, verified)
        if reason:
            log_drop("followup", reason)
            lost += 1
        elif casefold(text) in open_:
            kept.append(Followup(text, due or ""))
        else:
            new.append(Followup(text, due))
    room = max(0, min(NEW_FOLLOWUPS, OPEN_FOLLOWUPS - len(kept)))
    for _ in new[room:]:
        log_drop("followup", "cap")
    return kept + new[:room], lost + len(new) - len(new[:room])


def _followup_reason(
    text: str, due: str | None, open_: set[str], verified: bool
) -> str | None:
    if not text:
        return "invalid"
    if reason := _text_reason(text):
        return reason
    if casefold(text) in open_:
        return None
    if due is None:
        return "due"
    return None if verified else "evidence"


def _due(value, today: date) -> str | None:
    try:
        due = date.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    low, high = (today + timedelta(days=n) for n in DUE_DAYS)
    return min(max(due, low), high).isoformat()
