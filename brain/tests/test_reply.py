# ruff: noqa: F401, F811
import logging
from dataclasses import replace

from brain import context, guard, llm, outbox
from brain.activity import Output
from brain.chat import reply as chat_reply
from brain.tests.conftest import logged
from brain.tests.state_support import put_state
from brain.tests.test_handler import (
    ALICE,
    PK,
    SESSION_STATE,
    Feed,
    app,
    clock,
    feed,
    here,
)
from brain.tests.test_handler import outbox as read_outbox
from brain.turn import reply as shared
from brain.turn.people import build_people
from brain.turn.reply import Scene
from brain.turn.session import BACKLOG_EVENTS, BACKLOG_SECONDS, open_session


class _ScriptedModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def complete(
        self, route, system, messages, temperature=llm.TEMPERATURE, tools=None
    ):
        self.calls.append((route.model_id, system, messages))
        return self.responses.pop(0)


def _scene(session):
    return Scene(
        session.target,
        session.recent[-1],
        session.recent,
        build_people(session, session.recent),
    )


def test_directed_reply_redrafts_once_on_guard_drop_with_reason_in_user_message(
    app, feed, db, caplog
):
    caplog.set_level(logging.INFO, logger="brain")
    feed.line(PK, ALICE, "camosur: how is it going?", ago=5)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    output = Output(
        "banter", outbox.MAX_LINES, False, guard.PROMPT, outbox.CHAT_PACE, retry=True
    )
    model = _ScriptedModel(
        [
            llm.Reply(
                "Bad joke about your job search.",
                10,
                5,
                "end_turn",
                (),
                "Bad joke about your job search.",
            ),
            llm.Reply(
                "DROP: jokes about job search",
                10,
                5,
                "end_turn",
                (),
                "DROP: jokes about job search",
            ),
            llm.Reply(
                "Doing well, just tinkering on code.",
                10,
                5,
                "end_turn",
                (),
                "Doing well, just tinkering on code.",
            ),
            llm.Reply("KEEP", 10, 1, "end_turn", (), "KEEP"),
        ]
    )
    llm.use(model)

    lines = shared.converse(
        session,
        output,
        "SYSTEM_PROMPT",
        [{"role": "user", "content": "hi"}],
        _scene(session),
    )

    assert [x.text for x in lines] == ["Doing well, just tinkering on code."]
    assert [i["text"] for i in read_outbox(db)] == [
        "Doing well, just tinkering on code."
    ]
    # Redraft reason goes in user message, never system prompt
    assert "jokes about job search" not in model.calls[2][1]
    assert "jokes about job search" in model.calls[2][2][-1]["content"]
    assert "guard verdict=drop lines=1 reason=jokes about job search" in logged(caplog)


def test_directed_reply_redrafts_on_provider_filter(app, feed, db, caplog):
    caplog.set_level(logging.INFO, logger="brain")
    feed.line(PK, ALICE, "camosur: tell me a story", ago=5)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    output = Output(
        "banter", outbox.MAX_LINES, False, guard.PROMPT, outbox.CHAT_PACE, retry=True
    )
    model = _ScriptedModel(
        [
            llm.Reply("", 10, 5, "content_filtered", (), "blocked"),
            llm.Reply(
                "A quiet walk in the rain.",
                10,
                5,
                "end_turn",
                (),
                "A quiet walk in the rain.",
            ),
            llm.Reply("KEEP", 10, 1, "end_turn", (), "KEEP"),
        ]
    )
    llm.use(model)

    lines = shared.converse(
        session, output, "SYS", [{"role": "user", "content": "story"}], _scene(session)
    )

    assert [x.text for x in lines] == ["A quiet walk in the rain."]
    assert shared.FILTER_REASON in model.calls[1][2][-1]["content"]
    assert "reply filtered route=banter" in logged(caplog)


def test_ambient_reply_does_not_redraft_on_guard_drop(app, feed, db):
    feed.line(PK, ALICE, "anyone around?", ago=5)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    output = Output(
        "banter", outbox.MAX_LINES, False, guard.PROMPT, outbox.CHAT_PACE, retry=False
    )
    model = _ScriptedModel(
        [
            llm.Reply("Dropped line.", 10, 5, "end_turn", (), "Dropped line."),
            llm.Reply("DROP: bad", 10, 3, "end_turn", (), "DROP: bad"),
        ]
    )
    llm.use(model)

    lines = shared.converse(
        session, output, "SYS", [{"role": "user", "content": "hi"}], _scene(session)
    )

    assert lines == []
    assert read_outbox(db) == []
    assert len(model.calls) == 2


def test_screen_drop_logs_reason(app, feed, db, caplog):
    caplog.set_level(logging.INFO, logger="brain")
    feed.line(PK, ALICE, "camosur: are you human?", ago=5)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    output = Output(
        "banter", outbox.MAX_LINES, False, guard.PROMPT, outbox.CHAT_PACE, retry=False
    )
    model = _ScriptedModel(
        [llm.Reply("I am a real human.", 10, 5, "end_turn", (), "I am a real human.")]
    )
    llm.use(model)

    lines = shared.converse(
        session, output, "SYS", [{"role": "user", "content": "hi"}], _scene(session)
    )

    assert lines == []
    assert "screen drop reason=claims_human" in logged(caplog)


def test_build_people_attaches_post_reflection_lines_for_life_or_followups(app, feed):
    app.store.put_notes(
        "alice",
        {
            "life": [
                {
                    "text": "rehearsing",
                    "date": "2026-11-19",
                    "channel": "efnet##lobby",
                }
            ],
            "style": [],
        },
    )
    reflected = feed.line(PK, ALICE, "before reflection", ago=300)
    app.store.update_pk_state(PK, {"reflected": reflected["sk"]})
    for i in range(7):
        feed.line(PK, ALICE, f"after {i}", ago=100 - i)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)

    (alice,) = build_people(session, session.recent)
    assert alice.recent == ("after 2", "after 3", "after 4", "after 5", "after 6")


def test_build_people_skips_recent_lines_in_dm_or_without_life_followups(app, feed):
    app.store.put_notes(
        "alice",
        {
            "life": [
                {
                    "text": "rehearsing",
                    "date": "2026-11-19",
                    "channel": "efnet##lobby",
                }
            ],
            "style": [
                {"text": "terse", "date": "2026-11-19", "channel": "efnet##lobby"}
            ],
        },
    )
    dm_pk = "PRIV#efnet#alice"
    feed.line(dm_pk, ALICE, "hello in dm", ago=10)
    dm_session = open_session(app, dm_pk, BACKLOG_SECONDS, BACKLOG_EVENTS)
    (dm_alice,) = build_people(dm_session, dm_session.recent)
    assert dm_alice.recent == ()

    app.store.put_notes(
        "alice",
        {
            "life": [],
            "style": [
                {"text": "terse", "date": "2026-11-19", "channel": "efnet##lobby"}
            ],
        },
    )
    reflected = feed.line(PK, ALICE, "old", ago=200)
    app.store.update_pk_state(PK, {"reflected": reflected["sk"]})
    feed.line(PK, ALICE, "new", ago=10)
    chan_session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    (chan_alice,) = build_people(chan_session, chan_session.recent)
    assert chan_alice.recent == ()


def test_build_prompt_uses_channel_timezone_and_calendars_precedence(app, feed, clock):
    from datetime import UTC, datetime

    from brain.chat.reply import Brief, build_prompt

    # 2026-11-28 02:00 UTC is 2026-11-27 18:00 America/Los_Angeles (Black Friday)
    # and 2026-11-28 13:00 Australia/Sydney.
    clock.now = datetime(2026, 11, 28, 2, 0, tzinfo=UTC).timestamp()
    app.config = replace(
        app.config,
        calendars=("US",),
        networks={
            "efnet": replace(app.config.networks["efnet"], calendars=("US",)),
        },
    )
    app.store.put_channel("efnet", "#lobby", {"joined": True})
    feed.line(PK, ALICE, "hey camosur", ago=5)

    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    scene = shared.Scene("#lobby", session.recent[-1], session.recent, [])
    brief = Brief([session.recent[-1]], True)
    system, _ = build_prompt(session, scene, brief)
    assert "Friday, November 27, 2026, 18:00 local time" in system
    assert "Yesterday: Thanksgiving. Today: Black Friday." in system

    # Channel override: silence calendars with [] and switch timezone to Australia/Sydney.
    app.store.put_channel(
        "efnet", "#lobby", {"calendars": [], "timezone": "Australia/Sydney"}
    )
    system_override, _ = build_prompt(session, scene, brief)
    assert "Saturday, November 28, 2026, 13:00 local time" in system_override
    assert "Thanksgiving" not in system_override


def test_the_redraft_note_asks_for_only_the_revised_lines():
    note = shared._REDRAFT_NOTE.format(reason="rude").lower()
    for wanted in (
        "only the revised lines",
        "no preamble",
        "no markup",
        "no horizontal rules",
        "no nick prefix",
    ):
        assert wanted in note


def test_a_reply_leaves_without_its_own_nick_prefix_or_bullet(app, feed, db):
    feed.line(PK, ALICE, "camosur: how is it going?", ago=5)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    output = Output(
        "banter", outbox.MAX_LINES, False, guard.PROMPT, outbox.CHAT_PACE, retry=True
    )
    text = f"- {session.nick}: doing well\n- really"
    llm.use(
        _ScriptedModel(
            [
                llm.Reply(text, 10, 5, "end_turn", (), text),
                llm.Reply("KEEP", 10, 1, "end_turn", (), "KEEP"),
            ]
        )
    )

    lines = shared.converse(
        session, output, "SYSTEM", [{"role": "user", "content": "hi"}], _scene(session)
    )

    assert [x.text for x in lines] == ["doing well", "really"]


def _own(n, text):
    return {"sk": f"EV#{n:04}", "kind": "say", "source": "", "text": text, "self": True}


def test_the_repeat_screen_looks_only_at_the_lines_the_model_was_shown():
    older = [_own(0, "yep")]
    shown = [_own(n, f"line {n}") for n in range(1, context.MAX_EVENTS + 1)]
    scene = Scene("#lobby", None, older + shown, [])
    draft = [outbox.Line("say", "yep"), outbox.Line("say", "Line  1")]

    assert shared._unsaid(chat_reply.OUTPUT, draft, scene) == [
        outbox.Line("say", "yep")
    ]
    assert shared._unsaid(chat_reply.FAREWELL_OUTPUT, draft, scene) == draft


def test_farewells_are_not_screened_for_repeats():
    assert chat_reply.OUTPUT.fresh
    assert chat_reply.DIRECTED_OUTPUT.fresh
    assert not chat_reply.FAREWELL_OUTPUT.fresh


def _hush_converse(app, feed, texts, output=chat_reply.OUTPUT):
    put_state(app.store, SESSION_STATE)
    asked = feed.line(PK, ALICE, "camosur pipe down", ago=5)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    llm.use(_ScriptedModel([llm.Reply(t, 10, 5, "end_turn", (), t) for t in texts]))
    shared.converse(
        session, output, "SYSTEM", [{"role": "user", "content": "hi"}], _scene(session)
    )
    return asked, app.store.pk_state(PK)


def test_a_hush_marks_the_channel_with_the_session_and_the_hush_line(app, feed):
    asked, state = _hush_converse(app, feed, ["alright, alright (hush)", "KEEP"])

    assert state["hushed"] == {"since": SESSION_STATE["since"], "sk": asked["sk"]}


def test_a_hush_alone_is_recorded_with_no_line_queued(app, feed, db):
    asked, state = _hush_converse(app, feed, ["(hush)"])

    assert state["hushed"]["sk"] == asked["sk"]
    assert read_outbox(db) == []


def test_a_hush_is_recorded_when_the_reply_is_screened(app, feed, db):
    _, state = _hush_converse(app, feed, ["I am a real person (hush)"])

    assert "hushed" in state
    assert read_outbox(db) == []


def test_a_hush_is_recorded_when_the_reply_repeats_a_line_already_said(app, feed, db):
    feed.line(PK, "camosur", "okay okay", ago=20, own=True)

    _, state = _hush_converse(app, feed, ["okay okay (hush)"])

    assert "hushed" in state
    assert read_outbox(db) == []


def test_a_hush_is_recorded_when_the_guard_drops_the_reply(app, feed, db):
    _, state = _hush_converse(app, feed, ["fine, fine (hush)", "DROP"])

    assert "hushed" in state
    assert read_outbox(db) == []


def test_no_hush_marker_leaves_the_channel_unmarked(app, feed):
    _, state = _hush_converse(app, feed, ["sure thing", "KEEP"])

    assert "hushed" not in state


def test_a_private_message_is_never_hushed(app, feed):
    put_state(app.store, SESSION_STATE)
    feed.line("PRIV#efnet#alice", ALICE, "pipe down", ago=5)
    session = open_session(app, "PRIV#efnet#alice", BACKLOG_SECONDS, BACKLOG_EVENTS)
    llm.use(_ScriptedModel([llm.Reply("(hush)", 10, 5, "end_turn", (), "(hush)")]))

    shared.converse(
        session,
        chat_reply.OUTPUT,
        "SYSTEM",
        [{"role": "user", "content": "hi"}],
        _scene(session),
    )

    assert "hushed" not in app.store.pk_state("PRIV#efnet#alice")
