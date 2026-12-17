from dataclasses import replace
from pathlib import Path

import pytest

from camosur.brain.chat import chattiness
from camosur.brain.chat.rules import TICK, TURN, Decision, Situation, decide

README = Path(__file__).parents[3] / "README.md"
LEVEL = chattiness.level(3)
CALM = Situation(
    offline=False,
    here=True,
    addressed=0,
    owed=False,
    status="normal",
    can_summon=True,
    held=False,
    queued=False,
    engaged=False,
    landed=False,
    hushed=False,
    distant=False,
    unwelcome=False,
    audience="room",
    others=0,
    room_question=False,
    late_reply=False,
    caught_up=False,
    level=LEVEL,
)


def when(**facts) -> Situation:
    return replace(CALM, **facts)


TURN_ROWS = [
    ("offline", when(offline=True), Decision("offline")),
    (
        "offline",
        when(offline=True, here=False, addressed=1, status="hard"),
        Decision("offline"),
    ),
    ("away", when(here=False), Decision("away")),
    ("away", when(here=False, addressed=1, owed=True, status="hard"), Decision("away")),
    (
        "away",
        when(here=False, addressed=1, owed=True, can_summon=False),
        Decision("away"),
    ),
    ("hard", when(status="hard"), Decision("hard")),
    ("summon", when(here=False, addressed=1, owed=True), Decision("summon")),
    ("answer", when(owed=True), Decision("answer")),
    ("answer", when(owed=True, hushed=True), Decision("answer")),
    ("hushed", when(hushed=True), Decision("hushed")),
    ("hushed", when(hushed=True, engaged=True, landed=True), Decision("hushed")),
    ("distant", when(distant=True), Decision("distant")),
    (
        "distant",
        when(distant=True, engaged=True, landed=True),
        Decision("distant"),
    ),
    ("answer", when(owed=True, distant=True), Decision("answer")),
    ("hushed", when(hushed=True, distant=True), Decision("hushed")),
    ("quiet", when(status="soft"), Decision("quiet")),
    ("held", when(held=True), Decision("held")),
    ("quiet", when(level=chattiness.level(0)), Decision("quiet")),
    ("queued", when(queued=True), Decision("queued")),
    ("late", when(late_reply=True), Decision("late", 1.0)),
    ("other", when(audience="other"), Decision("other", LEVEL.chime)),
    ("ignored", when(engaged=True), Decision("ignored")),
    (
        "engaged",
        when(engaged=True, landed=True),
        Decision("engaged", LEVEL.engaged),
    ),
    ("unprompted", when(), Decision("unprompted", LEVEL.chime)),
    ("unprompted", when(room_question=True), Decision("unprompted", LEVEL.question)),
]
TICK_ROWS = [
    ("offline", when(offline=True, owed=True), Decision("offline")),
    ("backlog", when(owed=True), Decision("backlog")),
    ("unwelcome", when(unwelcome=True), Decision("unwelcome")),
    ("unwelcome", when(unwelcome=True, caught_up=True), Decision("unwelcome")),
    ("backlog", when(owed=True, unwelcome=True), Decision("backlog")),
    ("catchup", when(), Decision("catchup")),
    ("opener", when(caught_up=True), Decision("opener")),
    ("opener", when(level=chattiness.level(0)), Decision("opener")),
    ("none", when(status="soft"), None),
    ("none", when(held=True), None),
    ("none", when(hushed=True), None),
    ("none", when(hushed=True, caught_up=True), None),
]


@pytest.mark.parametrize(("name", "situation", "expected"), TURN_ROWS)
def test_turn_rule(name, situation, expected):
    assert decide(situation) == expected
    assert expected.action == name


@pytest.mark.parametrize(("name", "situation", "expected"), TICK_ROWS)
def test_tick_rule(name, situation, expected):
    assert decide(situation, TICK) == expected


def test_every_turn_rule_has_a_row():
    assert {r.name for r in TURN} == {name for name, _, _ in TURN_ROWS}


def test_every_tick_rule_has_a_row():
    assert {r.name for r in TICK} == {n for n, _, _ in TICK_ROWS} - {"none"}


def test_hard_budget_beats_owed_lines_when_away():
    away = when(here=False, addressed=1, owed=True, status="hard")
    assert decide(away) == Decision("away")


def test_hard_budget_beats_owed_lines_when_here():
    assert decide(when(owed=True, status="hard")) == Decision("hard")


def test_owed_lines_beat_held_queued_and_engaged():
    busy = when(owed=True, held=True, queued=True, engaged=True)
    assert decide(busy) == Decision("answer")


def test_soft_budget_beats_held():
    assert decide(when(status="soft", held=True)) == Decision("quiet")


def test_held_beats_level_zero():
    assert decide(when(held=True, level=chattiness.level(0))) == Decision("held")


def test_level_zero_beats_queued_and_engaged():
    silent = when(level=chattiness.level(0), queued=True, engaged=True)
    assert decide(silent) == Decision("quiet")


def test_queued_beats_engaged():
    assert decide(when(queued=True, engaged=True)) == Decision("queued")


def test_other_beats_engaged_and_a_room_question():
    other = when(audience="other", engaged=True, landed=True, room_question=True)
    assert decide(other) == Decision("other", LEVEL.chime)


def test_a_line_for_another_nick_is_not_engaged_without_the_other_rule_applying():
    assert decide(when(audience="other", queued=True)) == Decision("queued")
    assert decide(when(audience="other", held=True)) == Decision("held")
    quiet = when(audience="other", level=chattiness.level(0))
    assert decide(quiet) == Decision("quiet")


def test_engaged_beats_a_room_question():
    engaged = when(engaged=True, landed=True, room_question=True)
    assert decide(engaged) == Decision("engaged", LEVEL.engaged)


def test_ignored_beats_other_and_a_room_question():
    ignored = when(engaged=True, audience="other", room_question=True)
    assert decide(ignored) == Decision("ignored")
    assert decide(when(engaged=True, room_question=True)) == Decision("ignored")


def test_ignored_does_not_apply_once_a_line_landed_or_the_window_expired():
    assert decide(when(engaged=True, landed=True)).action == "engaged"
    assert decide(when(engaged=False)).action == "unprompted"


def test_queued_beats_ignored():
    assert decide(when(queued=True, engaged=True)) == Decision("queued")


@pytest.mark.parametrize(
    ("facts", "action"),
    [
        ({"hushed": True}, "hushed"),
        ({"status": "soft"}, "quiet"),
        ({"held": True}, "held"),
        ({"level": chattiness.level(0)}, "quiet"),
        ({"queued": True}, "queued"),
    ],
)
def test_what_silences_camosur_beats_a_late_reply(facts, action):
    assert decide(when(late_reply=True, **facts)) == Decision(action)


@pytest.mark.parametrize(
    "facts",
    [
        {"engaged": True},
        {"audience": "other"},
        {"engaged": True, "landed": True},
        {"room_question": True},
    ],
)
def test_a_late_reply_beats_every_roll_and_ignored(facts):
    assert decide(when(late_reply=True, **facts)) == Decision("late", 1.0)


def test_a_distant_speaker_beats_what_would_otherwise_roll():
    rolling = when(distant=True, late_reply=False, engaged=True, landed=True)
    assert decide(rolling) == Decision("distant")


def test_owed_beats_the_opener():
    assert decide(when(owed=True), TICK) == Decision("backlog")


def test_owed_beats_the_catch_up_and_the_catch_up_beats_the_opener():
    assert decide(when(owed=True), TICK) == Decision("backlog")
    assert decide(when(), TICK) == Decision("catchup")


@pytest.mark.parametrize("rules", [TURN, TICK])
def test_every_rule_name_is_in_the_readme(rules):
    readme = README.read_text()
    assert [r.name for r in rules if f"`{r.name}`" not in readme] == []
