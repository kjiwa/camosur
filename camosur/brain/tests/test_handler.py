import random
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from botocore.exceptions import ClientError

from camosur.brain import context, llm
from camosur.brain import outbox as outbox_module
from camosur.brain.app import App
from camosur.brain.chat import chattiness, policy, upkeep
from camosur.brain.chat import marks as marks_module
from camosur.brain.chat.store import chat_store
from camosur.brain.config import Budget, Config, NetworkConfig, Route
from camosur.brain.lines import names
from camosur.brain.seen import SEEN
from camosur.brain.store import LockBusy
from camosur.brain.tests.conftest import logged
from camosur.brain.tests.schedule_support import WEEK_ITEM
from camosur.brain.tests.state_support import put_state
from camosur.brain.turn import marks, queue, signoff
from camosur.brain.turn.serve import serve_batch, tick
from camosur.brain.turn.session import open_session
from camosur.brain.west_marches.store import campaign_store
from camosur.shared.keys import chan_pk, event_sk, iso

PK = "CHAN#efnet##lobby"
STOP_CHECK_USD = 100 * 0.1e-6 + 10 * 0.4e-6
ALICE = "alice!~alice@203.0.113.5"
BOB = "bob!~bob@198.51.100.7"
OWNER_PREFIX = "daVE|!~erin@2001:db8:754:3c00:1:2:3:4"
CONFIG = Config(
    timezone="America/Los_Angeles",
    owner_handle="erin",
    networks={
        "efnet": NetworkConfig(
            "efnet", ("camosur", "camosur_"), ("*!*erin@2001:db8:754:3c??:*",)
        )
    },
    routes={
        "banter": Route("model.a", True, 300, 1.0, 4.0),
        "west_marches": Route("model.a", True, 400, 1.0, 4.0),
        "guard": Route("model.g", False, 5, 0.1, 0.4),
    },
    budget=Budget(
        usd_per_day=1.0, usd_per_month=20.0, soft_ratio=0.8, lines_per_hour=30
    ),
)
FRIDAY_8PM = datetime(2026, 11, 20, 20, tzinfo=ZoneInfo("America/Los_Angeles"))
HERE_STATE = {
    "here": True,
    "until": "2026-11-20T21:00:00",
    "window_end": "2026-11-20T23:45:00",
}


class StubRng(random.Random):
    """random() is fixed; uniform and choice take the first option."""

    def __init__(self, value=0.0):
        super().__init__(0)
        self.value = value

    def random(self):
        return self.value

    def uniform(self, a, b):
        return a

    def choice(self, seq):
        return seq[0]


class FakeBedrock:
    def __init__(self):
        self.calls = []
        self.text = "yo"
        self.guard_text = "KEEP"
        self.stop_text = "NO"
        self.stop_calls = []
        self.guard_calls = []
        self.guard_error = None
        self.error = None
        self.texts = []

    def converse(self, **kwargs):
        if kwargs["modelId"] == "model.g":
            if kwargs["system"][0]["text"].startswith("You read an IRC channel"):
                self.stop_calls.append(kwargs)
                return self._answer(self.stop_text)
            self.guard_calls.append(kwargs)
            if self.guard_error:
                raise self.guard_error
            return self._answer(self.guard_text)
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        step = self.texts.pop(0) if self.texts else self.text
        if isinstance(step, Exception):
            raise step
        return self._answer(step)

    @staticmethod
    def _answer(text):
        return {
            "output": {"message": {"content": [{"text": text}]}},
            "stopReason": "end_turn",
            "usage": {"inputTokens": 100, "outputTokens": 10},
        }


class Feed:
    """Writes events as the relay would and returns them."""

    def __init__(self, db, clock):
        self.db = db
        self.clock = clock
        self.seq = 0

    def line(self, pk, source, text, kind="say", ago=5, own=False):
        attrs = {"self": True} if own else {}
        return self.event(pk, kind, source, ago, {"text": text, **attrs})

    def event(self, pk, kind, source, ago=5, attrs=None):
        self.seq += 1
        sk = event_sk(self.clock.now - ago, self.seq)
        fields = {"kind": kind, "source": source, **(attrs or {})}
        self.db.put(pk, sk, fields)
        return {"pk": pk, "sk": sk, **fields}


def deliver(app, *events):
    """Serves the events per pk in sk order, as the feed does."""
    batches = {}
    for event in sorted(events, key=lambda e: e["sk"]):
        batches.setdefault(event["pk"], []).append(event)
    for pk, batch in batches.items():
        serve_batch(app, pk, batch)


@pytest.fixture
def clock(clock):
    clock.now = FRIDAY_8PM.timestamp()
    return clock


@pytest.fixture
def bedrock(monkeypatch):
    fake = FakeBedrock()
    monkeypatch.setattr(llm, "_model", llm.ConverseChatModel(fake))
    return fake


@pytest.fixture
def app(store, persona, db):
    db.put(
        PK,
        "META",
        {"network": "efnet", "name": "#lobby", "joined": True, "chattiness": 3},
    )
    db.put("MASK", "alice#1", {"handle": "alice", "mask": "*!*alice@203.0.113.5"})
    db.put("SELF", "SCHEDULE", {**WEEK_ITEM})
    return App(CONFIG, persona, store, StubRng())


@pytest.fixture
def here(store):
    put_state(store, HERE_STATE)


@pytest.fixture
def feed(db, clock):
    return Feed(db, clock)


def outbox(db):
    return db.between("OUTBOX")


def test_addressed_line_while_here_queues_delayed_items(
    app, here, feed, bedrock, db, clock
):
    bedrock.text = "yo alice\nwhat's up"
    line = feed.line(PK, ALICE, "camosur: hey")

    deliver(app, line)

    items = outbox(db)
    assert [(i["target"], i["kind"]) for i in items] == [("#lobby", "say")] * 2
    assert sorted(i["text"] for i in items) == ["what's up", "yo alice"]
    assert all(i["sk"][:24] > iso(clock.now + 2) for i in items)
    (call,) = bedrock.calls
    assert call["modelId"] == "model.a"
    assert "camosur: hey" in call["messages"][0]["content"][0]["text"]
    assert app.store.spend("2026-11-20", "2026-11")[0] > 0


def test_addressed_line_while_away_in_a_window_summons_a_delayed_reply(
    app, feed, bedrock, db, clock, store
):
    line = feed.line(PK, ALICE, "camosur: hey")

    deliver(app, line)

    assert store.presence("efnet")["here"] is True
    (call,) = bedrock.calls
    assert "Lines for you" in call["messages"][0]["content"][0]["text"]
    (item,) = outbox(db)
    assert item["sk"][:24] > iso(clock.now + outbox_module.NOTICE_SECONDS[0])


def test_a_summon_logs_its_presence_change(app, feed, bedrock, db, caplog):
    caplog.set_level("INFO")

    deliver(app, feed.line(PK, ALICE, "camosur: hey"))

    assert "presence change=summon until=" in logged(caplog)


def test_with_no_stored_schedule_camosur_never_arrives_on_its_own(
    app, feed, bedrock, db, store
):
    db.delete("SELF", "SCHEDULE")

    tick(app)
    deliver(app, feed.line(PK, ALICE, "camosur: hey"))

    assert not store.presence("efnet").get("here")
    assert bedrock.calls == []


def test_channels_on_unconfigured_networks_are_not_ticked_or_chatty(app, db, caplog):
    pk = "CHAN#tilde##bots"
    db.put(pk, "META", {"network": "tilde", "name": "#bots", "joined": True})

    tick(app)

    assert "tick channels=1 " in logged(caplog)
    assert open_session(app, pk, 60, 10).chattiness == 0
    assert open_session(app, PK, 60, 10).chattiness == 3


def test_a_channel_waiting_for_its_owner_is_not_ticked(app, db, caplog):
    tick(app)
    db.put("NET#efnet", "WAITING", {"channels": ["#lobby"]})
    tick(app)

    assert [
        line for line in logged(caplog).splitlines() if "tick channels=" in line
    ] == [
        "tick channels=1 busy=0 failed=0",
        "tick channels=0 busy=0 failed=0",
    ]


def test_a_stored_one_off_window_lets_a_tick_arrive_outside_the_weekly_ones(
    app, db, clock, store
):
    clock.now = FRIDAY_8PM.timestamp() - 5 * 3600
    tick(app)
    assert not store.presence("efnet").get("here")

    start = FRIDAY_8PM - timedelta(hours=5)
    cs = chat_store(store)
    week = cs.week(start.tzinfo).with_extra(start, start + timedelta(hours=1))
    cs.put_week(week, start)
    tick(app)

    assert store.presence("efnet")["here"] is True
    assert store.presence("efnet")["window_end"] == "2026-11-20T16:00:00"


def test_unaddressed_line_while_away_does_not_summon(app, feed, bedrock, db, store):
    deliver(app, feed.line(PK, ALICE, "anyone around"))

    assert bedrock.calls == []
    assert not store.presence("efnet").get("here")


def test_summon_waits_for_a_window_and_the_end_of_a_rest(
    app, feed, bedrock, db, clock, store
):
    afternoon = clock.now - 5 * 3600
    clock.now = afternoon
    deliver(app, feed.line(PK, ALICE, "camosur: hey"))
    assert bedrock.calls == []

    clock.now = afternoon + 5 * 3600
    store.update_presence("efnet", {"rested_until": "2026-11-20T20:30:00"})
    deliver(app, feed.line(PK, ALICE, "camosur: you there?"))
    assert bedrock.calls == []
    assert outbox(db) == []


def test_tick_answers_each_person_once_after_a_window_opens(
    app, feed, bedrock, db, clock
):
    afternoon = clock.now - 5 * 3600
    clock.now = afternoon
    first = feed.line(PK, ALICE, "camosur: hey", ago=40)
    second = feed.line(PK, ALICE, "camosur: you there?", ago=30)
    third = feed.line(PK, BOB, "hi camosur", ago=20)
    feed.line(PK, BOB, "just chatting", ago=10)
    deliver(app, first, second, third)
    assert bedrock.calls == []

    clock.now = afternoon + 5 * 3600
    bedrock.texts = ["yo", "hey"]
    tick(app)

    assert app.store.presence("efnet")["here"] is True
    assert len(bedrock.calls) == 2
    assert len(outbox(db)) == 2

    tick(app)

    assert len(bedrock.calls) == 2


def test_an_old_question_reaches_the_model_with_the_newer_greeting(
    app, here, feed, bedrock
):
    feed.line(PK, ALICE, "camosur are you a friend of grace?", ago=11 * 3600)
    feed.line(PK, ALICE, "camosur speak friend", ago=60)

    tick(app)

    (call,) = bedrock.calls
    text = call["messages"][0]["content"][0]["text"]
    focus = text.split(context.DIRECTED)[1]
    assert "friend of grace" in focus
    assert "speak friend" in focus


def test_a_summon_also_answers_lines_addressed_while_away(
    app, feed, bedrock, db, clock
):
    afternoon = clock.now - 5 * 3600
    clock.now = afternoon
    deliver(app, feed.line(PK, BOB, "camosur: question?"))
    assert bedrock.calls == []

    clock.now = afternoon + 5 * 3600
    bedrock.texts = ["yo", "hey"]
    deliver(app, feed.line(PK, ALICE, "camosur: hi"))

    assert len(bedrock.calls) == 2
    assert len(outbox(db)) == 2


def test_backlog_ignores_lines_before_camosurs_last_line(app, here, feed, bedrock):
    feed.line(PK, ALICE, "camosur: old", ago=60)
    feed.line(PK, "camosur", "sure", ago=50, own=True)

    tick(app)

    assert bedrock.calls == []


def test_a_silent_ambient_turn_does_not_bury_a_highlight_made_while_away(
    app, here, feed, bedrock
):
    feed.line(PK, ALICE, "camosur: you around?", ago=300)
    app.rng.value = 0.0
    bedrock.text = outbox_module.SILENCE

    deliver(app, feed.line(PK, BOB, "anyone watching the game", ago=1))

    (call,) = bedrock.calls
    focus = call["messages"][0]["content"][0]["text"].split("Lines for you")[1]
    assert "camosur: you around?" in focus


def test_a_follow_up_from_the_person_camosur_is_talking_with_is_answered_directed(
    app, here, feed, bedrock, db
):
    app.rng.value = 0.99
    feed.line(PK, ALICE, "camosur: how was the day", ago=120)
    feed.line(PK, "camosur", "long", ago=100, own=True)

    deliver(app, feed.line(PK, ALICE, "ugh, so you work in IT?", ago=5))

    (call,) = bedrock.calls
    assert "Lines for you" in call["messages"][0]["content"][0]["text"]


def test_a_tick_logs_how_many_lines_the_backlog_answer_queued(
    app, here, feed, bedrock, caplog
):
    bedrock.text = "yo\nsure"
    feed.line(PK, ALICE, "camosur: hey", ago=30)

    tick(app)

    assert "kind=backlog heard=1 addressed=1 action=answer said=2\n" in logged(caplog)


def test_self_line_is_not_answered(app, here, feed, bedrock, db):
    line = feed.line(PK, "camosur", "camosur: talking to myself", own=True)

    deliver(app, line)

    assert bedrock.calls == []
    assert outbox(db) == []


@pytest.mark.parametrize("source", ["alice!~alice@203.0.113.5", "camosur!~c@h.example"])
def test_join_gives_no_outbox_item(app, here, feed, bedrock, db, source):
    app.rng.value = 0.0
    join = feed.event(PK, "JOIN", source)

    deliver(app, join)

    assert bedrock.calls == []
    assert outbox(db) == []


@pytest.mark.parametrize(
    ("chattiness", "roll", "calls"), [(0, 0.0, 0), (3, 0.29, 1), (3, 0.31, 0)]
)
def test_unprompted_turn_follows_chattiness(
    app, here, feed, bedrock, db, chattiness, roll, calls
):
    db.put(
        PK,
        "META",
        {
            "network": "efnet",
            "name": "#lobby",
            "joined": True,
            "chattiness": chattiness,
        },
    )
    app.rng.value = roll

    deliver(app, feed.line(PK, BOB, "anyone watching the game"))

    assert len(bedrock.calls) == calls


def test_chattiness_zero_still_answers_when_addressed(app, here, feed, bedrock, db):
    db.put(
        PK,
        "META",
        {"network": "efnet", "name": "#lobby", "joined": True, "chattiness": 0},
    )

    deliver(app, feed.line(PK, BOB, "camosur, you around?"))

    assert len(bedrock.calls) == 1


@pytest.mark.parametrize(("chattiness", "calls"), [(0, 0), (1, 1)])
def test_a_conversation_camosur_joined_gets_a_turn_for_every_batch(
    app, session, feed, bedrock, db, chattiness, calls
):
    db.put(
        PK,
        "META",
        {
            "network": "efnet",
            "name": "#lobby",
            "joined": True,
            "chattiness": chattiness,
        },
    )
    app.rng.value = 0.0
    feed.line(PK, "camosur", "hello", ago=1500, own=True)

    deliver(app, feed.line(PK, BOB, "so you work at a bakery?"))

    assert len(bedrock.calls) == calls
    if calls:
        text = bedrock.calls[0]["messages"][0]["content"][0]["text"]
        assert "may not be meant for you" in text


@pytest.mark.parametrize("level", range(1, len(chattiness.LEVELS)))
def test_an_unheard_camosur_does_not_roll_for_a_room_line(
    app, session, feed, bedrock, db, caplog, level
):
    set_chattiness(db, level)
    feed.line(PK, "camosur", "hello", ago=60, own=True)
    app.rng.value = 0.0

    deliver(app, feed.line(PK, BOB, STATEMENT))

    assert bedrock.calls == []
    assert "action=ignored\n" in logged(caplog)


def test_an_unheard_camosur_does_not_roll_for_a_line_to_another_nick(
    app, session, feed, bedrock, caplog
):
    feed.line(PK, ALICE, "hello", ago=90)
    feed.line(PK, "camosur", "hello", ago=60, own=True)
    app.rng.value = 0.0

    deliver(app, feed.line(PK, BOB, "alice: anyone watching the game"))

    assert bedrock.calls == []
    assert "action=ignored\n" in logged(caplog)


def test_rolls_resume_when_the_thread_window_since_camosur_spoke_has_passed(
    app, session, feed, bedrock, caplog
):
    feed.line(PK, "camosur", "hello", ago=1500, own=True)
    app.rng.value = 0.0

    deliver(app, feed.line(PK, BOB, STATEMENT))

    assert len(bedrock.calls) == 1
    assert "action=unprompted" in logged(caplog)


def test_a_line_before_the_session_does_not_make_a_turn_engaged(
    app, feed, bedrock, store, caplog
):
    put_state(store, {**HERE_STATE, "since": "2026-11-20T19:55:00"})
    feed.line(PK, "camosur", "bye all", ago=480, own=True)
    app.rng.value = 0.99

    deliver(app, feed.line(PK, BOB, STATEMENT))

    assert bedrock.calls == []
    assert "action=pass chance=0.30\n" in logged(caplog)


def test_a_burst_by_one_person_naming_no_one_draws_one_room_roll(
    app, here, feed, bedrock, caplog
):
    app.rng.value = 0.99

    deliver(
        app,
        feed.line(PK, BOB, "my temps are fine", ago=30),
        feed.line(PK, BOB, "idle at 40", ago=20),
        feed.line(PK, BOB, "keeping them in check", ago=10),
    )

    out = logged(caplog)
    assert out.count("turn ") == 1
    assert "heard=3 addressed=0 action=pass chance=0.30\n" in out
    assert bedrock.calls == []


@pytest.mark.parametrize(("roll", "calls"), [(0.29, 1), (0.31, 0)])
def test_a_line_for_another_nick_rolls_the_plain_chime_with_a_cue(
    app, session, feed, bedrock, caplog, roll, calls
):
    feed.line(PK, "camosur", "hello", ago=1500, own=True)
    feed.line(PK, ALICE, "morning", ago=50)
    app.rng.value = roll

    deliver(app, feed.line(PK, BOB, "alice: anyone watching the game"))

    action = "other" if calls else "pass"
    said = " said=1" if calls else ""
    assert f"others=1 action={action} chance=0.30{said}\n" in logged(caplog)
    assert len(bedrock.calls) == calls
    if calls:
        text = bedrock.calls[0]["messages"][0]["content"][0]["text"]
        assert (
            "This line is for alice. Join only if you have something that fits" in text
        )
        assert f"else reply {outbox_module.SILENCE}." in text
        assert "may not be meant for you" not in text


def test_a_statement_from_the_person_camosur_was_talking_to_is_answered_unrolled(
    app, here, feed, bedrock, caplog
):
    app.rng.value = 0.99
    feed.line(PK, ALICE, "camosur: how was the day", ago=120)
    feed.line(PK, "camosur", "long", ago=100, own=True)

    deliver(app, feed.line(PK, ALICE, "lol the game is on", ago=5))

    (call,) = bedrock.calls
    text = call["messages"][0]["content"][0]["text"]
    assert context.FOLLOWUP in text
    assert "action=answer" in logged(caplog)


def test_a_line_naming_camosur_keeps_the_directed_prompt(app, here, feed, bedrock):
    deliver(app, feed.line(PK, ALICE, "camosur: how was the day"))

    (call,) = bedrock.calls
    text = call["messages"][0]["content"][0]["text"]
    assert context.DIRECTED in text
    assert context.FOLLOWUP not in text


ROOM_QUESTION = "has anyone here ever baked sourdough?"


def ask_room(feed, ago):
    feed.line(PK, "camosur", ROOM_QUESTION, ago=ago, own=True)


def test_a_late_answer_to_camosurs_room_question_goes_to_the_model_unrolled(
    app, session, feed, bedrock, caplog
):
    ask_room(feed, ago=67 * 60)
    app.rng.value = 0.99

    deliver(
        app,
        feed.line(PK, BOB, "once, it never rose", ago=20),
        feed.line(PK, BOB, "too cold I think", ago=5),
    )

    (call,) = bedrock.calls
    assert "may not be meant for you" in call["messages"][0]["content"][0]["text"]
    assert "heard=2 addressed=0 action=late chance=1.00 said=1\n" in logged(caplog)


def test_a_late_answer_is_the_focus_when_someone_else_speaks_in_the_same_batch(
    app, session, feed, bedrock, db
):
    ask_room(feed, ago=67 * 60)
    app.rng.value = 0.99

    deliver(
        app,
        feed.line(PK, BOB, "once, it never rose", ago=20),
        feed.line(PK, ALICE, "lunch time here", ago=5),
    )

    (call,) = bedrock.calls
    text = call["messages"][0]["content"][0]["text"]
    focus = text.split("may not be meant for you")[1]
    assert "once, it never rose" in focus
    assert "lunch time here" not in focus
    assert outbox(db)[0]["reply_to"] == "bob"


def test_a_prompt_answer_to_camosurs_room_question_is_answered_directed(
    app, session, feed, bedrock, caplog
):
    ask_room(feed, ago=5 * 60)
    app.rng.value = 0.99

    deliver(
        app,
        feed.line(PK, BOB, "once, it never rose", ago=20),
        feed.line(PK, BOB, "too cold I think", ago=5),
    )

    (call,) = bedrock.calls
    text = call["messages"][0]["content"][0]["text"]
    assert context.FOLLOWUP in text
    assert "may not be meant for you" not in text
    out = logged(caplog)
    assert "action=answer" in out
    assert "action=ignored" not in out


def test_a_declined_late_answer_costs_no_second_call(
    app, session, feed, bedrock, db, caplog
):
    ask_room(feed, ago=67 * 60)
    app.rng.value = 0.99
    bedrock.text = outbox_module.SILENCE

    deliver(app, feed.line(PK, BOB, "once, it never rose", ago=20))
    deliver(app, feed.line(PK, BOB, "too cold I think", ago=5))

    assert len(bedrock.calls) == 1
    assert outbox(db) == []
    assert logged(caplog).count("action=late") == 1


def queue_line(app, text, target="#lobby", seconds=20):
    line = outbox_module.Line("say", text)
    app.store.put_outbox(
        outbox_module.items("efnet", target, [line], [seconds], app.store.clock())
    )


def test_queued_lines_show_in_the_transcript_as_own_lines(app, session, feed, bedrock):
    queue_line(app, "glad it worked out")

    deliver(app, feed.line(PK, BOB, "camosur: and now?"))

    text = bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert "20:00 <camosur> glad it worked out" in text


def test_an_unaddressed_batch_with_a_queued_line_is_queued_with_no_call(
    app, session, feed, bedrock, caplog
):
    feed.line(PK, "camosur", "hello", ago=60, own=True)
    queue_line(app, "glad it worked out")
    app.rng.value = 0.0

    deliver(app, feed.line(PK, BOB, STATEMENT))

    assert bedrock.calls == []
    assert "action=queued\n" in logged(caplog)


def test_a_line_queued_for_another_target_does_not_count(
    app, session, feed, bedrock, caplog
):
    feed.line(PK, "camosur", "hello", ago=1500, own=True)
    queue_line(app, "hi there", target="alice")
    app.rng.value = 0.0

    deliver(app, feed.line(PK, BOB, STATEMENT))

    assert len(bedrock.calls) == 1
    assert "action=unprompted chance=0.30 said=1\n" in logged(caplog)


def conversation_block(call):
    text = call["messages"][0]["content"][0]["text"]
    return text.split("Conversation in")[1].split("\n\n")[0]


def test_a_queued_own_line_reads_before_the_line_being_answered(
    app, session, feed, bedrock
):
    queue_line(app, "glad it worked out")

    deliver(app, feed.line(PK, BOB, "camosur: and now?"))

    block = conversation_block(bedrock.calls[0])
    assert block.index("glad it worked out") < block.index("camosur: and now?")


def test_a_sent_own_line_newer_than_the_line_being_answered_reads_before_it(
    app, session, feed, bedrock
):
    asked = feed.line(PK, BOB, "camosur: and now?", ago=30)
    feed.line(PK, "camosur", "glad it worked out", ago=10, own=True)

    deliver(app, asked)

    block = conversation_block(bedrock.calls[0])
    assert block.index("glad it worked out") < block.index("camosur: and now?")


def test_a_directed_draft_repeating_an_own_line_is_redrafted_once(
    app, here, feed, bedrock, db, caplog
):
    caplog.set_level("INFO")
    feed.line(PK, "camosur", "sure thing", ago=60, own=True)
    bedrock.texts = ["sure thing", "give me a minute"]

    deliver(app, feed.line(PK, BOB, "camosur: can you check?", ago=5))

    assert len(bedrock.calls) == 2
    assert [i["text"] for i in outbox(db)] == ["give me a minute"]
    assert "screen drop reason=repeat" in logged(caplog)


def test_an_ambient_draft_repeating_an_own_line_queues_nothing_and_is_not_redrafted(
    app, session, feed, bedrock, db, caplog
):
    caplog.set_level("INFO")
    feed.line(PK, "camosur", "hello", ago=1500, own=True)
    app.rng.value = 0.0
    bedrock.text = "hello"

    deliver(app, feed.line(PK, BOB, STATEMENT))

    assert len(bedrock.calls) == 1
    assert outbox(db) == []
    assert "screen drop reason=repeat" in logged(caplog)


def test_a_draft_repeating_one_own_line_queues_only_the_new_line(
    app, here, feed, bedrock, db
):
    feed.line(PK, "camosur", "sure thing", ago=60, own=True)
    bedrock.text = "sure thing\nbut check the date"

    deliver(app, feed.line(PK, BOB, "camosur: can you check?", ago=5))

    assert len(bedrock.calls) == 1
    assert [i["text"] for i in outbox(db)] == ["but check the date"]


def test_the_repeat_screen_ignores_case_and_runs_of_whitespace(
    app, session, feed, bedrock, db
):
    feed.line(PK, "camosur", "Sure  thing,   friend", ago=60, own=True)
    app.rng.value = 0.0
    bedrock.text = "sure thing, FRIEND"

    deliver(app, feed.line(PK, BOB, STATEMENT))

    assert outbox(db) == []


def test_a_lookup_reply_equal_to_an_earlier_own_line_still_goes_out(
    app, feed, bedrock, db, clock
):
    SEEN.reset()
    app.store.put_channel_seen(
        PK,
        "bob",
        {"nick": "bob", "kind": "say", "seen_at": int(clock.now - 180), "text": "hi"},
    )
    feed.line(PK, "camosur", "bob was in #lobby 3 minutes ago.", ago=60, own=True)
    bedrock.text = "bob was in #lobby 3 minutes ago."

    deliver(app, feed.line(PK, ALICE, "!seen bob"))

    assert [i["text"] for i in outbox(db)] == ["bob was in #lobby 3 minutes ago."]


def test_the_unprompted_roll_applies_again_after_the_conversation_goes_quiet(
    app, here, feed, bedrock
):
    app.rng.value = 0.99
    feed.line(PK, "camosur", "hello", ago=3600, own=True)

    deliver(app, feed.line(PK, BOB, "nice"))

    assert bedrock.calls == []


def test_each_turn_logs_counts_and_the_action_only(app, here, feed, bedrock, caplog):
    deliver(app, feed.line(PK, ALICE, "camosur: hey"))

    assert "turn kind=channel heard=1 addressed=1 action=answer said=1\n" in logged(
        caplog
    )


def test_lock_contention_raises_and_lock_is_released_after(
    app, here, feed, bedrock, store
):
    store.acquire_lock(PK, "other")
    line = feed.line(PK, ALICE, "camosur: hi")

    with pytest.raises(LockBusy):
        deliver(app, line)

    assert bedrock.calls == []
    store.release_lock(PK, "other")
    deliver(app, line)
    assert len(bedrock.calls) == 1
    store.acquire_lock(PK, "again")


def test_non_owner_priv_line_is_ignored(app, here, feed, bedrock, db):
    line = feed.line("PRIV#efnet#bob", BOB, "got a minute?")

    deliver(app, line)

    assert outbox(db) == []
    assert bedrock.calls == []
    assert app.store.pk_state("PRIV#efnet#bob")["answered"] == line["sk"]


def test_a_model_action_line_is_never_sent(app, here, feed, bedrock, db):
    bedrock.text = "/me waves\nhey bob"

    deliver(app, feed.line(PK, BOB, "camosur!"))

    (item,) = outbox(db)
    assert (item["kind"], item["text"]) == ("say", "hey bob")


def test_a_reply_that_is_only_an_action_sends_nothing(app, here, feed, bedrock, db):
    bedrock.text = "/me waves"

    deliver(app, feed.line(PK, BOB, "camosur!"))

    assert outbox(db) == []
    assert bedrock.guard_calls == []


def test_the_prompt_transcript_has_local_times(app, here, feed, bedrock):
    deliver(app, feed.line(PK, BOB, "camosur!", ago=120))

    text = bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert "19:58 <bob> camosur!" in text


def test_screen_drops_a_claim_to_be_human(app, here, feed, bedrock, db):
    bedrock.text = "i'm a real human"

    deliver(app, feed.line(PK, BOB, "camosur: are you a bot?"))

    assert outbox(db) == []


def test_seen_is_written_for_certain_links_only(app, here, feed, store, bedrock):
    deliver(app, feed.line(PK, ALICE, "hello"), feed.line(PK, BOB, "hi"))

    seen = store.seen("alice", "efnet")
    assert (seen["prefix"], seen["connected"], seen["confidence"]) == (
        ALICE,
        True,
        "certain",
    )
    assert store.seen("GUEST#~bob@198.51.100.7", "efnet") == {}


def test_quit_and_nick_update_seen(app, feed, store):
    deliver(app, feed.event(PK, "NICK", ALICE, attrs={"new_nick": "alice_"}))
    assert store.seen("alice", "efnet")["prefix"] == "alice_!~alice@203.0.113.5"

    deliver(app, feed.event(PK, "QUIT", "alice_!~alice@203.0.113.5"))
    assert store.seen("alice", "efnet")["connected"] is False


def test_probable_link_notifies_the_owner_once_and_is_not_recorded_in_seen(
    app, feed, store, db
):
    store.put_seen(
        "alice",
        "efnet",
        {
            "prefix": ALICE,
            "connected": False,
            "confidence": "certain",
            "seen_at": int(store.clock()) - 60,
        },
    )
    db.put(PK, "MEMBERS", {"members": {"dave": OWNER_PREFIX}})
    moved = "alice_!~alice@203.0.113.77"

    deliver(app, feed.line(PK, moved, "hello"))
    deliver(app, feed.line(PK, moved, "hello again"))

    (notice,) = outbox(db)
    assert (notice["target"], notice["kind"]) == ("daVE|", "notice")
    assert "mask add alice" in notice["text"]
    assert store.seen("alice", "efnet")["prefix"] == ALICE
    assert db.get("PERSON#alice", "PROBABLE#efnet:alice@203.0.113")


def test_a_probable_link_first_seen_in_a_dm_still_notifies_the_owner_in_a_channel(
    app, feed, store, db
):
    store.put_seen(
        "alice",
        "efnet",
        {
            "prefix": ALICE,
            "connected": False,
            "confidence": "certain",
            "seen_at": int(store.clock()) - 60,
        },
    )
    db.put(PK, "MEMBERS", {"members": {"dave": OWNER_PREFIX}})
    moved = "alice_!~alice@203.0.113.77"

    deliver(app, feed.line("PRIV#efnet#alice_", moved, "hello"))
    assert outbox(db) == []
    assert db.get("PERSON#alice", "PROBABLE#efnet:alice@203.0.113") is None

    deliver(app, feed.line(PK, moved, "hello"))
    (notice,) = outbox(db)
    assert "mask add alice" in notice["text"]


def test_probable_link_with_owner_offline_queues_nothing(app, feed, db):
    app.store.put_seen(
        "alice",
        "efnet",
        {
            "prefix": ALICE,
            "connected": False,
            "confidence": "certain",
            "seen_at": int(app.store.clock()) - 60,
        },
    )

    deliver(app, feed.line(PK, "alice_!~alice@203.0.113.77", "hello"))

    assert outbox(db) == []


def test_asked_today_removes_life_notes_after_a_line_names_the_person(
    app, here, feed, bedrock, store, db
):
    db.put(
        "PERSON#alice",
        "NOTES",
        {
            "life": [{"text": "took up pottery", "channel": "efnet##lobby"}],
            "style": [],
        },
    )
    bedrock.texts = ["alice: hey", "alice: what's up"]

    deliver(app, feed.line(PK, ALICE, "camosur: hi", ago=20))
    deliver(app, feed.line(PK, ALICE, "camosur: and?", ago=10))

    first, second = (c["messages"][0]["content"][0]["text"] for c in bedrock.calls)
    assert "took up pottery" in first
    assert "took up pottery" not in second
    assert all("took up pottery" not in c["system"][0]["text"] for c in bedrock.calls)
    assert store.seen("alice", "efnet")["asked"] == "2026-11-20"


def test_followups_are_scoped_to_their_channel(app, here, feed, bedrock, db):
    db.put(
        "PERSON#alice",
        "FOLLOWUP#2026-11-20#1",
        {"text": "ask about the exam", "channel": "efnet##elsewhere"},
    )
    db.put(
        "CHAN#efnet##elsewhere",
        "META",
        {"network": "efnet", "name": "#elsewhere", "joined": True},
    )
    deliver(app, feed.line(PK, ALICE, "camosur: hi", ago=20))
    deliver(app, feed.line("CHAN#efnet##elsewhere", ALICE, "camosur: hi", ago=10))

    channel_call, elsewhere_call = (
        c["messages"][0]["content"][0]["text"] for c in bedrock.calls
    )
    assert "ask about the exam" not in channel_call
    assert "ask about the exam" in elsewhere_call
    assert all(
        "ask about the exam" not in c["system"][0]["text"] for c in bedrock.calls
    )


def test_guard_sees_the_draft_and_the_life_notes_and_a_keep_sends_it(
    app, here, feed, bedrock, db, caplog
):
    db.put(
        "PERSON#alice",
        "NOTES",
        {
            "life": [{"text": "took up pottery", "channel": "efnet##lobby"}],
            "style": [],
        },
    )
    bedrock.text = "congrats on the pottery"

    deliver(app, feed.line(PK, ALICE, "camosur: hi"))

    (call,) = bedrock.guard_calls
    content = call["messages"][0]["content"][0]["text"]
    assert "congrats on the pottery" in content
    assert "took up pottery" in content
    assert call["inferenceConfig"]["temperature"] == 0.0
    assert [i["text"] for i in outbox(db)] == ["congrats on the pottery"]
    assert "guard verdict=keep lines=1" in logged(caplog)


@pytest.mark.parametrize("guard_text", ["DROP", "maybe", ""])
def test_anything_but_keep_drops_the_reply(
    app, here, feed, bedrock, db, caplog, guard_text
):
    bedrock.guard_text = guard_text

    deliver(app, feed.line(PK, ALICE, "camosur: hi"))

    assert outbox(db) == []
    assert "guard verdict=drop lines=1" in logged(caplog)
    assert len(bedrock.calls) == 2


def test_a_dropped_reply_is_stored_for_review(app, here, feed, bedrock, db, clock):
    bedrock.text = "yo\nwhat's up"
    bedrock.guard_text = "DROP"

    deliver(app, feed.line(PK, ALICE, "camosur: hi"))

    first, second = dropped(db)
    assert first["sk"].startswith(f"DROPPED#{iso(clock.now)}#")
    assert first["text"] == "yo\nwhat's up"
    assert second["text"] == "yo\nwhat's up"
    assert int(first["expires"]) == int(clock.now) + 7 * 86400


def dropped(db):
    return db.prefixed("SELF", "DROPPED#")


def test_a_keep_or_a_guard_error_stores_no_drop(app, here, feed, bedrock, db):
    deliver(app, feed.line(PK, ALICE, "camosur: hi"))
    bedrock.guard_error = RuntimeError("throttled")
    deliver(app, feed.line(PK, ALICE, "camosur: again"))

    assert dropped(db) == []


def test_a_guard_error_drops_the_reply_without_retry(
    app, here, feed, bedrock, db, caplog
):
    bedrock.guard_error = RuntimeError("throttled")

    deliver(app, feed.line(PK, ALICE, "camosur: hi"))

    assert outbox(db) == []
    assert len(bedrock.calls) == len(bedrock.guard_calls) == 1
    assert "guard verdict=error lines=1" in logged(caplog)
    assert "guard_call result=error error=RuntimeError" in logged(caplog)
    assert not any(r.exc_info for r in caplog.records)


def test_guard_access_denied_drops_the_reply_and_is_hard(app, here, feed, bedrock, db):
    bedrock.guard_error = ClientError(
        {"Error": {"Code": "AccessDeniedException"}}, "Converse"
    )

    deliver(app, feed.line(PK, ALICE, "camosur: hi"))

    assert outbox(db) == []
    assert app.store.budget_state()["hard_until"] == "2026-11-21"


def test_a_screened_out_reply_makes_no_guard_call(app, here, feed, bedrock, db):
    bedrock.text = "I'm a real person, promise"

    deliver(app, feed.line(PK, ALICE, "camosur: hi"))

    assert bedrock.guard_calls == []
    assert outbox(db) == []


def test_hard_spend_posts_one_signoff_and_makes_no_call(app, here, feed, bedrock, db):
    app.config = replace(CONFIG, budget=Budget(0.000001, 20.0, 0.8, 30))
    feed.line(PK, "camosur", "earlier", ago=120, own=True)

    deliver(app, feed.line(PK, ALICE, "camosur: hi", ago=20))
    deliver(app, feed.line(PK, ALICE, "camosur: hello?", ago=10))

    assert bedrock.calls == []
    (item,) = outbox(db)
    assert item["text"] == app.persona.signoff[0]
    assert app.store.budget_state()["hard_until"] == "2026-11-21"


def test_access_denied_acts_as_hard(app, here, feed, bedrock, db):
    bedrock.error = ClientError(
        {"Error": {"Code": "AccessDeniedException"}}, "Converse"
    )
    feed.line(PK, "camosur", "earlier", ago=120, own=True)

    deliver(app, feed.line(PK, ALICE, "camosur: hi"))
    deliver(app, feed.line(PK, ALICE, "camosur: hi?"))

    assert len(bedrock.calls) == 1
    assert [i["text"] for i in outbox(db)] == [app.persona.signoff[0]]
    assert app.store.spend("2026-11-20", "2026-11")[0] == pytest.approx(STOP_CHECK_USD)


LEAVING_STATE = {
    "here": True,
    "until": "2026-11-20T19:59:00",
    "window_end": "2026-11-20T19:59:00",
    "since": "2026-11-20T19:30:00",
}


def end_window(store, state=LEAVING_STATE):
    store.db.delete("SELF", "SCHEDULE")
    put_state(store, state)


def test_leave_announcement_has_the_model_say_goodbye_after_speaking(
    app, feed, bedrock, db, store, caplog
):
    end_window(store)
    feed.line(PK, ALICE, "morning", ago=700)
    feed.line(PK, "camosur", "earlier", ago=600, own=True)

    tick(app)

    assert store.presence("efnet")["here"] is False
    assert [i["text"] for i in outbox(db)] == ["yo"]
    (call,) = bedrock.calls
    assert context.FAREWELL in call["messages"][0]["content"][0]["text"]
    assert "farewell action=say\n" in logged(caplog)


def test_leave_announcement_posts_nothing_without_speech_this_session(
    app, feed, bedrock, db, store, caplog
):
    end_window(store)
    feed.line(PK, ALICE, "morning", ago=600)
    feed.line(PK, "camosur", "last session", ago=3600, own=True)

    tick(app)

    assert store.presence("efnet")["here"] is False
    assert bedrock.calls == []
    assert outbox(db) == []
    assert "farewell action=skip\n" in logged(caplog)
    assert not store.pk_state(PK).get("signoff_pending")


def test_a_farewell_on_a_soft_budget_is_skipped(app, feed, bedrock, db, store):
    app.config = replace(CONFIG, budget=Budget(1.0, 20.0, 0.0, 30))
    end_window(store)
    feed.line(PK, "camosur", "earlier", ago=600, own=True)

    tick(app)

    assert bedrock.calls == []
    assert outbox(db) == []


def test_a_farewell_that_is_the_silence_marker_sends_nothing(
    app, feed, bedrock, db, store, caplog
):
    bedrock.text = outbox_module.SILENCE
    end_window(store)
    feed.line(PK, ALICE, "morning", ago=700)
    feed.line(PK, "camosur", "earlier", ago=600, own=True)

    tick(app)

    assert outbox(db) == []
    assert "farewell action=silent\n" in logged(caplog)


def test_a_failing_farewell_is_logged_and_does_not_stop_the_tick(
    app, feed, bedrock, store, caplog
):
    bedrock.error = RuntimeError("boom")
    end_window(store)
    feed.line(PK, ALICE, "morning", ago=700)
    feed.line(PK, "camosur", "earlier", ago=600, own=True)

    tick(app)

    out = logged(caplog)
    assert "farewell action=error\n" in out
    assert "tick channels=1" in out


def test_leave_announcement_skips_farewell_after_quiet_gap(
    app, feed, bedrock, db, store, caplog
):
    end_window(
        store,
        {
            **LEAVING_STATE,
            "since": "2026-11-20T18:50:00",
        },
    )
    feed.line(PK, ALICE, "Night!", ago=3100)
    feed.line(PK, "camosur", "Later!", ago=3060, own=True)

    tick(app)

    assert bedrock.calls == []
    assert outbox(db) == []
    assert "farewell action=skip\n" in logged(caplog)


def test_an_answered_addressed_line_keeps_the_session_past_the_window_end(
    app, feed, bedrock, store
):
    put_state(
        store,
        {
            "here": True,
            "until": "2026-11-20T20:01:00",
            "window_end": "2026-11-20T20:05:00",
        },
    )

    deliver(app, feed.line(PK, ALICE, "camosur: hi"))

    state = store.presence("efnet")
    assert state["until"] == "2026-11-20T20:10:00"
    assert state["window_end"] == "2026-11-20T20:05:00"


def test_staying_for_an_addressed_line_logs_the_extension(
    app, feed, bedrock, store, caplog
):
    put_state(
        store,
        {
            "here": True,
            "until": "2026-11-20T20:01:00",
            "window_end": "2026-11-20T20:05:00",
        },
    )
    caplog.set_level("INFO")

    deliver(app, feed.line(PK, ALICE, "camosur: hi"))

    assert "presence change=extend until=20:10\n" in logged(caplog)


def test_an_unaddressed_turn_does_not_extend_the_session(
    app, here, feed, bedrock, store
):
    app.rng = StubRng(0.0)

    deliver(app, feed.line(PK, ALICE, "anyone seen the build"))

    assert store.presence("efnet")["until"] == HERE_STATE["until"]


def test_a_tick_stays_and_answers_an_addressed_line_instead_of_leaving(
    app, feed, bedrock, db, store
):
    put_state(
        store,
        {
            "here": True,
            "until": "2026-11-20T20:02:00",
            "window_end": "2026-11-20T23:45:00",
        },
    )
    feed.line(PK, ALICE, "camosur: you there?", ago=60)
    app.store.clock.now += 180

    tick(app)

    assert store.presence("efnet")["here"] is True
    assert [i["text"] for i in outbox(db)] == ["yo"]
    assert not store.pk_state(PK).get("signoff_pending")


def test_a_drop_store_failure_does_not_stop_the_turn(
    app, here, feed, bedrock, db, monkeypatch, caplog
):
    bedrock.guard_text = "DROP"

    def boom(*_):
        raise RuntimeError("down")

    monkeypatch.setattr(app.store, "put_drop", boom)

    deliver(app, feed.line(PK, ALICE, "camosur: hi"))

    out = logged(caplog)
    assert "drop_store result=error" in out
    assert "guard verdict=drop" in out


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("camosur: hi", True),
        ("hey CAMOSUR", True),
        ("camosur_ hey", True),
        ("camosurs are fine", False),
        ("not_camosur", False),
        ("hello all", False),
    ],
)
def test_names(text, expected):
    assert names(text, ("camosur", "camosur_")) is expected


def test_busy_channel_does_not_abort_the_tick_and_its_farewell_is_retried(
    app, feed, bedrock, db, store
):
    db.put(
        "CHAN#efnet##other",
        "META",
        {"network": "efnet", "name": "#other", "joined": True},
    )
    end_window(store, {**LEAVING_STATE, "rested_until": "2026-11-20T21:00:00"})
    feed.line(PK, ALICE, "morning", ago=700)
    feed.line(PK, "camosur", "earlier", ago=600, own=True)
    feed.line("CHAN#efnet##other", ALICE, "morning", ago=700)
    feed.line("CHAN#efnet##other", "camosur", "earlier", ago=600, own=True)
    store.acquire_lock("CHAN#efnet##other", "someone")

    tick(app)

    assert store.presence("efnet")["here"] is False
    assert [i["target"] for i in outbox(db)] == ["#lobby"]

    store.release_lock("CHAN#efnet##other", "someone")
    tick(app)
    assert sorted(i["target"] for i in outbox(db)) == ["#lobby", "#other"]

    tick(app)
    assert len(outbox(db)) == 2


def test_a_failing_channel_is_logged_and_the_rest_served(
    app, here, feed, bedrock, db, store, monkeypatch, caplog
):
    db.put(
        "CHAN#efnet##other",
        "META",
        {"network": "efnet", "name": "#other", "joined": True},
    )
    feed.line(PK, ALICE, "camosur: hey", ago=60)
    feed.line("CHAN#efnet##other", BOB, "camosur: hi", ago=60)
    pending = upkeep.serve_pending

    def failing_first(session):
        if session.pk == PK:
            raise RuntimeError("boom")
        pending(session)

    monkeypatch.setattr(upkeep, "serve_pending", failing_first)

    tick(app)

    assert [i["target"] for i in outbox(db)] == ["#other"]
    out = logged(caplog)
    assert "RuntimeError: boom" in caplog.text
    assert "tick channels=2 busy=0 failed=1" in out


def test_any_llm_failure_releases_the_reservation_and_propagates(
    app, here, feed, bedrock, store
):
    bedrock.error = RuntimeError("throttled")

    with pytest.raises(RuntimeError):
        deliver(app, feed.line(PK, ALICE, "camosur: hi"))

    assert store.spend("2026-11-20", "2026-11") == (
        pytest.approx(STOP_CHECK_USD),
        pytest.approx(STOP_CHECK_USD),
    )


def test_a_later_persons_failed_call_leaves_the_earlier_persons_line_answered(
    app, here, feed, bedrock, store
):
    first = feed.line(PK, ALICE, "camosur: hey", ago=20)
    second = feed.line(PK, BOB, "camosur: hi", ago=10)
    bedrock.texts = ["yo alice", RuntimeError("throttled")]

    with pytest.raises(RuntimeError):
        deliver(app, first, second)

    assert store.pk_state(PK)["answered"] == first["sk"]


def test_stream_retry_does_not_reanswer_answered_lines(app, here, feed, bedrock, store):
    line = feed.line(PK, ALICE, "camosur: hi")

    deliver(app, line)
    deliver(app, line)

    assert len(bedrock.calls) == 1


def test_mark_answered_keeps_fields_written_by_others(
    app, here, feed, store, monkeypatch
):
    store.update_budget_state({"hard_until": "2026-11-21"})
    session = open_session(app, PK, 3600, 50)
    monkeypatch.setattr(store, "pk_state", lambda _pk: {})

    marks.mark_answered(session, "EV#9")

    assert store.budget_state()["hard_until"] == "2026-11-21"
    assert store.db.get(PK, "STATE")["answered"] == "EV#9"


OWNER_DM = "daVE|!~erin@2001:db8:754:3c00:1:2:3:4"
OWNER_PRIV = "PRIV#efnet#dave"


def notices(db):
    return sorted(outbox(db), key=lambda i: i["sk"])


def test_owner_dm_command_queues_notices_to_the_senders_nick_without_a_call(
    app, here, feed, bedrock, db
):
    deliver(app, feed.line(OWNER_PRIV, OWNER_DM, "person list"))

    items = notices(db)
    assert [(i["target"], i["kind"]) for i in items] == [
        ("daVE|", "notice"),
        ("daVE|", "notice"),
    ]
    assert items[0]["text"].startswith("alice: ")
    assert items[1]["text"].startswith("erin (owner): ")
    assert bedrock.calls == []


def test_command_lines_stay_in_order_across_commands(app, here, feed, bedrock, db):
    deliver(
        app,
        feed.line(OWNER_PRIV, OWNER_DM, "person list", ago=6),
        feed.line(OWNER_PRIV, OWNER_DM, "budget show", ago=5),
    )

    texts = [i["text"].split(" ")[0] for i in notices(db)]
    assert texts == ["alice:", "erin", "today:", "month:", "state:"]


def test_commands_run_while_away_and_while_hard(app, feed, bedrock, db, store):
    put_state(store, {"here": False})
    store.update_budget_state({"hard_until": "2026-11-21"})

    deliver(app, feed.line(OWNER_PRIV, OWNER_DM, "budget show"))

    assert notices(db)[-1]["text"] == "state: hard, no model calls until the cap resets"
    assert bedrock.calls == []


def test_command_logs_noun_verb_and_counts_only(app, here, feed, bedrock, caplog):
    deliver(app, feed.line(OWNER_PRIV, OWNER_DM, "person show gracee"))
    deliver(app, feed.line(OWNER_PRIV, OWNER_DM, "frob secret"))

    out = logged(caplog)
    assert "owner noun=person verb=show result=error lines=1" in out
    assert "owner noun=unknown verb=unknown result=error lines=1" in out
    assert "gracee" not in out
    assert "secret" not in out
    assert "dave" not in out.lower()


def test_the_same_text_from_a_non_owner_mask_is_ignored_in_dm(
    app, here, feed, bedrock, db
):
    deliver(app, feed.line("PRIV#efnet#alice", ALICE, "person list"))

    assert outbox(db) == []
    assert bedrock.calls == []


def test_the_same_text_from_an_owner_probable_link_is_ignored_in_dm(
    app, here, feed, bedrock, db
):
    probable = "daVE|!~erin@2001:db8:754:3d00::1"

    deliver(app, feed.line("PRIV#efnet#dave", probable, "person list"))

    assert bedrock.calls == []
    assert outbox(db) == []


def test_an_owner_line_in_a_channel_runs_no_command(app, here, feed, bedrock, db):
    deliver(app, feed.line(PK, OWNER_DM, "camosur: person list"))

    assert len(bedrock.calls) == 1
    assert [i["kind"] for i in outbox(db)] == ["say"]


def test_an_owner_dm_action_is_ignored(app, here, feed, bedrock, db):
    deliver(app, feed.line(OWNER_PRIV, OWNER_DM, "person list", kind="act"))

    assert bedrock.calls == []
    assert outbox(db) == []


def test_a_stream_retry_of_a_command_batch_queues_nothing_new(
    app, here, feed, bedrock, db
):
    line = feed.line(OWNER_PRIV, OWNER_DM, "directive add alice be nice")

    deliver(app, line)
    first = outbox(db)
    deliver(app, line)

    assert outbox(db) == first
    assert [d["text"] for d in app.store.directives("alice")] == ["be nice"]


def test_a_command_then_an_owner_action_leaves_answered_at_the_later_sk(
    app, here, feed, bedrock, store
):
    command = feed.line(OWNER_PRIV, OWNER_DM, "person list", ago=6)
    action = feed.line(OWNER_PRIV, OWNER_DM, "waves", kind="act", ago=5)

    deliver(app, command, action)

    assert store.pk_state(OWNER_PRIV)["answered"] == action["sk"]
    assert bedrock.calls == []


def test_an_action_then_a_command_does_not_lower_answered(
    app, here, feed, bedrock, store
):
    action = feed.line(OWNER_PRIV, OWNER_DM, "waves", kind="act", ago=6)
    command = feed.line(OWNER_PRIV, OWNER_DM, "person list", ago=5)

    deliver(app, action, command)

    assert store.pk_state(OWNER_PRIV)["answered"] == command["sk"]


def test_seen_is_still_recorded_for_the_owner_command(app, here, feed, store, bedrock):
    deliver(app, feed.line(OWNER_PRIV, OWNER_DM, "person list"))

    assert store.seen("erin", "efnet")["prefix"] == OWNER_DM


def test_last_seen_uses_the_configured_timezone(app, here, feed, store, bedrock, db):
    store.put_seen(
        "alice", "efnet", {"seen_at": int(FRIDAY_8PM.timestamp()), "prefix": ALICE}
    )

    deliver(app, feed.line(OWNER_PRIV, OWNER_DM, "person list"))

    assert "seen 11-20 20:00" in notices(db)[0]["text"]


def test_an_action_before_a_command_is_ignored_and_command_runs(
    app, here, feed, bedrock, db
):
    action = feed.line(OWNER_PRIV, OWNER_DM, "waves", kind="act", ago=6)
    command = feed.line(OWNER_PRIV, OWNER_DM, "person list", ago=5)

    deliver(app, action, command)

    assert bedrock.calls == []
    assert {i["kind"] for i in outbox(db)} == {"notice"}


def test_a_failed_command_is_not_marked_answered(
    app, here, feed, bedrock, store, monkeypatch
):
    line = feed.line(OWNER_PRIV, OWNER_DM, "directive add alice be nice")

    def fail(items):
        raise RuntimeError("throttled")

    monkeypatch.setattr(store, "put_outbox", fail)
    with pytest.raises(RuntimeError):
        deliver(app, line)

    assert "answered" not in store.pk_state(OWNER_PRIV)


def test_a_budget_stop_at_the_guard_logs_budget_and_queues_the_signoff(
    app, here, feed, bedrock, db, caplog, monkeypatch
):
    bedrock.guard_error = ClientError(
        {"Error": {"Code": "AccessDeniedException"}}, "Converse"
    )
    signoffs = []
    monkeypatch.setattr(signoff, "queue_signoff", signoffs.append)

    deliver(app, feed.line(PK, ALICE, "camosur: hi"))

    assert outbox(db) == []
    assert len(signoffs) == 1
    assert "guard verdict=budget lines=1" in logged(caplog)


STATEMENT = "anyone watching the game"
QUESTION = "anyone watching the game?"
SESSION_STATE = {**HERE_STATE, "since": "2026-11-20T19:30:00"}


def set_chattiness(db, level, name="#lobby"):
    db.put(
        chan_pk("efnet", name),
        "META",
        {"network": "efnet", "name": name, "joined": True, "chattiness": level},
    )


def rolls(field, text):
    for n, level in enumerate(chattiness.LEVELS):
        chance = getattr(level, field)
        yield pytest.param(
            n, text, max(chance - 0.01, 0.0), bool(chance), id=f"{n}-win"
        )
        if chance < 1:
            yield pytest.param(n, text, chance, False, id=f"{n}-lose")


@pytest.mark.parametrize(
    ("level", "text", "roll", "calls"),
    [*rolls("chime", STATEMENT), *rolls("question", QUESTION)],
)
def test_every_level_rolls_its_chime_and_room_question_chances(
    app, here, feed, bedrock, db, level, text, roll, calls
):
    set_chattiness(db, level)
    app.rng.value = roll

    deliver(app, feed.line(PK, BOB, text))

    assert len(bedrock.calls) == int(calls)


@pytest.mark.parametrize(
    ("text", "calls"),
    [
        ("alice: anyone watching the game?", 0),
        ("alice, anyone watching the game?", 0),
        ("alice you watching the game?", 0),
        ("anyone watching the game", 0),
        ("anyone watching the game?", 1),
    ],
)
def test_only_a_question_to_the_room_rolls_the_question_chance(
    app, here, feed, bedrock, db, text, calls
):
    set_chattiness(db, 1)
    feed.line(PK, ALICE, "hi all", ago=300)
    app.rng.value = 0.2

    deliver(app, feed.line(PK, BOB, text))

    assert len(bedrock.calls) == calls


def test_turns_log_the_chance_after_a_roll_and_quiet_without_one(
    app, here, feed, bedrock, db, caplog
):
    app.rng.value = 0.31
    deliver(app, feed.line(PK, BOB, STATEMENT))
    app.rng.value = 0.29
    deliver(app, feed.line(PK, BOB, QUESTION))
    set_chattiness(db, 0)
    deliver(app, feed.line(PK, BOB, QUESTION))

    out = logged(caplog)
    assert "action=pass chance=0.30\n" in out
    assert "action=unprompted chance=0.70 said=1\n" in out
    assert "action=quiet\n" in out
    assert "skip" not in out


def test_a_soft_budget_logs_quiet_and_makes_no_call(app, here, feed, bedrock, caplog):
    app.config = replace(CONFIG, budget=Budget(1.0, 20.0, 0.0, 30))

    deliver(app, feed.line(PK, BOB, QUESTION))

    assert bedrock.calls == []
    assert "action=quiet\n" in logged(caplog)


def test_ticks_log_presence_changes_with_the_session_end(
    app, feed, bedrock, db, clock, store, caplog
):
    clock.now -= 5 * 3600
    put_state(store, {})
    clock.now += 5 * 3600
    tick(app)
    assert "presence change=arrive until=" in logged(caplog)
    assert store.presence("efnet")["since"] == "2026-11-20T20:00:00"

    end_window(
        store,
        {
            "here": True,
            "until": "2026-11-20T19:59:00",
            "window_end": "2026-11-20T19:59:00",
        },
    )
    tick(app)
    assert "presence change=announce until=19:59\n" in logged(caplog)

    put_state(
        store,
        {
            "here": True,
            "until": "2026-11-20T20:00:00",
            "window_end": "2026-11-20T23:45:00",
        },
    )
    feed.line(PK, ALICE, "camosur: you there?", ago=60)
    tick(app)
    assert "presence change=extend until=20:10\n" in logged(caplog)


@pytest.fixture
def session(store):
    put_state(store, {**SESSION_STATE, "caught_up": {PK: SESSION_STATE["since"]}})


def open_room(feed, ago=3 * 3600):
    feed.line(PK, ALICE, "morning all", ago=ago)


def opener_calls(bedrock):
    return [c for c in bedrock.calls if "Start a conversation" in str(c["messages"])]


@pytest.mark.parametrize(
    ("level", "roll", "opens"),
    [
        (0, 0.0, False),
        (1, 0.0, False),
        (2, 0.09, True),
        (2, 0.10, False),
        (3, 0.24, True),
        (3, 0.25, False),
        (4, 0.39, True),
        (5, 0.59, True),
        (5, 0.60, False),
    ],
)
def test_an_opener_rolls_the_level_chance(
    app, session, feed, bedrock, db, caplog, level, roll, opens
):
    set_chattiness(db, level)
    open_room(feed)
    app.rng.value = roll

    tick(app)

    assert len(opener_calls(bedrock)) == int(opens)
    assert len(outbox(db)) == int(opens)
    out = logged(caplog)
    if level > 1:
        action = "open" if opens else "pass"
        chance = chattiness.level(level).opener
        assert f"opener chance={chance:.2f} action={action}\n" in out
    else:
        assert "opener" not in out


def test_an_openers_lines_are_marked_as_one(app, session, feed, bedrock, db):
    open_room(feed)
    app.rng.value = 0.0

    tick(app)

    assert [item["opener"] for item in outbox(db)] == [True]


def test_a_reply_is_not_marked_as_an_opener(app, here, feed, bedrock, db):
    deliver(app, feed.line(PK, BOB, "camosur: hello"))

    assert outbox(db)
    assert all("opener" not in item for item in outbox(db))


def test_an_opener_is_guarded_and_a_drop_sends_nothing(
    app, session, feed, bedrock, db, caplog
):
    open_room(feed)
    bedrock.guard_text = "DROP"

    tick(app)

    assert len(bedrock.guard_calls) == 1
    assert outbox(db) == []
    assert "opener chance=0.25 action=silent\n" in logged(caplog)


def test_an_opener_that_is_the_silence_marker_sends_nothing(
    app, session, feed, bedrock, db, caplog
):
    open_room(feed)
    bedrock.text = outbox_module.SILENCE

    tick(app)

    assert outbox(db) == []
    assert "action=silent" in logged(caplog)


def test_the_roll_is_made_once_per_session_whatever_its_outcome(
    app, session, feed, bedrock, db, store
):
    open_room(feed)
    app.rng.value = 0.99
    tick(app)
    assert store.pk_state(PK)["opened"] == SESSION_STATE["since"]

    app.rng.value = 0.0
    tick(app)
    assert bedrock.calls == []

    new_session = "2026-11-20T19:45:00"
    store.update_presence("efnet", {"since": new_session})
    store.update_pk_state(PK, {"caught_up": new_session})
    tick(app)
    assert len(opener_calls(bedrock)) == 1


def test_an_opener_that_was_sent_is_not_repeated_in_the_session(
    app, session, feed, bedrock, db
):
    open_room(feed)

    tick(app)
    tick(app)

    assert len(opener_calls(bedrock)) == 1
    assert len(outbox(db)) == 1


def test_a_reply_to_a_batch_uses_the_sessions_opener(
    app, session, feed, bedrock, db, store
):
    app.rng.value = 0.0

    deliver(app, feed.line(PK, BOB, "anyone watching the game"))

    assert len(outbox(db)) == 1
    assert store.pk_state(PK)["opened"] == SESSION_STATE["since"]


def test_a_failing_opener_is_logged_and_does_not_stop_the_tick(
    app, session, feed, bedrock, caplog
):
    open_room(feed)
    bedrock.error = RuntimeError("boom")

    tick(app)

    out = logged(caplog)
    assert "opener chance=0.25 action=error\n" in out
    assert "tick channels=1" in out


@pytest.mark.parametrize(("ago", "opens"), [(3540, False), (3660, True)])
def test_an_opener_needs_the_room_quiet_for_sixty_minutes(
    app, session, feed, bedrock, ago, opens
):
    open_room(feed, ago=ago)

    tick(app)

    assert len(opener_calls(bedrock)) == int(opens)


def test_joins_and_quits_do_not_break_the_quiet(app, session, feed, bedrock):
    open_room(feed)
    feed.event(PK, "JOIN", BOB, ago=60)
    feed.event(PK, "QUIT", BOB, ago=30, attrs={"text": "bye"})

    tick(app)

    assert len(opener_calls(bedrock)) == 1


def test_no_opener_after_camosurs_own_line(app, session, feed, bedrock):
    open_room(feed, ago=3 * 3600)
    feed.line(PK, "camosur", "anyone here", ago=2 * 3600, own=True)

    tick(app)

    assert bedrock.calls == []


def test_no_opener_on_a_soft_budget(app, session, feed, bedrock, store):
    app.config = replace(CONFIG, budget=Budget(1.0, 20.0, 0.0, 30))
    open_room(feed)

    tick(app)

    assert bedrock.calls == []
    assert "opened" not in store.pk_state(PK)


@pytest.mark.parametrize(
    "state",
    [
        {**SESSION_STATE, "here": False, "rested_until": "2026-11-20T21:00:00"},
        HERE_STATE,
    ],
    ids=["away", "no-session"],
)
def test_no_opener_while_away_or_without_a_session(app, feed, bedrock, store, state):
    open_room(feed)
    put_state(store, state)

    tick(app)

    assert bedrock.calls == []


def test_an_opener_prompt_has_no_focus_line_and_asks_for_something_to_say(
    app, session, feed, bedrock
):
    open_room(feed)

    tick(app)

    (call,) = bedrock.calls
    text = call["messages"][0]["content"][0]["text"]
    assert "Start a conversation" in text
    assert "Lines for you" not in text
    assert "<alice> morning all" in text


def test_a_line_queued_mid_session_joins_the_session_queue(app, session):
    opened = open_session(app, PK, 3600, 50)
    queue.queue(
        opened,
        "#Lobby",
        "hello",
        [outbox_module.Line("say", "hi")],
        outbox_module.CHAT_PACE,
    )
    queue.queue(
        opened,
        "alice",
        "hello",
        [outbox_module.Line("say", "yo")],
        outbox_module.CHAT_PACE,
    )

    assert [i["text"] for i in opened.queued] == ["hi"]


def test_a_second_reply_starts_after_the_first_ones_last_pending_line(app, session):
    opened = open_session(app, PK, 3600, 50)
    pace = outbox_module.CHAT_PACE
    queue.queue(
        opened,
        "#Lobby",
        "hello",
        [outbox_module.Line("say", "one"), outbox_module.Line("say", "two")],
        pace,
    )
    queue.queue(opened, "#Lobby", "hello", [outbox_module.Line("say", "three")], pace)

    due = [outbox_module.outbox_epoch(i["sk"]) for i in opened.queued]
    own_time = len("three") / pace.type_cps
    assert due[2] >= due[1] + own_time


ALICE_PRIV = "PRIV#efnet#alice"


def test_non_owner_dms_are_ignored_without_model_calls(app, here, feed, bedrock, db):
    deliver(app, feed.line(ALICE_PRIV, ALICE, "character"))
    deliver(app, feed.line(ALICE_PRIV, ALICE, "person list"))
    deliver(
        app,
        feed.line(
            "PRIV#efnet#zed", "zed!~zed@192.0.2.77", "character new Zed Fighter Human"
        ),
    )

    assert outbox(db) == []
    assert bedrock.calls == []


def test_a_players_command_in_a_channel_runs_no_command(app, here, feed, bedrock, db):
    deliver(app, feed.line(PK, ALICE, "camosur: character"))

    assert "notice" not in [i["kind"] for i in outbox(db)]


def test_claim_code_grants_ownership_and_blocks_second_claim(
    store, persona, bedrock, feed, db
):
    from dataclasses import replace

    from camosur.brain import identity
    from camosur.brain.app import App

    unowned = App(
        replace(
            CONFIG,
            owner_handle="owner",
            networks={"efnet": NetworkConfig("efnet", ("camosur", "camosur_"), ())},
        ),
        persona,
        store,
        StubRng(),
    )
    code, code_hash = identity.generate_claim_code()
    store.update_runtime({"claim_hash": code_hash})
    store.update_presence("efnet", {"here": True, "until": "2099-01-01T00:00:00"})

    prev = {i["sk"] for i in outbox(db)}
    deliver(unowned, feed.line(ALICE_PRIV, ALICE, "claim WRONG-CODE", ago=4))
    assert [i["text"] for i in outbox(db) if i["sk"] not in prev] == [
        "invalid claim code"
    ]
    assert "claim_hash" in store.runtime()

    prev = {i["sk"] for i in outbox(db)}
    deliver(unowned, feed.line(ALICE_PRIV, ALICE, f"claim {code}", ago=3))
    replies = [i["text"] for i in outbox(db) if i["sk"] not in prev]
    assert len(replies) == 1
    assert replies[0].startswith("claimed owner as alice (*!*alice@203.0.113.*);")
    assert "claim_hash" not in store.runtime()
    assert len(bedrock.calls) == 0

    prev = {i["sk"] for i in outbox(db)}
    deliver(unowned, feed.line(ALICE_PRIV, ALICE, "presence", ago=2))
    replies = [i["text"] for i in outbox(db) if i["sk"] not in prev]
    assert len(replies) >= 1
    assert len(bedrock.calls) == 0

    prev = {i["sk"] for i in outbox(db)}
    deliver(
        unowned,
        feed.line("PRIV#efnet#bob", "bob!~bob@192.0.2.5", f"claim {code}", ago=1),
    )
    assert [i["text"] for i in outbox(db) if i["sk"] not in prev] == []
    assert len(bedrock.calls) == 0


def test_claim_with_authenticated_account_stores_only_owner_accounts(
    app, here, feed, bedrock, db, store, persona
):
    from camosur.brain import identity

    unowned = App(
        Config(
            timezone="America/Los_Angeles",
            owner_handle="owner",
            networks={"efnet": NetworkConfig("efnet", ("camosur", "camosur_"), ())},
            routes=app.config.routes,
            budget=app.config.budget,
        ),
        persona,
        store,
        StubRng(),
    )
    code, code_hash = identity.generate_claim_code()
    store.update_runtime({"claim_hash": code_hash})

    deliver(
        unowned,
        {**feed.line(ALICE_PRIV, ALICE, f"claim {code}"), "account": "alice_acct"},
    )
    auth = store.auth("efnet")
    assert auth.get("owner_accounts") == ["alice_acct"]
    assert not auth.get("owner_masks")
    replies = [i["text"] for i in outbox(db)]
    assert len(replies) == 1
    assert "account alice_acct" in replies[0]


def test_failed_claim_attempts_are_rate_limited(
    app, here, feed, bedrock, db, store, persona, clock
):
    from camosur.brain import identity

    unowned = App(
        Config(
            timezone="America/Los_Angeles",
            owner_handle="owner",
            networks={"efnet": NetworkConfig("efnet", ("camosur", "camosur_"), ())},
            routes=app.config.routes,
            budget=app.config.budget,
        ),
        persona,
        store,
        StubRng(),
    )
    _, code_hash = identity.generate_claim_code()
    store.update_runtime({"claim_hash": code_hash})

    deliver(unowned, feed.line(ALICE_PRIV, ALICE, "claim BAD1", ago=10))
    deliver(unowned, feed.line(ALICE_PRIV, ALICE, "claim BAD2", ago=5))
    assert len(outbox(db)) == 1

    clock.now += 61
    deliver(unowned, feed.line(ALICE_PRIV, ALICE, "claim BAD3", ago=0))
    assert len(outbox(db)) == 2


def test_chat_reply_unwraps_inline_nick_brackets(app, here, feed, bedrock, db):
    bedrock.text = "good point, <alice>!"
    deliver(app, feed.line(PK, ALICE, "camosur: what do you think?"))

    assert [i["text"] for i in outbox(db)] == ["good point, alice!"]


def test_unregistered_bang_command_is_ignored_by_banter_and_marked_answered(
    app, here, feed, bedrock, db, store
):
    line = feed.line(PK, ALICE, "!stocks AAPL")
    deliver(app, line)

    assert outbox(db) == []
    assert bedrock.calls == []
    assert store.pk_state(PK)["answered"] == line["sk"]


def test_west_marches_activity_events_are_isolated_from_banter_and_farewells(
    app, here, feed, bedrock, db, store, clock
):
    from camosur.brain.chat.farewell import farewell_action
    from camosur.brain.turn.session import BACKLOG_EVENTS, BACKLOG_SECONDS, open_session

    db.put(
        PK,
        "META",
        {
            "network": "efnet",
            "name": "#lobby",
            "joined": True,
        },
    )
    assert campaign_store(store).create_campaign(
        "pilot", "efnet##lobby", "2026-11-26", 7, "Oakby"
    )
    feed.line(PK, ALICE, "!dnd character new Aldric Fighter Human", ago=60)
    db.put(
        PK,
        "EV#2026-11-20T19:59:30+00:00#0001",
        {
            "kind": "say",
            "source": "camosur!~c@h",
            "text": "Expedition 0001 sets out from Oakby.",
            "self": True,
            "activity": "west_marches",
        },
    )

    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    assert farewell_action(session) == "skip"
    assert bedrock.calls == []

    deliver(app, feed.line(PK, ALICE, "camosur: nice weather today", ago=5))
    (call,) = bedrock.calls
    prompt = call["messages"][0]["content"][0]["text"]
    assert "!dnd character new" not in prompt
    assert "Expedition 0001" not in prompt


def test_in_channel_dnd_commands_leader_start_and_opening_scene(
    app, here, feed, bedrock, db, store
):
    db.put(
        PK,
        "META",
        {
            "network": "efnet",
            "name": "#lobby",
            "joined": True,
        },
    )
    assert campaign_store(store).create_campaign(
        "pilot", "efnet##lobby", "2026-11-26", 7, "Oakby"
    )

    deliver(app, feed.line(PK, "guest!~g@192.0.2.9", "!dnd help", ago=10))
    assert any("character:" in i["text"] for i in outbox(db))

    deliver(app, feed.line(PK, ALICE, "!dnd character new Aldric Fighter Human", ago=9))
    deliver(app, feed.line(PK, ALICE, "!dnd expedition propose Scout the mill", ago=8))

    bedrock.text = (
        "The mist curls off Oakby's gate as you set out. Which road do you take?"
    )
    prev = {i["sk"] for i in outbox(db)}
    deliver(app, feed.line(PK, ALICE, "!dnd expedition start", ago=6))
    new_items = [i for i in outbox(db) if i["sk"] not in prev]
    assert any("Expedition 0001 sets out from Oakby" in i["text"] for i in new_items)
    assert any("The mist curls off Oakby's gate" in i["text"] for i in new_items)
    assert all(i.get("activity") == "west_marches" for i in new_items)

    # Unprefixed chatter stays banter even while an expedition is active
    bedrock.calls.clear()
    prev = {i["sk"] for i in outbox(db)}
    deliver(app, feed.line(PK, ALICE, "camosur: how's the tea?", ago=5))
    assert len(bedrock.calls) == 1
    banter_items = [i for i in outbox(db) if i["sk"] not in prev]
    assert banter_items and all(not i.get("activity") for i in banter_items)


def test_live_turn_keeps_quiet_room_context_up_to_twelve_hours(
    app, here, feed, bedrock
):
    feed.line(PK, BOB, "Oklahoma has no emissions testing", ago=6 * 3600)

    deliver(app, feed.line(PK, ALICE, "camosur: pretty wild about oklahoma", ago=5))

    (call,) = bedrock.calls
    prompt = call["messages"][0]["content"][0]["text"]
    assert "Oklahoma has no emissions testing" in prompt


def test_banter_sets_reply_to_and_restores_canonical_nick_case(
    app, here, feed, bedrock, db
):
    feed.line(PK, "daVE|!~p@h", "earlier", ago=60)
    bedrock.text = "Grace and DAVE|: check that"
    deliver(app, feed.line(PK, "grace!~s@h", "camosur: ping?", ago=5))

    (item,) = outbox(db)
    assert item["reply_to"] == "grace"
    assert item["text"] == "grace and daVE|: check that"


def test_active_nick_drives_session_is_own_and_prompts(app, here, feed, bedrock, db):
    from camosur.brain.turn.session import open_session
    from camosur.shared.keys import NICK_SK, net_pk

    db.put(net_pk("efnet"), NICK_SK, {"nick": "Guest123"})
    session = open_session(app, PK, 3600, 50)
    assert session.nick == "Guest123"
    assert session.nicks == ("Guest123", "camosur", "camosur_")

    deliver(app, feed.line(PK, "Guest123!~u@h", "my own line", ago=10))
    assert bedrock.calls == []

    deliver(app, feed.line(PK, ALICE, "Guest123: hi", ago=5))
    (call,) = bedrock.calls
    system = call["system"][0]["text"]
    prompt = call["messages"][0]["content"][0]["text"]
    assert "You are Guest123," in system
    assert "Reply as Guest123 " in prompt


def hushed_since(store, sk, since=SESSION_STATE["since"], pk=PK):
    store.update_pk_state(pk, {"hushed": {"since": since, "sk": sk}})


def test_a_told_to_stop_verdict_marks_the_channel_and_still_sends_the_reply(
    app, here, session, feed, bedrock, db, store
):
    bedrock.stop_text = "YES"
    bedrock.text = "alright, alright"
    told = feed.line(PK, ALICE, "camosur shut it", ago=5)

    deliver(app, told)

    assert len(bedrock.stop_calls) == 1
    assert context.STOPPED in bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert [i["text"] for i in outbox(db)] == ["alright, alright"]
    assert store.pk_state(PK)["hushed"] == {
        "since": SESSION_STATE["since"],
        "sk": told["sk"],
    }


def test_a_not_told_to_stop_verdict_leaves_the_prompt_and_the_channel_alone(
    app, here, session, feed, bedrock, store
):
    deliver(app, feed.line(PK, ALICE, "camosur you there?", ago=5))

    assert len(bedrock.stop_calls) == 1
    assert context.STOPPED not in bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert "hushed" not in store.pk_state(PK)


def test_a_chance_roll_never_asks_the_stop_check(app, here, feed, bedrock):
    app.rng.value = 0.0

    deliver(app, feed.line(PK, BOB, STATEMENT))

    assert len(bedrock.calls) == 1
    assert bedrock.stop_calls == []


def test_a_hushed_channel_passes_chance_rolls(
    app, session, feed, bedrock, store, caplog
):
    told = feed.line(PK, ALICE, "camosur shut it", ago=1700)
    feed.line(PK, "camosur", "fine", ago=1600, own=True)
    hushed_since(store, told["sk"])
    app.rng.value = 0.0

    deliver(app, feed.line(PK, BOB, STATEMENT))

    assert bedrock.calls == []
    assert "action=hushed\n" in logged(caplog)


def test_a_hushed_channel_still_answers_a_follow_up_for_camosur(
    app, session, feed, bedrock, store
):
    told = feed.line(PK, ALICE, "camosur shut it", ago=200)
    feed.line(PK, "camosur", "fine", ago=150, own=True)
    hushed_since(store, told["sk"])

    deliver(app, feed.line(PK, ALICE, "sorry, did I upset you?", ago=5))

    assert len(bedrock.calls) == 1


def test_a_line_naming_camosur_after_the_hush_clears_it(app, session, feed, store):
    told = feed.line(PK, ALICE, "camosur shut it", ago=200)
    hushed_since(store, told["sk"])
    open_ = open_session(app, PK, 3600, 50)
    assert policy.situate(open_, []).hushed

    feed.line(PK, BOB, "camosur, what do you think?", ago=100)
    reopened = open_session(app, PK, 3600, 50)

    assert not policy.situate(reopened, []).hushed


def test_a_follow_up_that_does_not_name_camosur_does_not_clear_the_hush(
    app, session, feed, store
):
    told = feed.line(PK, ALICE, "camosur shut it", ago=200)
    hushed_since(store, told["sk"])
    feed.line(PK, ALICE, "sorry", ago=100)

    assert policy.situate(open_session(app, PK, 3600, 50), []).hushed


def test_a_new_presence_session_expires_the_hush(app, session, feed, store):
    told = feed.line(PK, ALICE, "camosur shut it", ago=200)
    hushed_since(store, told["sk"])
    store.update_presence("efnet", {"since": "2026-11-20T19:45:00"})

    assert not policy.situate(open_session(app, PK, 3600, 50), []).hushed


def test_a_private_message_is_never_hushed_by_a_stale_mark(app, session, feed, store):
    dm = "PRIV#efnet#bob"
    told = feed.line(dm, BOB, "shut it", ago=200)
    hushed_since(store, told["sk"], pk=dm)

    assert not policy.situate(open_session(app, dm, 3600, 50), []).hushed


def test_a_private_message_hush_is_not_recorded(app, session, feed, store):
    dm = "PRIV#efnet#bob"
    told = feed.line(dm, BOB, "shut it", ago=5)
    opened = open_session(app, dm, 3600, 50)

    marks_module.mark_hushed(opened, told["sk"])

    assert "hushed" not in store.pk_state(dm)


def test_a_turn_is_stored_with_its_decision_and_anchor(app, here, feed, bedrock, db):
    bedrock.text = "yo alice\nwhat's up"
    line = feed.line(PK, ALICE, "camosur: hey")

    deliver(app, line)

    (turn,) = db.between(PK, "TURN#", "TURN#~")
    assert {k: turn[k] for k in ("kind", "heard", "addressed", "action", "said")} == {
        "kind": "channel",
        "heard": 1,
        "addressed": 1,
        "action": "answer",
        "said": 2,
    }
    assert turn["anchor_sk"] == line["sk"]


def test_a_passed_roll_is_stored_with_its_chance(app, here, feed, bedrock, db):
    app.rng.value = 0.99

    deliver(app, feed.line(PK, BOB, STATEMENT))

    (turn,) = db.between(PK, "TURN#", "TURN#~")
    assert (turn["action"], turn["chance"]) == ("pass", 0.30)
    assert "said" not in turn


def test_a_backlog_turn_is_stored_with_the_newest_line_as_anchor(
    app, here, feed, bedrock, db
):
    feed.line(PK, ALICE, "camosur: hey", ago=40)
    newest = feed.line(PK, ALICE, "camosur: you there", ago=30)

    tick(app)

    (turn,) = db.between(PK, "TURN#", "TURN#~")
    assert (turn["kind"], turn["action"]) == ("backlog", "answer")
    assert turn["anchor_sk"] == newest["sk"]
