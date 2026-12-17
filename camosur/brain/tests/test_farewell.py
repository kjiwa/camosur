from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from camosur.brain.chat import farewell
from camosur.brain.chat.attendance import spoke_this_session
from camosur.brain.config import DEFAULT_IGNORE_PREFIXES
from camosur.brain.lines import epoch_of
from camosur.brain.rhythm import PRIOR
from camosur.brain.testing import logged

ZONE = ZoneInfo("America/Los_Angeles")
SINCE = "2026-11-20T19:30:00"
SINCE_SK = "EVENT#2026-11-21T03:30:00.000000+00:00#1"


def session(*events, state=None, now=None, rhythm=PRIOR):
    state = {"since": SINCE} if state is None else state
    config = SimpleNamespace(zone=ZONE, offline=False)
    return SimpleNamespace(
        network="efnet",
        store=SimpleNamespace(presence=lambda _net: state),
        recent=list(events),
        now=epoch_of(SINCE_SK) + 600 if now is None else now,
        rhythm=rhythm,
        app=SimpleNamespace(config=config),
        ignore_prefixes=DEFAULT_IGNORE_PREFIXES,
    )


def own(sk, text="hi"):
    return {"sk": sk, "kind": "say", "self": True, "text": text}


def human(sk="EVENT#2026-11-21T03:35:00.000000+00:00#2"):
    return {"sk": sk, "kind": "say", "source": "alice!~a@h", "text": "hi"}


@pytest.mark.parametrize(
    ("event", "spoke"),
    [
        (own("EVENT#2026-11-21T03:29:59.000000+00:00#1"), False),
        (own("EVENT#2026-11-21T03:30:00.000000+00:00#1"), True),
        ({"sk": "EVENT#2026-11-21T04:00:00.000000+00:00#1"}, False),
    ],
    ids=["earlier-session", "at-start", "someone-else"],
)
def test_speaking_counts_only_from_the_sessions_start(event, spoke):
    assert spoke_this_session(session(event)) is spoke


def test_no_session_start_means_no_speech():
    line = own("EVENT#2026-11-21T04:00:00.000000+00:00#1")
    assert spoke_this_session(session(line, state={})) is False


@pytest.fixture
def calls(monkeypatch):
    made = []

    def converse(sess, focus, cue=None):
        made.append(cue)
        return made_lines

    made_lines = ["bye"]
    monkeypatch.setattr(farewell, "converse", converse)
    monkeypatch.setattr(farewell, "budget_status", lambda _: "normal")
    return made


def test_a_farewell_after_speech_asks_the_model_with_the_farewell_cue(calls, caplog):
    farewell.say_farewell(session(human(), own(SINCE_SK)))

    assert calls == [farewell.context.FAREWELL]
    assert logged(caplog) == "farewell action=say\n"


def test_no_speech_this_session_makes_no_call(calls, caplog):
    farewell.say_farewell(session())

    assert calls == []
    assert logged(caplog) == "farewell action=skip\n"


def test_unanswered_opener_in_empty_room_skips_farewell(calls, caplog):
    farewell.say_farewell(session(own(SINCE_SK)))

    assert calls == []
    assert logged(caplog) == "farewell action=skip\n"


def test_a_soft_budget_makes_no_call(calls, monkeypatch, caplog):
    monkeypatch.setattr(farewell, "budget_status", lambda _: "soft")

    farewell.say_farewell(session(human(), own(SINCE_SK)))

    assert calls == []
    assert logged(caplog) == "farewell action=skip\n"


def test_an_empty_reply_is_silent(monkeypatch, calls, caplog):
    monkeypatch.setattr(farewell, "converse", lambda *a, **k: [])

    farewell.say_farewell(session(human(), own(SINCE_SK)))

    assert logged(caplog) == "farewell action=silent\n"


def test_stale_speech_beyond_thread_window_skips_farewell(calls, caplog):
    farewell.say_farewell(
        session(human(), own(SINCE_SK), now=epoch_of(SINCE_SK) + 51 * 60)
    )

    assert calls == []
    assert logged(caplog) == "farewell action=skip\n"


def test_human_line_before_session_start_skips_farewell(calls, caplog):
    earlier = "EVENT#2026-11-21T03:25:00.000000+00:00#1"
    farewell.say_farewell(session(human(earlier), own(SINCE_SK)))

    assert calls == []
    assert logged(caplog) == "farewell action=skip\n"


def test_farewell_converse_uses_farewell_guard_cue(monkeypatch):
    from camosur.brain import context
    from camosur.brain.chat import reply

    seen = []
    monkeypatch.setattr(reply, "transcript_for", lambda s, last: [])
    monkeypatch.setattr(reply, "build_people", lambda s, t, moments, attitude: [])
    monkeypatch.setattr(reply, "build_prompt", lambda *a: ("sys", []))
    monkeypatch.setattr(
        reply.shared,
        "converse",
        lambda s, output, *a: seen.append(output) or [],
    )
    sess = SimpleNamespace(
        target="#c",
        channel="efnet##c",
        is_dm=False,
        seens={},
        hushed_at=None,
        store=SimpleNamespace(facts=list),
        today="2026-11-21",
    )
    reply.converse(sess, [], cue=context.FAREWELL)
    assert len(seen) == 1
    assert seen[0].cue == reply.FAREWELL_CUE


def test_already_said_goodbye_skips_farewell(calls, caplog):
    after_human = "EVENT#2026-11-21T03:36:00.000000+00:00#1"
    farewell.say_farewell(
        session(
            human(),
            own(after_human, "Yeah, same. But nostalgia has its charm. Night!"),
        )
    )

    assert calls == []
    assert logged(caplog) == "farewell action=skip\n"


def test_mid_sentence_night_does_not_skip_farewell(calls, caplog):
    after_human = "EVENT#2026-11-21T03:36:00.000000+00:00#1"
    farewell.say_farewell(
        session(
            human(),
            own(after_human, "played GTA last night, still holds up"),
        )
    )

    assert calls == [farewell.context.FAREWELL]
    assert logged(caplog) == "farewell action=say\n"


def test_human_reply_after_earlier_goodbye_allows_farewell(calls, caplog):
    after_bye = "EVENT#2026-11-21T03:36:00.000000+00:00#1"
    farewell.say_farewell(
        session(
            own(SINCE_SK, "Night!"),
            human(after_bye),
        )
    )

    assert calls == [farewell.context.FAREWELL]
    assert logged(caplog) == "farewell action=say\n"
