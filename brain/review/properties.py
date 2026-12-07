"""The human-likeness properties a review checks, each with the sentence that names it."""

import hashlib
import json
from typing import NamedTuple


class Property(NamedTuple):
    name: str
    about: str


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
    ),
    Property(
        UNHEARD_STREAK,
        "spoke again on a chance roll in the same thread with no line for it in between",
    ),
    Property(
        TALKED_OVER,
        "cut in between two lines of one person's burst, before they had paused",
    ),
    Property(
        HUSH_IGNORED,
        "spoke on a chance roll after being told to hush, with no one naming it since",
    ),
    Property(REPEAT, "said a line it had already said in the lines it was shown"),
    Property(GUARD_DROP, "drafted a line the guard dropped"),
    Property(
        SAMPLE,
        "a bot turn picked at random, to find what no detector names",
    ),
)
ABOUT = {p.name: p.about for p in PROPERTIES}


def rubric_hash() -> str:
    """Identifies the property table a run was measured against."""
    return hashlib.sha256(json.dumps(PROPERTIES).encode()).hexdigest()
