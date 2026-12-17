import pytest

from camosur.brain import regard
from camosur.brain.regard import Appraisal, Regard

DAY = 86400.0
NOW = 1_000_000_000.0
CHANNEL = "CHANNEL#net#room"


def _chats(first: float, last: float, per_day: int = 2) -> list[tuple[float, str]]:
    """Ages in days of `per_day` talk exchanges a day, from `first` down to `last`."""
    days = int(first - last) + 1
    return [
        (first - day - slot / per_day, "talk")
        for day in range(days)
        for slot in range(per_day)
    ]


def _later(events: list[tuple[float, str]], days: float):
    return [(age + days, kind) for age, kind in events]


FORTNIGHT = _chats(15, 2)
THEN_INSULTED = [*FORTNIGHT, (0.2, "putdown"), (0.1, "stop")]

HOSTILE_FORTNIGHT = [(7 + day * 1.4, "putdown") for day in range(10)]

# (label, ages in days before now and kinds, distant, wry); rows follow the plan
TIMELINES = [
    ("1 stranger, one stop, 6 days on", [(6, "stop")], True, False),
    ("2 the same, 30 days on", [(30, "stop")], False, False),
    ("3 stranger, stop and put-down", [(3, "stop"), (2.9, "putdown")], True, True),
    ("4 fortnight of chat, put-down and ignore", THEN_INSULTED, True, False),
    ("5 row 4, 7 days on", _later(THEN_INSULTED, 7), True, False),
    ("6 row 4, 21 days on", _later(THEN_INSULTED, 21), False, False),
    ("7 regular, ribbing", _chats(15, 0.5), False, False),
    (
        "8 three polite stops in a week",
        [(6, "stop"), (3, "stop"), (0.5, "stop")],
        True,
        False,
    ),
    (
        "9 regular puts it down three times and keeps talking",
        [
            *_chats(15, 0.5),
            (12, "putdown"),
            (6, "putdown"),
            (1, "putdown"),
        ],
        False,
        True,
    ),
    (
        "10 regular, put-down, then sorry",
        [*FORTNIGHT, (1.0, "putdown"), (0.5, "sorry")],
        False,
        False,
    ),
    (
        "11 stranger, stop, then sorry",
        [(2, "stop"), (1.5, "sorry")],
        False,
        False,
    ),
    (
        "12 stranger, stop, then three chats over four days",
        [(4, "stop"), (3, "talk"), (2, "talk"), (1, "talk")],
        False,
        False,
    ),
    (
        "13 regular, one put-down",
        [*_chats(15, 1), (0.5, "putdown")],
        False,
        False,
    ),
    ("14 stranger, one put-down", [(1, "putdown")], True, True),
    ("15 row 14, 30 days on", [(30, "putdown")], False, False),
    ("16 ten put-downs in a fortnight, 7 days on", HOSTILE_FORTNIGHT, True, True),
    (
        "17 ten put-downs in a fortnight, 30 days on",
        _later(HOSTILE_FORTNIGHT, 23),
        False,
        False,
    ),
]


def _appraisals(events: list[tuple[float, str]]) -> list[Appraisal]:
    ordered = sorted(events, key=lambda e: -e[0])
    return [Appraisal(NOW - age * DAY, kind, CHANNEL) for age, kind in ordered]


@pytest.mark.parametrize(
    ("events", "distant", "wry"),
    [row[1:] for row in TIMELINES],
    ids=[row[0] for row in TIMELINES],
)
def test_labelled_timelines(events, distant, wry):
    stance = regard.stance(regard.fold(_appraisals(events), NOW))

    assert (stance.distant, stance.wry) == (distant, wry)


def test_no_appraisals_is_a_neutral_default():
    assert regard.fold([], NOW) == Regard(0.0, 0.0)
    assert regard.stance(Regard(0.0, 0.0)) == regard.Stance(False, False)


def test_sorry_voids_the_newest_earlier_slight_not_a_later_one():
    sorry_after = _appraisals([(3, "putdown"), (2, "sorry")])
    sorry_before = _appraisals([(3, "sorry"), (2, "putdown")])

    assert (
        regard.fold(sorry_after, NOW).welcome > regard.fold(sorry_before, NOW).welcome
    )


def test_sorry_voids_only_one_slight():
    two = _appraisals([(5, "stop"), (4, "stop"), (3, "sorry")])
    one = _appraisals([(5, "stop"), (3, "sorry")])

    assert regard.fold(two, NOW).welcome < regard.fold(one, NOW).welcome


def test_goodwill_is_capped():
    chatty = _appraisals(_chats(30, 0, per_day=20))

    assert regard.fold(chatty, NOW).welcome == regard.WELCOME_CAP
    assert regard.fold(chatty, NOW).warmth <= regard.WARMTH_CAP


def test_evidence_has_a_row_per_kind():
    assert set(regard.EVIDENCE) == {"putdown", "stop", "sorry", "warm", "talk"}


def test_a_hostile_history_is_floored():
    folded = regard.fold(_appraisals(HOSTILE_FORTNIGHT), NOW - 7 * DAY)

    assert folded.welcome >= regard.WELCOME_FLOOR
    assert folded.warmth >= regard.WARMTH_FLOOR
