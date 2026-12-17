# ruff: noqa: F401, F811
from dataclasses import replace

import pytest

from camosur.brain.chat import catchup, chattiness
from camosur.brain.chat.policy import missed
from camosur.brain.config import Budget, CatchUp
from camosur.brain.testing import ALICE, BOB, PK, logged, outbox, put_state
from camosur.brain.testing import APP_CONFIG as CONFIG
from camosur.brain.tests.test_handler import (
    SESSION_STATE,
    app,
    bedrock,
    clock,
    feed,
    here,
    set_chattiness,
)
from camosur.brain.turn.serve import tick
from camosur.brain.turn.session import open_session
from camosur.shared.keys import event_sk

EPOCH = 1_800_000_000.0
HALVES = CatchUp(age_half_life_hours=12, lines_half_life=14)
ONE_HOUR = CatchUp(age_half_life_hours=1, lines_half_life=14)
SESSION = SESSION_STATE["since"]


def catchup_calls(bedrock):
    return [c for c in bedrock.calls if "You just got back" in str(c["messages"])]


def prompt(bedrock):
    return catchup_calls(bedrock)[0]["messages"][0]["content"][0]["text"]


def event(at, source=ALICE, text="hello", **fields):
    return {
        "sk": event_sk(EPOCH + at, int(at)),
        "kind": "say",
        "source": source,
        "text": text,
        **fields,
    }


@pytest.fixture
def away(store):
    put_state(store, SESSION_STATE)


@pytest.mark.parametrize(
    ("age", "later", "halves", "expected"),
    [
        (0, 0, ONE_HOUR, 1.0),
        (3600, 0, ONE_HOUR, 0.5),
        (0, 14, ONE_HOUR, 0.5),
        (3600, 14, ONE_HOUR, 0.25),
        (12 * 3600, 0, HALVES, 0.5),
        (0, 14, HALVES, 0.5),
        (12 * 3600, 14, HALVES, 0.25),
    ],
)
def test_the_score_halves_with_age_and_later_lines(age, later, halves, expected):
    assert catchup.score(age, later, halves) == expected


def test_the_score_falls_with_age_and_with_later_lines():
    assert catchup.score(60, 0, HALVES) > catchup.score(600, 0, HALVES)
    assert catchup.score(60, 0, HALVES) > catchup.score(60, 3, HALVES)


def test_the_best_candidate_is_the_newest_with_the_fewest_lines_after_it():
    lines = [event(0), event(60, BOB), event(120)]
    assert catchup.best(lines, EPOCH + 130, HALVES)[0] == 2


def test_an_old_line_with_nothing_after_it_loses_to_a_newer_one_after_it_when_older_by_hours():
    lines = [event(0), event(7200), event(7260, BOB)]
    assert catchup.best(lines, EPOCH + 7300, HALVES)[0] == 2


def test_a_twelve_hour_old_room_line_alone_has_half_the_base_chance(
    app, feed, bedrock, away, caplog
):
    feed.line(PK, ALICE, "quiet morning in here", ago=12 * 3600)
    app.rng.value = 0.99

    tick(app)

    assert "action=pass chance=0.15\n" in logged(caplog)


def test_a_twelve_hour_old_room_question_alone_has_half_the_question_chance(
    app, feed, bedrock, away, caplog
):
    feed.line(PK, ALICE, "anyone around today?", ago=12 * 3600)
    app.rng.value = 0.99

    tick(app)

    assert "action=pass chance=0.35\n" in logged(caplog)


def test_a_burst_is_the_authors_consecutive_lines_up_to_the_pick_at_most_five():
    lines = [event(0, BOB), *(event(10 + i) for i in range(7))]
    assert catchup.burst(lines, 7) == lines[3:]
    assert catchup.burst([event(0, BOB), event(5), event(9, BOB)], 1) == [event(5)]


def test_lines_for_camosur_are_not_candidates(app, feed, away, store):
    feed.line(PK, ALICE, "camosur: hi", ago=300)
    feed.line(PK, BOB, "anyone here", ago=200)
    session = open_session(app, PK, 3600, 50)
    assert [e["text"] for e in missed(session)] == ["anyone here"]


def test_lines_before_camosurs_own_line_are_not_candidates(app, feed, away, store):
    feed.line(PK, ALICE, "old news", ago=900)
    feed.line(PK, "camosur", "right", ago=600, own=True)
    feed.line(PK, BOB, "fresh", ago=300)
    session = open_session(app, PK, 3600, 50)
    assert [e["text"] for e in missed(session)] == ["fresh"]


def test_a_hit_sends_the_cue_after_the_focus_lines_and_logs_it(
    app, feed, bedrock, db, away, caplog
):
    feed.line(PK, ALICE, "first", ago=700)
    feed.line(PK, ALICE, "second", ago=600)
    app.rng.value = 0.0

    tick(app)

    text = prompt(bedrock)
    assert text.index("You just got back") > text.rindex("<alice> second")
    assert len(outbox(db)) == 1
    chance = chattiness.level(3).chime * 0.5 ** (600 / (12 * 3600))
    assert (
        f"turn kind=catchup heard=2 addressed=0 action=catchup chance={chance:.2f} said=1\n"
        in logged(caplog)
    )


def test_a_room_question_rolls_the_question_chance(app, feed, bedrock, away, caplog):
    feed.line(PK, ALICE, "anyone watching the game?", ago=600)
    app.rng.value = 0.99

    tick(app)

    chance = chattiness.level(3).question * 0.5 ** (600 / (12 * 3600))
    assert f"action=pass chance={chance:.2f}\n" in logged(caplog)


def test_a_miss_logs_pass_and_still_marks_the_channel(
    app, feed, bedrock, store, away, caplog
):
    feed.line(PK, ALICE, "morning", ago=600)
    app.rng.value = 0.99

    tick(app)

    chance = chattiness.level(3).chime * 0.5 ** (600 / (12 * 3600))
    assert (
        f"turn kind=catchup heard=1 addressed=0 action=pass chance={chance:.2f}\n"
        in (logged(caplog))
    )
    assert store.pk_state(PK)["caught_up"] == SESSION
    app.rng.value = 0.0
    tick(app)
    assert catchup_calls(bedrock) == []


def test_it_rolls_once_per_session(app, feed, bedrock, db, away):
    feed.line(PK, ALICE, "morning", ago=600)

    tick(app)
    tick(app)

    assert len(catchup_calls(bedrock)) == 1


def test_a_sent_remark_uses_the_opener_too(app, feed, bedrock, store, away):
    feed.line(PK, ALICE, "morning", ago=600)

    tick(app)

    assert store.pk_state(PK)["opened"] == SESSION
    assert store.pk_state(PK)["caught_up"] == SESSION


def test_the_opener_waits_for_a_later_tick_after_a_missed_catch_up(
    app, feed, bedrock, away
):
    feed.line(PK, ALICE, "morning", ago=3 * 3600)
    app.rng.value = 0.99
    tick(app)
    assert bedrock.calls == []

    app.rng.value = 0.0
    tick(app)

    assert [c for c in bedrock.calls if "Start a conversation" in str(c["messages"])]


def test_nothing_to_catch_up_on_marks_without_a_call(app, bedrock, store, away):
    tick(app)

    assert catchup_calls(bedrock) == []
    assert store.pk_state(PK)["caught_up"] == SESSION


def test_it_is_not_rolled_while_away(app, feed, bedrock, store):
    feed.line(PK, ALICE, "morning", ago=600)
    put_state(
        store,
        {**SESSION_STATE, "here": False, "rested_until": "2026-11-20T21:00:00"},
    )

    tick(app)

    assert bedrock.calls == []
    assert "caught_up" not in store.pk_state(PK)


def test_it_is_not_rolled_when_a_line_is_owed(app, feed, bedrock, away):
    feed.line(PK, ALICE, "camosur: you there?", ago=300)
    feed.line(PK, BOB, "morning", ago=200)

    tick(app)

    assert catchup_calls(bedrock) == []


def test_it_is_skipped_when_the_level_never_chimes(app, feed, bedrock, db, store, away):
    set_chattiness(db, 0)
    feed.line(PK, ALICE, "morning", ago=600)

    tick(app)

    assert catchup_calls(bedrock) == []
    assert "caught_up" not in store.pk_state(PK)


def test_it_is_skipped_on_a_soft_budget(app, feed, bedrock, store, away):
    app.config = replace(CONFIG, budget=Budget(1.0, 20.0, 0.0, 30))
    feed.line(PK, ALICE, "morning", ago=600)

    tick(app)

    assert bedrock.calls == []
    assert "caught_up" not in store.pk_state(PK)


def test_a_session_without_a_start_makes_no_catch_up(app, feed, bedrock, here):
    feed.line(PK, ALICE, "morning", ago=600)

    tick(app)

    assert bedrock.calls == []


def test_catchup_keeps_quiet_room_context_up_to_twelve_hours(app, feed, bedrock, away):
    feed.line(PK, BOB, "Oklahoma has no emissions testing", ago=7 * 3600)
    feed.line(PK, "camosur", "Sounds like a mess.", ago=5 * 3600, own=True)
    feed.line(PK, ALICE, "pretty wild about oklahoma", ago=5400)

    tick(app)

    (call,) = catchup_calls(bedrock)
    prompt = call["messages"][0]["content"][0]["text"]
    assert "Oklahoma has no emissions testing" in prompt


def test_it_remarks_on_nothing_a_distant_speaker_said_while_away(
    app, feed, bedrock, store, clock, away, caplog
):
    from camosur.shared.keys import event_sk

    store.put_appraisal("alice", event_sk(clock.now - 2 * 86400, 1), "stop", PK)
    feed.line(PK, BOB, "the game starts at nine", ago=900)
    feed.line(PK, ALICE, "such a good goal", ago=300)

    tick(app)

    chance = chattiness.level(3).chime * 0.5 ** (900 / (12 * 3600))
    assert f"heard=1 addressed=0 action=catchup chance={chance:.2f}" in logged(caplog)
