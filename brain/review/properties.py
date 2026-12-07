"""The human-likeness properties a review checks, each with the sentence that names it."""

import hashlib
import json
from typing import NamedTuple


class Property(NamedTuple):
    name: str
    about: str
    example: str = ""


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
    ),
    Property(
        UNHEARD_STREAK,
        "spoke again on a chance roll in the same thread with no line for it in between",
        "the bot jokes about the build, no one replies, and a minute later it jokes about the build again.",
    ),
    Property(
        TALKED_OVER,
        "cut in between two lines of one person's burst, before they had paused",
        'ada types "so then", and before her next line the bot says "haha".',
    ),
    Property(
        HUSH_IGNORED,
        "spoke on a chance roll after being told to hush, with no one naming it since",
        'daVE| says "camosur, hush"; later the bot chimes in on a chance roll and no one has named it since.',
    ),
    Property(
        REPEAT,
        "said a line it had already said in the lines it was shown",
        'the bot says "tabs, obviously" and says "tabs, obviously" again a few lines later.',
    ),
    Property(GUARD_DROP, "drafted a line the guard dropped"),
    Property(
        SAMPLE,
        "said something a person in the room would not have said at that moment",
        "the bot answers a question aimed at ada as if it had been asked of it.",
    ),
)
ABOUT = {p.name: p.about for p in PROPERTIES}
EXAMPLES = {p.name: p.example for p in PROPERTIES}


def rubric_hash() -> str:
    """Identifies the property table a run was measured against."""
    return hashlib.sha256(json.dumps(PROPERTIES).encode()).hexdigest()
