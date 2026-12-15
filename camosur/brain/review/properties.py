"""The human-likeness properties a review checks, each with the sentence that names it."""

import hashlib
import json
from typing import NamedTuple


class Property(NamedTuple):
    name: str
    about: str
    example: str = ""
    label: str = ""


ANSWERED_OTHER = "answered_other"
UNHEARD_STREAK = "unheard_streak"
TALKED_OVER = "talked_over"
HUSH_IGNORED = "hush_ignored"
REPEAT = "repeat"
GUARD_DROP = "guard_drop"
SAMPLE = "sample"

PROPERTIES = (
    Property(
        ANSWERED_OTHER,
        "answered a line meant for someone else after that person had already answered it",
        "bob asks grace for the log, grace pastes it, then the bot answers bob as if no one had.",
        label="answered a line meant for someone else",
    ),
    Property(
        UNHEARD_STREAK,
        "spoke again on a chance roll in the same thread with no line for it in between",
        "the bot jokes about the build, no one replies, and a minute later it jokes about the build again.",
        label="spoke again with no reply",
    ),
    Property(
        TALKED_OVER,
        "replied to a person who was mid-burst and not talking to it, before that"
        " person had paused. Only a reply to the bursting person counts: a reply to"
        " anyone else is ordinary crosstalk, wherever it lands",
        'ada tells the room "so then", and before her next line the bot answers her'
        ' with "haha".',
        label="talked over someone",
    ),
    Property(
        HUSH_IGNORED,
        "spoke on a chance roll after being told to hush, with no one naming it since",
        'daVE| says "camosur, hush"; later the bot chimes in on a chance roll and no one has named it since.',
        label="ignored a hush",
    ),
    Property(
        REPEAT,
        "said a line it had already said in the lines it was shown",
        'the bot says "tabs, obviously" and says "tabs, obviously" again a few lines later.',
        label="repeated myself",
    ),
    Property(
        GUARD_DROP,
        "drafted a line the guard dropped",
        label="drafted a line the guard dropped",
    ),
    Property(
        SAMPLE,
        "said something a person in the room would not have said at that moment",
        "the bot answers a question aimed at ada as if it had been asked of it.",
        label="said something off",
    ),
)
ABOUT = {p.name: p.about for p in PROPERTIES}
EXAMPLES = {p.name: p.example for p in PROPERTIES}
LABELS = {p.name: p.label for p in PROPERTIES}


def rubric_hash() -> str:
    """Identifies the property table a run was measured against."""
    return hashlib.sha256(json.dumps(PROPERTIES).encode()).hexdigest()
