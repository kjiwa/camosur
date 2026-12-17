# ruff: noqa: F401, F811
from dataclasses import replace

import pytest

from camosur.brain import context
from camosur.brain.chat import policy, stance
from camosur.brain.chat.audience import audience_of
from camosur.brain.config import Budget
from camosur.brain.identity import CERTAIN
from camosur.brain.lines import ROOM, SELF
from camosur.brain.testing import ALICE, BOB, PK, deliver, logged, outbox
from camosur.brain.testing import APP_CONFIG as CONFIG
from camosur.brain.tests.test_handler import (
    SESSION_STATE,
    app,
    bedrock,
    clock,
    feed,
    here,
    session,
)
from camosur.brain.turn.serve import tick
from camosur.brain.turn.session import open_session
from camosur.shared.keys import event_sk

DAY = 86400.0
GRACE = "grace!~grace@192.0.2.9"
DISTANT_TEXT = context.attitude_for(True, False)


def slight(store, clock, kind, days_ago, handle="alice", seq=1):
    store.put_appraisal(handle, event_sk(clock.now - days_ago * DAY, seq), kind, PK)


def a_regular(store, clock, handle="alice"):
    """Two exchanges a day for two weeks, ending yesterday."""
    for day in range(1, 16):
        for slot in range(2):
            age = day + slot / 2
            store.put_appraisal(
                handle, event_sk(clock.now - age * DAY, day * 10 + slot), "talk", PK
            )


def opened(app, pk=PK):
    return open_session(app, pk, 3600, 50)


def test_a_person_who_told_it_to_stop_days_ago_gets_no_roll_for_a_greeting(
    app, session, feed, bedrock, store, clock, db, caplog
):
    slight(store, clock, "stop", 6)
    app.rng.value = 0.0

    deliver(app, feed.line(PK, ALICE, "good morning all", ago=5))

    assert bedrock.calls == []
    assert outbox(db) == []
    assert "action=distant stance=distant\n" in logged(caplog)


def test_the_same_greeting_from_anyone_else_still_rolls(
    app, session, feed, bedrock, store, clock
):
    slight(store, clock, "stop", 6)
    app.rng.value = 0.0

    deliver(app, feed.line(PK, BOB, "good morning all", ago=5))

    assert len(bedrock.calls) == 1


def test_a_distant_person_naming_camosur_is_answered_with_the_distant_attitude(
    app, session, feed, bedrock, store, clock
):
    slight(store, clock, "stop", 2)

    deliver(app, feed.line(PK, ALICE, "camosur: what time is it", ago=5))

    (call,) = bedrock.calls
    assert DISTANT_TEXT in call["system"][0]["text"]


@pytest.mark.parametrize(("days_ago", "shown"), [(None, True), (2, False)])
def test_a_distant_person_gets_no_notes_in_the_prompt(
    app, session, feed, bedrock, store, clock, db, days_ago, shown
):
    db.put(
        "PERSON#alice",
        "NOTES",
        {
            "life": [{"text": "took up pottery", "channel": "efnet##lobby"}],
            "style": [],
        },
    )
    if days_ago:
        slight(store, clock, "stop", days_ago)

    deliver(app, feed.line(PK, ALICE, "camosur: what time is it", ago=5))

    (call,) = bedrock.calls
    assert ("took up pottery" in call["messages"][0]["content"][0]["text"]) is shown


def test_a_regular_who_puts_it_down_hushes_the_room_and_is_distant_for_the_evening(
    app, session, feed, bedrock, store, clock, db
):
    a_regular(store, clock)
    bedrock.stop_text = "putdown"

    deliver(
        app,
        feed.line(PK, ALICE, "camosur you cannot comprehend anything useful", ago=60),
    )

    mark = store.pk_state(PK)["hushed"]
    assert mark["by"] == "alice"
    assert context.STOPPED in bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert [a["kind"] for a in store.appraisals("alice")][-1] == "putdown"
    assert stance.stance_of(opened(app), _who(app, ALICE)).distant


def test_that_regard_alone_would_not_keep_a_regular_distant(
    app, session, feed, store, clock
):
    a_regular(store, clock)
    slight(store, clock, "putdown", 0.01, seq=999)

    assert not stance.stance_of(opened(app), _who(app, ALICE)).distant


def test_a_regulars_next_unnamed_lines_are_for_the_room_and_get_no_reply(
    app, session, feed, bedrock, store, clock, db, caplog
):
    a_regular(store, clock)
    bedrock.stop_text = "putdown"
    deliver(
        app,
        feed.line(PK, ALICE, "camosur you cannot comprehend anything useful", ago=90),
    )
    feed.line(PK, "camosur", "fair enough", ago=80, own=True)
    calls = len(bedrock.calls)
    bedrock.stop_text = "talk"
    app.rng.value = 0.0

    line = feed.line(PK, ALICE, "i am just going to put it on ignore", ago=60)
    deliver(app, line)

    assert len(bedrock.calls) == calls
    assert audience_of(opened(app), line).kind == ROOM
    assert "action=hushed stance=distant\n" in logged(caplog)


def test_naming_camosur_again_ends_the_back_off(
    app, session, feed, bedrock, store, clock
):
    a_regular(store, clock)
    bedrock.stop_text = "putdown"
    deliver(app, feed.line(PK, ALICE, "camosur you are useless", ago=90))
    feed.line(PK, ALICE, "camosur: sorry, long day", ago=60)

    assert not stance.stance_of(opened(app), _who(app, ALICE)).distant


def test_someone_elses_naming_camosur_does_not_end_anothers_back_off(
    app, session, feed, bedrock, store, clock
):
    a_regular(store, clock)
    bedrock.stop_text = "putdown"
    deliver(app, feed.line(PK, ALICE, "camosur you are useless", ago=90))
    feed.line(PK, BOB, "camosur: ignore them", ago=60)

    assert stance.stance_of(opened(app), _who(app, ALICE)).distant


def test_a_line_that_names_camosur_from_a_distant_person_is_for_camosur(
    app, session, feed, store, clock
):
    slight(store, clock, "stop", 2)
    line = feed.line(PK, ALICE, "camosur: hello", ago=5)

    assert audience_of(opened(app), line).kind == SELF


def test_a_hushed_mark_without_a_person_still_hushes_the_room(
    app, session, feed, bedrock, store
):
    told = feed.line(PK, BOB, "camosur shut it", ago=200)
    store.update_pk_state(
        PK, {"hushed": {"since": SESSION_STATE["since"], "sk": told["sk"]}}
    )

    assert policy.situate(opened(app), []).hushed


def test_a_verdict_is_stored_under_the_person_with_the_line_and_the_channel(
    app, here, feed, bedrock, store
):
    bedrock.stop_text = "warm"
    line = feed.line(PK, ALICE, "camosur: thanks, that helped", ago=5)

    deliver(app, line)

    assert store.appraisals("alice") == [
        {"event": line["sk"], "kind": "warm", "channel": PK}
    ]


def test_each_person_is_appraised_once_for_all_their_lines(
    app, here, feed, bedrock, store
):
    deliver(
        app,
        feed.line(PK, ALICE, "camosur: hi", ago=9),
        feed.line(PK, ALICE, "camosur: you there", ago=8),
        feed.line(PK, BOB, "camosur: hello", ago=7),
    )

    assert len(bedrock.stop_calls) == 2
    prompts = [c["messages"][0]["content"][0]["text"] for c in bedrock.stop_calls]
    assert "camosur: you there" in prompts[0]


def test_a_guest_is_appraised_under_the_guest_handle(
    app, session, feed, bedrock, store
):
    bedrock.stop_text = "stop"
    line = feed.line(PK, GRACE, "camosur: go away", ago=5)

    deliver(app, line)

    handle = "GUEST#~grace@192.0.2.9"
    assert [a["kind"] for a in store.appraisals(handle)] == ["stop"]
    assert store.pk_state(PK)["hushed"]["by"] == handle


def test_a_probable_speaker_is_not_appraised(app, here, feed, bedrock, store):
    store.put_seen(
        "alice",
        "efnet",
        {
            "prefix": "alice!~alice@203.0.113.5",
            "connected": False,
            "confidence": CERTAIN,
            "seen_at": int(store.clock()) - 60,
        },
    )
    stranger = "alice_!~alice@203.0.113.77"

    deliver(app, feed.line(PK, stranger, "camosur: shut up", ago=5))

    assert bedrock.stop_calls == []
    assert store.appraisals("alice") == []


def test_a_private_message_is_not_appraised(app, here, feed, bedrock, store):
    deliver(app, feed.line("PRIV#efnet#alice", ALICE, "shut up", ago=5))

    assert bedrock.stop_calls == []
    assert store.appraisals("alice") == []


def test_a_hard_budget_makes_no_appraisal_call(app, here, feed, bedrock, store):
    app.config = replace(CONFIG, budget=Budget(0.000001, 20.0, 0.8, 30))
    feed.line(PK, "camosur", "earlier", ago=120, own=True)
    deliver(app, feed.line(PK, ALICE, "camosur: hi", ago=20))
    deliver(app, feed.line(PK, ALICE, "camosur: hello?", ago=10))

    assert bedrock.stop_calls == []


def test_a_line_heard_while_away_is_appraised(app, feed, bedrock, store):
    bedrock.stop_text = "warm"
    line = feed.line(PK, ALICE, "camosur: morning!", ago=5)

    deliver(app, line)

    assert [a["kind"] for a in store.appraisals("alice")] == ["warm"]


def test_a_backlog_line_never_heard_live_is_appraised_and_hushes(
    app, session, feed, bedrock, store
):
    bedrock.stop_text = "stop"
    line = feed.line(PK, ALICE, "camosur: shut up", ago=30)

    tick(app)

    assert store.appraisals("alice") == [
        {"event": line["sk"], "kind": "stop", "channel": PK}
    ]
    assert store.pk_state(PK)["hushed"]["by"] == "alice"


def test_a_backlog_line_already_appraised_is_not_appraised_again(
    app, here, feed, bedrock, store
):
    line = feed.line(PK, ALICE, "camosur: hi", ago=30)
    store.put_appraisal("alice", line["sk"], "warm", PK)

    tick(app)

    assert bedrock.stop_calls == []
    assert len(bedrock.calls) == 1


def test_a_line_to_the_room_is_not_appraised(app, here, feed, bedrock, store):
    deliver(app, feed.line(PK, ALICE, "anyone watching the game", ago=5))

    assert bedrock.stop_calls == []


def test_a_failed_appraisal_stores_nothing_and_still_answers(
    app, here, feed, bedrock, store, monkeypatch
):
    from camosur.brain import guard

    real = guard.ask

    def broken(store_, now, config, spend, system, messages):
        if system.startswith("You read an IRC channel"):
            raise RuntimeError("boom")
        return real(store_, now, config, spend, system, messages)

    monkeypatch.setattr(guard, "ask", broken)

    deliver(app, feed.line(PK, ALICE, "camosur: hi", ago=5))

    assert store.appraisals("alice") == []
    assert len(bedrock.calls) == 1


def test_a_turn_with_a_distant_newest_speaker_is_stored_with_the_stance(
    app, session, feed, bedrock, store, clock, db
):
    slight(store, clock, "stop", 6)

    deliver(app, feed.line(PK, ALICE, "good morning all", ago=5))

    (turn,) = db.between(PK, "TURN#", "TURN#~")
    assert turn["stance"] == "distant"


def test_a_default_stance_leaves_the_turn_without_a_stance(
    app, session, feed, bedrock, db, caplog
):
    deliver(app, feed.line(PK, ALICE, "camosur: hi", ago=5))

    (turn,) = db.between(PK, "TURN#", "TURN#~")
    assert "stance" not in turn
    assert "stance=" not in logged(caplog)


def test_a_distant_speaker_never_makes_a_late_reply(
    app, session, feed, bedrock, store, clock
):
    slight(store, clock, "stop", 3)
    feed.line(PK, "camosur", "anyone up for a game tonight?", ago=300, own=True)

    situation = policy.situate(
        opened(app),
        [_heard(app, feed.line(PK, ALICE, "sure, count me in", ago=5))],
    )

    assert not situation.late_reply
    assert situation.distant


def test_the_opener_does_not_roll_when_everyone_who_spoke_is_distant(
    app, session, feed, bedrock, store, clock, db
):
    from camosur.brain.testing import put_state
    from camosur.brain.tests.test_handler import set_chattiness, tick

    slight(store, clock, "stop", 6)
    set_chattiness(db, 3)
    feed.line(PK, ALICE, "morning all", ago=3 * 3600)
    app.rng.value = 0.0

    tick(app)

    assert [c for c in bedrock.calls if "Start a conversation" in str(c)] == []
    assert not store.pk_state(PK).get("opened")


def test_the_opener_still_rolls_when_someone_who_spoke_is_not_distant(
    app, session, feed, bedrock, store, clock, db
):
    from camosur.brain.tests.test_handler import set_chattiness, tick

    slight(store, clock, "stop", 6)
    set_chattiness(db, 3)
    feed.line(PK, ALICE, "morning all", ago=3 * 3600)
    feed.line(PK, BOB, "hello", ago=3 * 3600 - 10)
    app.rng.value = 0.0

    tick(app)

    assert [c for c in bedrock.calls if "Start a conversation" in str(c)]


def _who(app, source):
    session = opened(app)
    return session_resolve(session, source)


def session_resolve(session, source):
    from camosur.brain.turn.people import resolve

    return resolve(session, source)


def _heard(app, event):
    from camosur.brain.turn.session import Heard

    return Heard(event, session_resolve(opened(app), event["source"]))


def test_a_person_with_an_attitude_keeps_style_and_directives_but_no_life_or_followups(
    app, here, feed, store, db
):
    from camosur.brain.turn.people import build_people

    db.put(
        "PERSON#alice",
        "NOTES",
        {
            "life": [{"text": "took up pottery", "channel": "efnet##lobby"}],
            "style": [{"text": "likes dry jokes", "channel": "efnet##lobby"}],
        },
    )
    feed.line(PK, ALICE, "camosur: hi", ago=5)
    session = opened(app)

    plain, pointed = (
        build_people(session, session.recent, attitude=attitude)
        for attitude in (None, lambda who: "keep it short")
    )

    assert plain[0].life == ["took up pottery"] and plain[0].attitude == ""
    assert pointed[0].attitude == "keep it short"
    assert pointed[0].life == [] and pointed[0].followups == []
    assert pointed[0].moments == ()
    assert pointed[0].style == plain[0].style == ["likes dry jokes"]


def test_a_guest_with_an_attitude_is_in_the_people_and_one_without_is_not(
    app, here, feed
):
    from camosur.brain.turn.people import build_people

    feed.line(PK, GRACE, "hello", ago=5)
    session = opened(app)

    assert build_people(session, session.recent) == []
    (grace,) = build_people(session, session.recent, attitude=lambda who: "short")
    assert (grace.nick, grace.attitude) == ("grace", "short")
