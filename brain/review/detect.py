"""Detectors: the moments of a channel's window that a person in the room would call a slip.
Each reads lines and stored turns and returns the lines it flags."""

from itertools import pairwise
from typing import NamedTuple

from brain.context import MAX_EVENTS
from brain.lines import OTHER, SELF, audience, epoch_of, names
from brain.review.properties import (
    ANSWERED_OTHER,
    GUARD_DROP,
    HUSH_IGNORED,
    REPEAT,
    TALKED_OVER,
    UNHEARD_STREAK,
)
from brain.rhythm import Rhythm
from brain.transport import display_name as nick_of
from brain.transport import fold as casefold
from brain.turn.reply import same_text


class Window(NamedTuple):
    """One channel's human lines and camosur's own, oldest first, with the turns decided on them."""

    network: str
    channel: str
    events: list[dict]
    turns: list[dict]
    nicks: tuple[str, ...]
    rhythm: Rhythm

    @property
    def key(self) -> str:
        """Names the channel across networks: `efnet/#lobby`."""
        return f"{self.network}/{self.channel}"


class Hit(NamedTuple):
    property: str
    anchor_sk: str
    draft: str = ""


def _spoke(turn: dict) -> bool:
    return turn.get("said", 0) > 0


def _rolled(turn: dict) -> bool:
    """True for a turn that took a chance rule's roll; a lost roll is `pass`."""
    return "chance" in turn and turn["action"] != "pass"


def first_reply(window: Window, turn: dict) -> dict | None:
    """The first line of camosur's after the newest line `turn` heard."""
    if not turn.get("anchor_sk"):
        return None
    return next(
        (e for e in window.events if e.get("self") and e["sk"] > turn["anchor_sk"]),
        None,
    )


def _replies(window: Window) -> list[tuple[dict, dict]]:
    """Each turn that spoke with the line it began with."""
    pairs = ((t, first_reply(window, t)) for t in window.turns if _spoke(t))
    return [(turn, reply) for turn, reply in pairs if reply]


def _between(window: Window, low: str, high: str) -> list[dict]:
    return [e for e in window.events if low < e["sk"] < high]


def answered_other(window: Window) -> list[Hit]:
    """Replies to a line for another person who had already answered it."""
    hits = []
    for turn, reply in _replies(window):
        anchor = next((e for e in window.events if e["sk"] == turn["anchor_sk"]), None)
        if anchor is None:
            continue
        meant = audience(anchor, window.events, window.nicks, window.rhythm)
        if meant.kind == OTHER and any(
            not e.get("self") and casefold(nick_of(e["source"])) == casefold(meant.nick)
            for e in _between(window, anchor["sk"], reply["sk"])
        ):
            hits.append(Hit(ANSWERED_OTHER, reply["sk"]))
    return hits


def _landed(window: Window, low: dict, high: dict) -> bool:
    """True when a line between the two named camosur."""
    return any(
        not e.get("self")
        and audience(e, window.events, window.nicks, window.rhythm).kind == SELF
        for e in _between(window, low["sk"], high["sk"])
    )


def unheard_streak(window: Window) -> list[Hit]:
    """Chance-rule replies that follow an earlier reply within the thread window with no line for camosur between."""
    hits = []
    for (_, before), (turn, after) in pairwise(_replies(window)):
        close = epoch_of(after["sk"]) - epoch_of(before["sk"]) <= window.rhythm.thread
        if (
            _rolled(turn)
            and after["sk"] > before["sk"]
            and close
            and not _landed(window, before, after)
        ):
            hits.append(Hit(UNHEARD_STREAK, after["sk"]))
    return hits


def talked_over(window: Window) -> list[Hit]:
    """A line sent inside a speaker's pause, which that speaker then carried on past."""
    hits = []
    for before, line, after in zip(
        window.events, window.events[1:], window.events[2:], strict=False
    ):
        if before.get("self") or not line.get("self") or after.get("self"):
            continue
        same_speaker = casefold(nick_of(before["source"])) == casefold(
            nick_of(after["source"])
        )
        # settle: the p75 same-speaker gap; settle_cap: p90 (brain/rhythm.py).
        paused = epoch_of(line["sk"]) - epoch_of(before["sk"]) < window.rhythm.settle
        resumed = (
            epoch_of(after["sk"]) - epoch_of(line["sk"]) <= window.rhythm.settle_cap
        )
        if same_speaker and paused and resumed:
            hits.append(Hit(TALKED_OVER, line["sk"]))
    return hits


def _named_between(window: Window, low: str, high: str) -> bool:
    """True when a line by someone else names camosur between the two sort keys' times."""
    return any(
        not e.get("self")
        and names(e["text"], window.nicks)
        and epoch_of(low) < epoch_of(e["sk"]) < epoch_of(high)
        for e in window.events
    )


def hush_ignored(window: Window) -> list[Hit]:
    """Chance-rule replies while a `hushed` turn stands that no line has lifted by naming camosur."""
    hits = []
    hushed_at = None
    for turn in sorted(window.turns, key=lambda t: t["sk"]):
        if hushed_at and _named_between(window, hushed_at, turn["sk"]):
            hushed_at = None
        if turn["action"] == "hushed":
            hushed_at = hushed_at or turn["sk"]
        elif hushed_at and _spoke(turn) and _rolled(turn):
            if reply := first_reply(window, turn):
                hits.append(Hit(HUSH_IGNORED, reply["sk"]))
    return hits


def repeat(window: Window) -> list[Hit]:
    """Lines already said among the lines the model was shown, as the reply screen reads them."""
    hits = []
    for i, line in enumerate(window.events):
        if not line.get("self"):
            continue
        shown = window.events[max(0, i - MAX_EVENTS) : i]
        said = {same_text(e["text"]) for e in shown if e.get("self")}
        if same_text(line["text"]) in said:
            hits.append(Hit(REPEAT, line["sk"]))
    return hits


def guard_drop(drops: list[dict]) -> list[Hit]:
    """One hit per draft the guard dropped; drafts are kept without a channel."""
    return [Hit(GUARD_DROP, d["sk"], d["text"]) for d in drops]
