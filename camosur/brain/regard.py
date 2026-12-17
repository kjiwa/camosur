"""What camosur makes of a person: two leaky needles folded from stored appraisals."""

from collections.abc import Mapping, Sequence
from typing import Literal, NamedTuple

Kind = Literal["putdown", "stop", "sorry", "warm", "talk"]

DAY = 86400.0
HALF_LIFE = 14 * DAY  # operator, equals stats.WINDOW_DAYS
# The constants below are calibrated against the test_regard timelines.
E = 3.0  # a stop's cost to welcome, and a put-down's to warmth; warm praise's gain
P = 2.0  # a put-down's cost to welcome
T = 0.1  # what an ordinary exchange adds to warmth
WELCOME_CAP = 2.0
WARMTH_CAP = 2.0
WELCOME_FLOOR = -4.0
WARMTH_FLOOR = -4.0
THRESHOLD = 1.5


class Appraisal(NamedTuple):
    at: float
    kind: Kind
    channel: str


class Effect(NamedTuple):
    welcome: float
    warmth: float


class Regard(NamedTuple):
    welcome: float
    warmth: float


class Stance(NamedTuple):
    distant: bool
    wry: bool


EVIDENCE: Mapping[Kind, Effect] = {
    "talk": Effect(1.0, T),
    "warm": Effect(1.0, E),
    "sorry": Effect(1.0, T),
    "stop": Effect(-E, 0.0),
    "putdown": Effect(-P, -E),
}
SLIGHTS = ("stop", "putdown")


def fold(appraisals: Sequence[Appraisal], now: float) -> Regard:
    """Clipped leaky sums over the appraisals, oldest first, up to `now`."""
    kept = _unvoided(sorted(appraisals, key=lambda a: a.at))
    welcome = warmth = 0.0
    at = kept[0].at if kept else now
    for appraisal in kept:
        keep = 0.5 ** ((appraisal.at - at) / HALF_LIFE)
        effect = EVIDENCE[appraisal.kind]
        welcome = _clip(welcome * keep + effect.welcome, WELCOME_FLOOR, WELCOME_CAP)
        warmth = _clip(warmth * keep + effect.warmth, WARMTH_FLOOR, WARMTH_CAP)
        at = appraisal.at
    keep = 0.5 ** (max(0.0, now - at) / HALF_LIFE)
    return Regard(welcome * keep, warmth * keep)


def stance(regard: Regard) -> Stance:
    return Stance(regard.welcome < -THRESHOLD, regard.warmth < -THRESHOLD)


def _clip(value: float, floor: float, cap: float) -> float:
    return max(floor, min(cap, value))


def _unvoided(ordered: Sequence[Appraisal]) -> list[Appraisal]:
    """A `sorry` takes back the newest slight before it."""
    kept: list[Appraisal] = []
    for appraisal in ordered:
        if appraisal.kind == "sorry":
            for index in range(len(kept) - 1, -1, -1):
                if kept[index].kind in SLIGHTS:
                    del kept[index]
                    break
        kept.append(appraisal)
    return kept
