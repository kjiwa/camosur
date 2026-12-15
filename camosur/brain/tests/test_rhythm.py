# ruff: noqa: F401, F811
import pytest

from camosur.brain.rhythm import PRIOR, calibrate
from camosur.brain.tests.test_handler import (  # fixtures and helpers shared with the handler tests
    ALICE,
    BOB,
    PK,
    app,
    clock,
    feed,
)
from camosur.brain.turn.serve import tick
from camosur.brain.turn.session import open_session
from camosur.shared.keys import event_sk

EPOCH = 1_800_000_000.0


def line(at, source=ALICE, kind="say", **fields):
    return {
        "sk": event_sk(EPOCH + at, int(at)),
        "kind": kind,
        "source": source,
        **fields,
    }


def burst(count, gap, source=ALICE, start=0.0):
    return [line(start + i * gap, source) for i in range(count)]


def test_no_gaps_give_the_prior():
    assert calibrate([]) == PRIOR
    assert calibrate([line(0), line(5000, BOB)]) == PRIOR


def test_many_samples_converge_on_the_room():
    room = calibrate(burst(2000, 100))

    assert room.settle > PRIOR.settle
    assert room.settle == pytest.approx(100, abs=3)
    assert room.settle_cap == pytest.approx(100, abs=3)


def test_few_samples_stay_nearer_the_prior():
    few = calibrate(burst(4, 100))
    many = calibrate(burst(400, 100))

    assert PRIOR.settle < few.settle < many.settle < 100


def test_thread_gap_follows_different_speakers():
    lines = [line(i * 600, ALICE if i % 2 else BOB) for i in range(300)]

    assert calibrate(lines).thread < PRIOR.thread
    assert calibrate(lines).thread_lines == PRIOR.thread_lines


def test_gaps_above_the_caps_are_ignored():
    assert calibrate(burst(50, 130)) == PRIOR
    far = [line(0, ALICE), line(3601, BOB)]
    assert calibrate(far) == PRIOR


def test_self_lines_and_other_kinds_are_ignored():
    noise = [
        line(
            i * 100,
            kind="join" if i % 2 else "say",
            **({"self": True} if i % 3 else {}),
        )
        for i in range(200)
    ]
    kept = [e for e in noise if e["kind"] == "say" and not e.get("self")]

    assert calibrate(noise) == calibrate(kept)
    assert calibrate([e for e in noise if e["kind"] == "join"]) == PRIOR


def test_same_speaker_is_matched_case_insensitively():
    mixed = [line(i * 100, "Alice!~a@h" if i % 2 else "alice!~a@h") for i in range(400)]

    assert calibrate(mixed).settle > PRIOR.settle


@pytest.mark.parametrize("gap", [1, 10, 100])
def test_settle_never_exceeds_settle_cap(gap):
    room = calibrate(burst(300, gap))

    assert room.settle <= room.settle_cap


def test_the_tick_stores_each_joined_channels_rhythm(app, feed, store, clock):
    for ago in (400, 300, 200, 100):
        feed.line(PK, ALICE, "hi", ago=ago)

    tick(app)

    stored = store.pk_state(PK)["rhythm"]
    assert set(stored) == {"settle", "settle_cap", "thread", "thread_lines"}
    assert stored["settle"] > PRIOR.settle
    assert open_session(app, PK, 3600, 50).rhythm.settle == stored["settle"]


def test_a_session_without_stored_rhythm_uses_the_prior(app, store):
    assert open_session(app, PK, 3600, 50).rhythm == PRIOR
    assert open_session(app, "PRIV#efnet#alice", 3600, 50).rhythm == PRIOR
