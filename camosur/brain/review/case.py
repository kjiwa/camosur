"""Eval cases built from a saved moment: a flag, or a review finding."""

from camosur.brain.transport import display_name as nick_of
from camosur.shared.events import SAY


def through_anchor(events: list[dict], anchor_sk: str) -> list[dict]:
    """`events` up to the one keyed `anchor_sk`; all of them when none is."""
    if anchor_sk:
        for i, ev in enumerate(events):
            if ev.get("sk") == anchor_sk:
                return events[: i + 1]
    return events


def split_own_tail(events: list[dict]) -> tuple[list[dict], list[str]]:
    """`events` less camosur's own closing lines, and the text of those lines."""
    end = len(events)
    while end and events[end - 1].get("self"):
        end -= 1
    return events[:end], [ev["text"] for ev in events[end:]]


def unanswered_count(events: list[dict]) -> int:
    count = 0
    for ev in reversed(events):
        if ev.get("self"):
            break
        count += 1
    return count


def case_line(event: dict) -> dict:
    entry: dict = {
        "nick": nick_of(event.get("source", "")),
        "text": event.get("text", ""),
    }
    if event.get("kind") and event["kind"] != SAY:
        entry["kind"] = event["kind"]
    if event.get("self"):
        entry["self"] = True
    return entry


def build_case(item: dict, slug: str) -> dict:
    """Converts a saved flag item into an eval case dict."""
    flagged = through_anchor(list(item.get("events", ())), item.get("anchor_sk", ""))
    events, was = split_own_tail(flagged)
    case: dict = {
        "name": slug,
        "routes": ["banter"],
        "kind": "sample",
        "channel": item.get("channel", ""),
        "is_dm": False,
        "transcript": [case_line(ev) for ev in events],
        "focus": max(unanswered_count(events), 1),
        "people": [],
        "note": item.get("note", ""),
        "want": "",
        "expect": {"reply": True},
    }
    if was:
        case["was"] = was
    return case
