# ruff: noqa: F401, F811
import logging
from dataclasses import replace

import pytest

from camosur.brain import biography, context, guard, llm, outbox
from camosur.brain.activity import Output
from camosur.brain.chat import reply as chat_reply
from camosur.brain.store import LockBusy
from camosur.brain.testing import ALICE, BOB, PK, Feed, logged, put_state
from camosur.brain.testing import outbox as read_outbox
from camosur.brain.tests.test_handler import SESSION_STATE, app, clock, feed, here
from camosur.brain.turn import reply as shared
from camosur.brain.turn.people import build_people
from camosur.brain.turn.reply import Scene
from camosur.brain.turn.session import BACKLOG_EVENTS, BACKLOG_SECONDS, open_session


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


def _remembered(store):
    moment = {
        "text": "called every soup a stew, as a bit",
        "first": "2026-11-02",
        "last": "2026-11-19",
        "channel": "efnet##lobby",
    }
    store.put_notes("alice", {"life": [], "style": [], "moments": [moment]})
    fact = biography.Proposal("about", "one younger brother", "said")
    store.admit_facts(biography.Admission((fact,), (), 0), "2026-11-10", "efnet##lobby")


@pytest.mark.parametrize("pk", [PK, "PRIV#efnet#alice"])
def test_facts_and_moments_reach_the_chat_prompt_and_its_guard(app, feed, pk):
    _remembered(app.store)
    texts = ["NO"] * (pk == PK) + ["sure", "KEEP"]
    _, _, model = _converse(app, feed, texts, pk=pk, directed=True)

    (_, system, messages), (_, _, guarded) = model.calls[-2:]
    assert context.MEMORY_RULE in system
    assert "one younger brother" in messages[0]["content"]
    assert "called every soup a stew" in messages[0]["content"]
    assert "one younger brother" in guarded[0]["content"]
    assert "called every soup a stew" in guarded[0]["content"]


@pytest.mark.parametrize(
    ("channel", "shown"), [("efnet##lobby", True), ("efnet##elsewhere", False)]
)
def test_a_said_lately_fact_reaches_the_prompt_and_guard_only_in_its_channel(
    app, feed, channel, shown
):
    fact = biography.Proposal("lately", "painted the shed", "said")
    app.store.admit_facts(biography.Admission((fact,), (), 0), "2026-11-20", channel)
    _, _, model = _converse(app, feed, ["NO", "sure", "KEEP"], directed=True)

    for _, _, messages in model.calls[-2:]:
        assert ("painted the shed" in messages[0]["content"]) is shown


def test_moments_are_built_only_when_asked_for(app, feed):
    """Lookup, slap and the game share `build_people` and do not ask."""
    _remembered(app.store)
    feed.line(PK, ALICE, "hello", ago=5)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)

    assert all(not p.moments for p in build_people(session, session.recent))
    (alice,) = build_people(session, session.recent, moments=True)
    assert [m.text for m in alice.moments] == ["called every soup a stew, as a bit"]
    _, messages = guard.prompt(
        ["hi"], _scene(session).people, session.recent, session.nick
    )
    assert "soup" not in messages[0]["content"]
    assert "brother" not in messages[0]["content"]


def test_build_prompt_uses_channel_timezone_and_calendars_precedence(app, feed, clock):
    from datetime import UTC, datetime

    from camosur.brain.chat.reply import Brief, build_prompt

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


STOP_MARK = "You read an IRC channel"


def _converse(app, feed, texts, line="camosur pipe down", pk=PK, **kwargs):
    put_state(app.store, SESSION_STATE)
    asked = feed.line(pk, ALICE, line, ago=5)
    session = open_session(app, pk, BACKLOG_SECONDS, BACKLOG_EVENTS)
    model = _ScriptedModel([llm.Reply(t, 10, 5, "end_turn", (), t) for t in texts])
    llm.use(model)
    focus = [asked] if kwargs.pop("focus", True) else []
    chat_reply.converse(session, focus, **kwargs)
    return asked, session, model


def _stop_calls(model):
    return [c for c in model.calls if STOP_MARK in c[1]]


def test_a_directed_channel_turn_asks_the_stop_check_once_before_the_reply(app, feed):
    asked, _, model = _converse(app, feed, ["talk", "sure", "KEEP"], directed=True)

    assert STOP_MARK in model.calls[0][1]
    assert len(_stop_calls(model)) == 1
    assert "Lines from alice" in model.calls[0][2][0]["content"]
    assert "camosur pipe down" in model.calls[0][2][0]["content"]


def test_a_stop_check_that_says_yes_marks_the_line_and_leads_the_reply(app, feed):
    asked, session, model = _converse(
        app, feed, ["stop", "alright, alright", "KEEP"], directed=True
    )

    assert session.hushed_at is None
    assert app.store.pk_state(PK)["hushed"]["sk"] == asked["sk"]
    assert context.STOPPED in model.calls[1][2][0]["content"]


@pytest.mark.parametrize("verdict", ["NO", "no.", "maybe", ""])
def test_a_stop_check_that_does_not_say_yes_leaves_the_reply_prompt_alone(
    app, feed, verdict
):
    _, session, model = _converse(app, feed, [verdict, "sure", "KEEP"], directed=True)

    assert session.hushed_at is None
    assert "hushed" not in app.store.pk_state(PK)
    assert context.STOPPED not in model.calls[1][2][0]["content"]


def test_a_failed_stop_check_leaves_the_reply_prompt_alone(app, feed, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(guard, "ask", broken)
    _, session, model = _converse(app, feed, ["sure", "KEEP"], directed=True)

    assert session.hushed_at is None
    assert context.STOPPED not in model.calls[0][2][0]["content"]


def test_a_stop_check_without_budget_leaves_the_reply_prompt_alone(
    app, feed, monkeypatch
):
    monkeypatch.setattr(guard, "ask", lambda *args, **kwargs: None)
    _, session, model = _converse(app, feed, ["sure", "KEEP"], directed=True)

    assert session.hushed_at is None
    assert context.STOPPED not in model.calls[0][2][0]["content"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"directed": False},
        {"directed": False, "other": "bob"},
        {"directed": True, "cue": context.OPENER, "focus": False},
        {"directed": True, "cue": context.FAREWELL, "focus": False},
    ],
)
def test_no_other_chat_turn_asks_the_stop_check(app, feed, kwargs):
    _, session, model = _converse(app, feed, ["sure", "KEEP", "sure"], **kwargs)

    assert _stop_calls(model) == []
    assert session.hushed_at is None


def test_a_private_message_never_asks_the_stop_check(app, feed):
    _, session, model = _converse(
        app,
        feed,
        ["sure", "KEEP"],
        line="shut up",
        pk="PRIV#efnet#alice",
        directed=True,
    )

    assert _stop_calls(model) == []
    assert session.hushed_at is None


class _ToolModel:
    """Scripted replies, recording the messages and tools of every call."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def complete(
        self, route, system, messages, temperature=llm.TEMPERATURE, tools=None
    ):
        self.calls.append(
            (route.model_id, system, list(messages), [t.name for t in tools or ()])
        )
        return self.responses.pop(0)

    def banter(self):
        return [c for c in self.calls if c[0] == "model.a"]


def _says(text):
    return llm.Reply(text, 10, 5, "end_turn", (), text)


def _searches(words):
    use = llm.ToolUse("t1", "search_log", {"words": words})
    return llm.Reply("", 10, 5, "tool_use", (use,), "")


def _asked_about_the_past(app, feed, replies, pk=PK, source=ALICE, **kwargs):
    put_state(app.store, SESSION_STATE)
    feed.line(pk, ALICE, "lunch was leek and potato", ago=40 * 86400)
    asked = feed.line(pk, source, "camosur what was lunch that time", ago=5)
    session = open_session(app, pk, BACKLOG_SECONDS, BACKLOG_EVENTS)
    model = _ToolModel(replies)
    llm.use(model)
    kwargs.setdefault("directed", True)
    out = chat_reply.converse(session, [asked], **kwargs)
    return out, session, model


def test_a_line_for_camosur_is_answered_with_a_search_of_the_log(app, feed, caplog):
    out, _, model = _asked_about_the_past(
        app,
        feed,
        [
            _says("NO"),
            _searches(["lunch"]),
            _says("leek and potato, wasn't it"),
            _says("KEEP"),
        ],
    )

    first, second = model.banter()
    assert first[3] == second[3] == ["search_log"]
    result = second[2][-1].tool_results[0]
    assert "<alice> lunch was leek and potato" in result.text
    assert "what was lunch that time" not in result.text
    assert [line.text for line in out] == ["leek and potato, wasn't it"]
    assert "recall searches=1 hits=1" in logged(caplog)


def test_a_reply_that_needs_no_search_is_one_call_and_logs_none(app, feed, caplog):
    _, _, model = _asked_about_the_past(
        app, feed, [_says("NO"), _says("no idea"), _says("KEEP")]
    )

    assert len(model.banter()) == 1
    assert "recall" not in logged(caplog)


def test_a_redraft_keeps_the_search_and_offers_the_tool(app, feed):
    _, _, model = _asked_about_the_past(
        app,
        feed,
        [
            _says("NO"),
            _searches(["lunch"]),
            _says("you eat like a pig"),
            _says("DROP: insult"),
            _says("leek and potato"),
            _says("KEEP"),
        ],
    )

    redraft = model.banter()[-1]
    assert redraft[3] == ["search_log"]
    assert any(isinstance(m, llm.Turn) and m.tool_results for m in redraft[2])


@pytest.mark.parametrize(
    "kwargs",
    [
        {"directed": False},
        {"directed": False, "other": "bob"},
        {"directed": True, "cue": context.CATCHUP},
        {"directed": True, "cue": context.FAREWELL},
    ],
)
def test_no_other_chat_turn_is_offered_the_search(app, feed, kwargs):
    _, _, model = _asked_about_the_past(app, feed, [_says("sure")] * 4, **kwargs)

    assert [c[3] for c in model.calls] == [[]] * len(model.calls)


def test_a_line_for_camosur_that_is_not_about_the_past_is_offered_no_search(app, feed):
    put_state(app.store, SESSION_STATE)
    asked = feed.line(PK, ALICE, "camosur you around?", ago=5)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    model = _ToolModel([_says("NO"), _says("yeah"), _says("KEEP")])
    llm.use(model)

    chat_reply.converse(session, [asked], directed=True)

    assert [c[3] for c in model.calls] == [[], [], []]


def test_without_a_model_no_search_is_offered(app, feed):
    routes = {
        **app.config.routes,
        "banter": replace(app.config.routes["banter"], model_id=llm.OFFLINE),
    }
    app.config = replace(app.config, routes=routes)

    _, _, model = _asked_about_the_past(app, feed, [_says("NO"), _says("...")] * 3)

    assert [c[3] for c in model.calls] == [[]] * len(model.calls)


def test_someone_else_using_the_nick_is_not_offered_the_private_log(app, feed):
    _, _, model = _asked_about_the_past(
        app,
        feed,
        [_says("no idea"), _says("KEEP")],
        pk="PRIV#efnet#alice",
        source="alice!~mallory@198.51.100.99",
    )

    assert [c[3] for c in model.calls] == [[], []]


def test_a_private_message_searches_only_itself(app, feed):
    feed.line(PK, ALICE, "lunch in the channel was ramen", ago=86400)
    _, _, model = _asked_about_the_past(
        app,
        feed,
        [_searches(["lunch"]), _says("leek and potato"), _says("KEEP")],
        pk="PRIV#efnet#alice",
    )

    result = model.banter()[1][2][-1].tool_results[0]
    assert "leek and potato" in result.text
    assert "ramen" not in result.text


def test_a_turn_that_lost_its_lock_makes_no_further_call(app, feed):
    put_state(app.store, SESSION_STATE)
    asked = feed.line("PRIV#efnet#alice", ALICE, "evening", ago=5)
    session = open_session(app, "PRIV#efnet#alice", BACKLOG_SECONDS, BACKLOG_EVENTS)
    session.holder = "someone-who-lost-it"
    model = _ToolModel([_says("sure")])
    llm.use(model)

    with pytest.raises(LockBusy):
        chat_reply.converse(session, [asked], directed=True)

    assert model.calls == []


def test_a_known_person_on_another_persons_nick_finds_none_of_their_private_log(
    app, feed, db
):
    db.put("MASK", "bob#1", {"handle": "bob", "mask": "*!*bob@198.51.100.7"})
    pk = "PRIV#efnet#bob"
    feed.line(pk, BOB, "lunch was with my oncologist", ago=9 * 86400)
    feed.line(pk, "camosur", "hope lunch helped, bob", own=True, ago=9 * 86400 - 5)

    _, _, model = _asked_about_the_past(
        app,
        feed,
        [_searches(["lunch"]), _says("no idea"), _says("KEEP")],
        pk=pk,
        source="bob!~alice@203.0.113.5",
    )

    result = model.banter()[1][2][-1].tool_results[0]
    assert "oncologist" not in result.text
    assert "hope lunch helped" not in result.text


def test_a_private_search_finds_camosurs_answers_to_the_asker(app, feed):
    pk = "PRIV#efnet#alice"
    feed.line(pk, ALICE, "what goes with leeks", ago=9 * 86400)
    feed.line(pk, "camosur", "thyme, always", own=True, ago=9 * 86400 - 5)

    _, _, model = _asked_about_the_past(
        app, feed, [_searches(["leeks"]), _says("thyme"), _says("KEEP")], pk=pk
    )

    assert "thyme, always" in model.banter()[1][2][-1].tool_results[0].text
