"""A room's rhythm: how long a speaker pauses inside a burst, and how far apart the lines of one thread fall."""

import math
from itertools import pairwise
from typing import NamedTuple

from camosur.brain.config import DEFAULT_IGNORE_PREFIXES
from camosur.brain.lines import HUMAN_KINDS, chat_events, epoch_of
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold

SAME_SPEAKER_LIMIT = 129
DIFFERENT_SPEAKER_LIMIT = 3600
SHRINK_SAMPLES = 30


class Rhythm(NamedTuple):
    settle: int
    settle_cap: int
    thread: int
    thread_lines: int


# settle, settle_cap: this deployment's same-speaker gaps (median 21 s, p75 42 s), rounded.
# thread: p99 gap between linked messages in the IRC disentanglement corpus
# (`python -m scripts.corpus`); the p90 (120 s) is a busy-room figure.
# thread_lines: p90 line distance between linked messages, same corpus run.
PRIOR = Rhythm(settle=20, settle_cap=45, thread=840, thread_lines=14)


def rhythm_of(pk_state: dict) -> Rhythm:
    """The rhythm stored for a channel, or `PRIOR` when the tick has not measured it."""
    stored = pk_state.get("rhythm")
    return Rhythm(**stored) if stored else PRIOR


def calibrate(
    events: list[dict],
    prior: Rhythm = PRIOR,
    ignore_prefixes: tuple[str, ...] = DEFAULT_IGNORE_PREFIXES,
) -> Rhythm:
    """The room's rhythm from its lines, each value pulled toward `prior` by how few gaps back it."""
    lines = sorted(
        (
            e
            for e in chat_events(events, ignore_prefixes)
            if e["kind"] in HUMAN_KINDS and not e.get("self")
        ),
        key=lambda e: e["sk"],
    )
    same, different = _gaps(lines)
    settle = _shrunk(_percentile(same, 75), len(same), prior.settle)
    settle_cap = _shrunk(_percentile(same, 90), len(same), prior.settle_cap)
    thread = _shrunk(_percentile(different, 99), len(different), prior.thread)
    return Rhythm(settle, max(settle, settle_cap), thread, prior.thread_lines)


def _gaps(lines: list[dict]) -> tuple[list[float], list[float]]:
    """Gaps between consecutive lines by the same speaker, and by different speakers."""
    same, different = [], []
    for before, after in pairwise(lines):
        gap = epoch_of(after["sk"]) - epoch_of(before["sk"])
        if casefold(nick_of(before["source"])) == casefold(nick_of(after["source"])):
            if gap <= SAME_SPEAKER_LIMIT:
                same.append(gap)
        elif gap <= DIFFERENT_SPEAKER_LIMIT:
            different.append(gap)
    return same, different


def _percentile(values: list[float], pct: int) -> float:
    """Nearest-rank percentile; 0 for no values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(math.ceil(pct / 100 * len(ordered)), 1) - 1]


def _shrunk(room: float, samples: int, prior: int) -> int:
    if samples == 0:
        return prior
    weight = samples + SHRINK_SAMPLES
    log = (
        samples * math.log(max(room, 1.0)) + SHRINK_SAMPLES * math.log(prior)
    ) / weight
    return round(math.exp(log))
