"""Code rules applied to the model's JSON: what notes and follow-ups may be kept."""

import json
import re
from collections import defaultdict
from datetime import date, timedelta

from camosur.brain import identity, memory
from camosur.brain.reflect.model import Followup, Person, Revised, Revision
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold

MAX_NOTE_CHARS = 120
MIN_EVIDENCE_CHARS = 8
MAX_STYLE = 5
MAX_LIFE = 5
MAX_LIFE_TOTAL = 10
NEW_FOLLOWUPS = 2
OPEN_FOLLOWUPS = 3
DUE_DAYS = (1, 14)


_FENCE = re.compile(r"^\s*```[A-Za-z]*\s*|\s*```\s*$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def _sanitize_note(text: str) -> str:
    return " ".join(_CONTROL.sub(" ", text).split())


def said_by_nick(lines: list[dict]) -> dict[str, list[str]]:
    """Casefolded nick -> the texts that nick said."""
    said: dict[str, list[str]] = defaultdict(list)
    for event in lines:
        said[casefold(nick_of(event["source"]))].append(event["text"])
    return said


def revise(
    text: str, people: list[Person], today: date, said: dict[str, list[str]]
) -> Revision | None:
    """Applies the code rules to the model's JSON; None when it is not usable JSON.

    `said` maps casefolded nicks to the lines they said.
    """
    data = _parse(text)
    if data is None:
        return None
    by_nick = {casefold(p.nick): p for p in people}
    revised: dict[str, Revised] = {}
    dropped = 0
    for entry in _list(data.get("people")):
        person = by_nick.get(casefold(str(_entry_nick(entry))))
        if person is None:
            dropped += 1
            continue
        revised[person.nick], lost = _revise_person(
            entry, person, today, said.get(casefold(person.nick), [])
        )
        dropped += lost
    room_note, lost_room = _revise_room(data)
    return Revision(revised, dropped + lost_room, room_note)


def _revise_room(data: dict) -> tuple[str | None, int]:
    if "room" not in data:
        return None, 0
    raw = data["room"]
    if not isinstance(raw, str):
        return None, 1
    cleaned = _sanitize_note(raw)
    if not cleaned:
        return "", 0
    if _style_ok(cleaned):
        return cleaned, 0
    return None, 1


def _entry_nick(entry) -> str:
    return entry.get("nick", "") if isinstance(entry, dict) else ""


def _parse(text: str) -> dict | None:
    try:
        data = json.loads(_FENCE.sub("", text))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _revise_person(
    entry: dict, person: Person, today: date, said: list[str]
) -> tuple[Revised, int]:
    style, lost = _screened(_texts(entry, "style", person.style), MAX_STYLE, _style_ok)
    if person.confidence != identity.CERTAIN:
        offered = len(_list(entry.get("life"))) + len(_list(entry.get("followups")))
        return Revised(style, [], []), lost + offered
    quotes = _verified(entry, said)
    verified = bool(quotes)
    stored = {casefold(t) for t in person.life}
    life_ok = _text_ok if verified else lambda t: casefold(t) in stored and _text_ok(t)
    life, lost_life = _screened(_texts(entry, "life", person.life), MAX_LIFE, life_ok)
    followups, lost_followups = _followups(entry, person.followups, today, verified)
    revised = Revised(style, life, followups, tuple(quotes))
    return revised, lost + lost_life + lost_followups


def _verified(entry: dict, said: list[str]) -> list[str]:
    """The quoted evidence strings that appear in one of the person's own lines."""
    lines = [casefold(line) for line in said]
    quotes = [q.strip() for q in _list(entry.get("evidence")) if isinstance(q, str)]
    return [
        q
        for q in quotes
        if len(q) >= MIN_EVIDENCE_CHARS and any(casefold(q) in line for line in lines)
    ]


def _texts(entry: dict, key: str, current: list[str]) -> list[str]:
    """The model's strings, or `current` when it left the list out."""
    if not isinstance(entry.get(key), list):
        return current
    cleaned = (_sanitize_note(x) for x in entry[key] if isinstance(x, str))
    return [c for c in cleaned if c]


def _text_ok(text: str) -> bool:
    return len(text) <= MAX_NOTE_CHARS and not memory.contains_identifier(text)


def _style_ok(text: str) -> bool:
    return _text_ok(text) and not memory.is_life_topic(text)


def _screened(texts: list[str], limit: int, ok) -> tuple[list[str], int]:
    kept: list[str] = []
    lost = 0
    for text in texts:
        if casefold(text) in {casefold(k) for k in kept}:
            continue
        if ok(text) and len(kept) < limit:
            kept.append(text)
        else:
            lost += 1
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
        text = _sanitize_note(raw_text) if isinstance(raw_text, str) else ""
        if not text or not _text_ok(text):
            lost += 1
        elif casefold(text) in open_:
            kept.append(Followup(text, due or ""))
        elif due is None or not verified:
            lost += 1
        else:
            new.append(Followup(text, due))
    room = max(0, min(NEW_FOLLOWUPS, OPEN_FOLLOWUPS - len(kept)))
    return kept + new[:room], lost + len(new) - len(new[:room])


def _due(value, today: date) -> str | None:
    try:
        due = date.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    low, high = (today + timedelta(days=n) for n in DUE_DAYS)
    return min(max(due, low), high).isoformat()
