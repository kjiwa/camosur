"""Reads a restored database into one window per channel, without writing to it."""

import re
from datetime import timedelta
from pathlib import Path

from camosur.brain.lines import HUMAN_KINDS, chat_events, spoken_from
from camosur.brain.review.detect import Window
from camosur.brain.review.share import SHARE_SECONDS
from camosur.brain.rhythm import rhythm_of
from camosur.brain.transport import display_name as nick_of
from camosur.shared.keys import (
    CHAN_PREFIX,
    DROPPED_PREFIX,
    EVENT_PREFIX,
    SELF,
    TURN_PREFIX,
    iso,
    split_pk,
)
from camosur.shared.sqlite import Db

DURATION = re.compile(r"([1-9]\d{0,3})([mhd])")
DURATION_UNITS = {
    "m": timedelta(minutes=1),
    "h": timedelta(hours=1),
    "d": timedelta(days=1),
}


def parse_since(text: str) -> timedelta:
    found = DURATION.fullmatch(text)
    if not found:
        raise ValueError(
            f"--since {text!r}: use a number and m, h or d, like 30m, 24h or 7d"
        )
    return int(found[1]) * DURATION_UNITS[found[2]]


def open_db(path: str) -> Db:
    """Opens an existing database; a missing file is an error, not a new empty one."""
    if not Path(path).is_file():
        raise FileNotFoundError(path)
    return Db(path)


def read(db: Db, since: float, until: float) -> tuple[list[Window], list[dict]]:
    """A window per joined channel and the drafts the guard dropped, from `since` or from a
    week before `until` when that is earlier, for the share."""
    start = iso(min(since, until - SHARE_SECONDS))
    windows = [
        _window(db, item["pk"], start)
        for item in db.with_pk_prefix(CHAN_PREFIX, "META")
    ]
    drops = db.between(SELF, f"{DROPPED_PREFIX}{start}", f"{DROPPED_PREFIX}~")
    return windows, drops


def _window(db: Db, pk: str, start: str) -> Window:
    items = db.between(pk, f"{EVENT_PREFIX}{start}", f"{EVENT_PREFIX}~")
    events = [e for e in chat_events(items) if e["kind"] in HUMAN_KINDS]
    turns = db.between(pk, f"{TURN_PREFIX}{start}", f"{TURN_PREFIX}~")
    nicks = tuple(sorted({nick_of(e["source"]) for e in events if e.get("self")}))
    rhythm = rhythm_of(db.get(pk, "STATE") or {})
    spoken = spoken_from(lambda: db.first_lines(pk))
    return Window(*split_pk(pk), events, turns, nicks, rhythm, spoken)
