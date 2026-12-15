"""Camosur's share of a room's talk against the spread of each person's share."""

import statistics
from collections import Counter
from typing import NamedTuple

from camosur.brain.lines import HUMAN_KINDS, chat_events
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold

SHARE_SECONDS = 7 * 86400  # one week, so each weekday counts once


class Share(NamedTuple):
    bot: float
    median: float
    low: float
    high: float
    people: int


def room_share(events: list[dict]) -> Share:
    """Camosur's fraction of the chat lines, the median and quartiles of each person's
    fraction, and how many people spoke. Only people with a line count."""
    lines = [e for e in chat_events(events) if e["kind"] in HUMAN_KINDS]
    bot = sum(1 for e in lines if e.get("self"))
    people = Counter(casefold(nick_of(e["source"])) for e in lines if not e.get("self"))
    total = bot + sum(people.values())
    if not total:
        return Share(0.0, 0.0, 0.0, 0.0, 0)
    shares = [count / total for count in people.values()]
    if not shares:
        return Share(bot / total, 0.0, 0.0, 0.0, 0)
    low, median, high = statistics.quantiles(shares, n=4, method="inclusive")
    return Share(bot / total, median, low, high, len(shares))
