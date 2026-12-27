import json
import random
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from camosur.brain import biography, context, llm
from camosur.brain.app import App
from camosur.brain.chat.activity import CHAT
from camosur.brain.config import Budget, Config, NetworkConfig, Route
from camosur.brain.reflect import job, lately, model, prompts, write
from camosur.brain.reflect import revise as revising
from camosur.brain.testing import logged
from camosur.shared.keys import event_sk

PK = "CHAN#efnet##lobby"
NAME = "#lobby"
CHANNEL = f"efnet#{NAME}"
TODAY = date(2026, 11, 20)
ALICE = "alice!~alice@203.0.113.5"
SHARE = "my nephew starts violin lessons monday"
GUEST = "gus!~gus@198.51.100.9"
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
        "guard": Route("model.g", False, 5, 0.1, 0.4),
        "reflection": Route("model.r", False, 4000, 1.0, 4.0),
    },
    budget=Budget(
        usd_per_day=1.0, usd_per_month=20.0, soft_ratio=0.8, lines_per_hour=30
    ),
)
NOON = datetime(2026, 11, 20, 12, tzinfo=ZoneInfo("America/Los_Angeles"))


def person(nick="alice", confidence="certain", style=(), life=(), followups=()):
    return model.Person(nick, confidence, list(style), list(life), list(followups))


def revise(reply, *people, said=None):
    text = reply if isinstance(reply, str) else json.dumps(reply)
    said = {"alice": [SHARE]} if said is None else said
    return revising.revise(text, list(people) or [person()], TODAY, said)


def entry(**fields):
    return {"people": [{"nick": "alice", "evidence": [SHARE], **fields}]}


def test_fenced_json_is_accepted_and_other_text_is_not():
    fenced = "```json\n" + json.dumps(entry(style=["terse"])) + "\n```"

    assert revise(fenced).people["alice"].style == ["terse"]
    assert revise("here you go: {}") is None
    assert revise("[1]") is None


def test_a_list_left_out_keeps_the_stored_notes_and_a_person_left_out_is_untouched():
    current = person(
        style=["terse"], life=["three children"], followups=["ask about school"]
    )

    kept = revise(entry(), current).people["alice"]

    assert kept.style == ["terse"]
    assert kept.life == ["three children"]
    assert [f.text for f in kept.followups] == ["ask about school"]
    assert revise({"people": []}, current).people == {}


NEW_LIFE = {
    "life": ["nephew starts violin lessons"],
    "followups": [{"text": "ask how it went", "due": "2026-11-24"}],
}


def test_evidence_quoted_from_the_persons_own_line_keeps_new_notes():
    got = revise(entry(evidence=["  My Nephew starts VIOLIN LESSONS  "], **NEW_LIFE))

    revised = got.people["alice"]
    assert revised.life == ["nephew starts violin lessons"]
    assert [f.text for f in revised.followups] == ["ask how it went"]
    assert got.dropped == 0


def test_revise_strips_newlines_and_control_chars_from_notes():
    got = revise(
        entry(
            style=["dry\nhumor\x07"],
            life=["nephew starts\r\nviolin lessons"],
            followups=[{"text": "ask\thow\nit\x1b went", "due": "2026-11-24"}],
        )
    )
    revised = got.people["alice"]
    assert revised.style == ["dry humor"]
    assert revised.life == ["nephew starts violin lessons"]
    assert [f.text for f in revised.followups] == ["ask how it went"]


@pytest.mark.parametrize(
    "evidence",
    [
        {},
        {"evidence": []},
        {"evidence": "my nephew starts violin lessons monday"},
        {"evidence": ["my nephew went to the moon"]},
        {"evidence": ["my kids"]},
    ],
    ids=["missing", "empty", "not-a-list", "misattributed", "too-short"],
)
def test_without_verified_evidence_life_is_frozen_and_new_followups_dropped(evidence):
    current = person(life=["three children"], followups=["ask about school"])
    reply = {"people": [{"nick": "alice", "style": ["terse"], **evidence}]}
    reply["people"][0]["life"] = ["Three children", *NEW_LIFE["life"]]
    reply["people"][0]["followups"] = [
        {"text": "ASK about school", "due": "2026-11-25"},
        *NEW_LIFE["followups"],
    ]

    got = revise(reply, current)

    revised = got.people["alice"]
    assert revised.style == ["terse"]
    assert revised.life == ["Three children"]
    assert [f.text for f in revised.followups] == ["ASK about school"]
    assert got.dropped == 2


def test_without_evidence_and_no_lists_the_stored_notes_stay():
    current = person(life=["three children"], followups=["ask about school"])

    got = revise({"people": [{"nick": "alice"}]}, current)

    revised = got.people["alice"]
    assert revised.life == ["three children"]
    assert [f.text for f in revised.followups] == ["ask about school"]
    assert got.dropped == 0


def test_evidence_must_be_a_line_the_same_nick_said():
    other = {"alice": ["unrelated chatter here"], "bob": [SHARE]}

    got = revise(entry(**NEW_LIFE), said=other)

    assert got.people["alice"].life == []
    assert got.people["alice"].followups == []
    assert got.dropped == 2
    assert revise(entry(**NEW_LIFE), said={}).people["alice"].life == []


def test_identifiers_are_dropped_from_every_list():
    got = revise(
        entry(
            style=["terse", "call 555-123-4567"],
            life=["birthday is 12 Mar", "took up pottery"],
            followups=[{"text": "ask about 12 Oak Street", "due": "2026-11-22"}],
        )
    )

    revised = got.people["alice"]
    assert revised.style == ["terse"]
    assert revised.life == ["took up pottery"]
    assert revised.followups == []
    assert got.dropped == 3


def test_a_style_note_about_a_life_topic_is_dropped_but_a_life_note_is_kept():
    got = revise(
        entry(style=["has a chronic illness", "terse"], life=["has a chronic illness"])
    )

    assert got.people["alice"].style == ["terse"]
    assert got.people["alice"].life == ["has a chronic illness"]
    assert got.dropped == 1


@pytest.mark.parametrize("note", ["has a bad knee", "mentions their knees"])
def test_a_style_note_about_knees_is_dropped(note):
    got = revise(entry(style=[note, "terse"]))

    assert got.people["alice"].style == ["terse"]


@pytest.mark.parametrize("confidence", ["probable", "none"])
def test_uncertain_people_get_style_only(confidence):
    guest = person("alice", confidence)

    got = revise(
        entry(
            style=["terse"],
            life=["three children"],
            followups=[{"text": "ask", "due": "2026-11-22"}],
        ),
        guest,
    )

    assert got.people["alice"] == model.Revised(["terse"], [], [])
    assert got.dropped == 2


def test_bounds_on_count_and_length_and_duplicates():
    long = "x" * 121
    styles = [f"habit {i}" for i in range(7)]

    got = revise(entry(style=[*styles, "Habit 0", long], life=[long]))

    assert got.people["alice"].style == styles[:5]
    assert got.people["alice"].life == []
    assert got.dropped == 4


def test_followups_are_clamped_capped_and_need_a_date():
    items = [
        {"text": "a", "due": "2026-11-20"},
        {"text": "b", "due": "2027-01-01"},
        {"text": "c", "due": "2026-11-25"},
        {"text": "d", "due": "someday"},
        {"text": "e"},
        "f",
    ]

    got = revise(entry(followups=items))

    assert got.people["alice"].followups == [
        model.Followup("a", "2026-11-21"),
        model.Followup("b", "2026-12-04"),
    ]
    assert got.dropped == 4


def test_open_followups_stay_and_count_toward_three():
    current = person(followups=["x", "y"])
    items = [
        {"text": "X", "due": "2026-11-22"},
        {"text": "y", "due": "2026-11-23"},
        {"text": "z", "due": "2026-11-24"},
        {"text": "w", "due": "2026-11-24"},
    ]

    got = revise(entry(followups=items), current)

    assert [f.text for f in got.people["alice"].followups] == ["X", "y", "z"]
    assert got.dropped == 1


def test_unknown_nicks_and_malformed_entries_are_dropped():
    got = revise(
        {"people": [{"nick": "zed"}, "alice", {"nick": "ALICE", "style": ["t"]}]}
    )

    assert list(got.people) == ["alice"]
    assert got.dropped == 2


def test_prompt_shows_each_person_and_the_stored_notes():
    system, messages = prompts.prompt(
        [
            person(style=["terse"], life=["three children"], followups=["ask"]),
            person("gus", "none"),
        ],
        [{"kind": "say", "source": ALICE, "text": "hi all"}],
        "2026-11-20",
        "camosur",
    )

    content = messages[0]["content"]
    assert system == context.named(prompts.PROMPT, "camosur")
    assert "Today is 2026-11-20." in content
    assert (
        "- alice (certain)\n  style: terse\n  life: three children\n  open follow-up: ask"
        in content
    )
    assert "- gus (guest)" in content
    assert "<alice> hi all" in content


class FakeBedrock:
    def __init__(self):
        self.calls = []
        self.text = "{}"
        self.verdict = "KEEP"
        self.error = None
        self.during = None
        self.texts = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        guarding = kwargs["modelId"] == "model.g"
        step = self.texts.pop(0) if self.texts and not guarding else self.text
        if isinstance(step, Exception):
            raise step
        if self.during and not guarding:
            self.during()
        return {
            "output": {
                "message": {"content": [{"text": self.verdict if guarding else step}]}
            },
            "stopReason": "end_turn",
            "usage": {"inputTokens": 1000, "outputTokens": 100},
        }


@pytest.fixture(autouse=True)
def no_lately_call(monkeypatch):
    monkeypatch.setattr(lately, "imagine", lambda app: None)


@pytest.fixture
def clock(clock):
    clock.now = NOON.timestamp()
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
        {"network": "efnet", "name": NAME, "joined": True, "chattiness": 3},
    )
    db.put("MASK", "alice#1", {"handle": "alice", "mask": "*!*alice@203.0.113.5"})
    return App(CONFIG, persona, store, random.Random(0))


class Feed:
    def __init__(self, db, clock):
        self.db = db
        self.clock = clock
        self.seq = 0

    def line(self, source, text, ago=600, pk=PK, own=False, activity=None):
        self.seq += 1
        self.db.put(
            pk,
            event_sk(self.clock.now - ago, self.seq),
            {
                "kind": "say",
                "source": source,
                "text": text,
                **({"self": True} if own else {}),
                **({"activity": activity} if activity else {}),
            },
        )


@pytest.fixture
def feed(db, clock):
    return Feed(db, clock)


def run(app):
    job.reflect(app)


def put_followup_item(db, due, text, channel=CHANNEL, handle="alice"):
    db.put(
        f"PERSON#{handle}", f"FOLLOWUP#{due}#old", {"text": text, "channel": channel}
    )


def test_a_night_writes_notes_followups_stats_and_marks_the_pk(
    app, feed, bedrock, store, db, caplog
):
    feed.line(ALICE, SHARE, ago=300)
    feed.line(ALICE, "also long solo runs are my thing", ago=200)
    bedrock.text = json.dumps(
        entry(
            style=["likes long solo runs"],
            life=["nephew starts violin lessons"],
            followups=[{"text": "ask how the violin lesson went", "due": "2026-11-24"}],
        )
    )

    run(app)

    notes = store.notes("alice")
    assert [n["text"] for n in notes["life"]] == ["nephew starts violin lessons"]
    assert notes["life"][0] == {
        "text": "nephew starts violin lessons",
        "date": "2026-11-20",
        "channel": CHANNEL,
    }
    assert [n["text"] for n in notes["style"]] == ["likes long solo runs"]
    (followup,) = store.followups("alice", "9999-12-31")
    assert followup["sk"].startswith("FOLLOWUP#2026-11-24#")
    assert followup["channel"] == CHANNEL
    assert int(followup["expires"]) == int(
        datetime(2026, 12, 1, tzinfo=ZoneInfo("America/Los_Angeles")).timestamp()
    )
    (day,) = store.stats("alice", "2026-11-20")
    assert day["lines"] == 2
    assert store.pk_state(PK)["reflected"].startswith("EV#")
    out = logged(caplog)
    assert (
        f"reflect pk={PK} events=2 people=1 life=1 style=1 followups=1 dropped=0" in out
    )
    assert "violin" not in out
    call, *checks = bedrock.calls
    assert call["modelId"] == "model.r"
    assert call["inferenceConfig"]["temperature"] == 0.3
    assert [c["modelId"] for c in checks] == ["model.g", "model.g"]
    assert {c["inferenceConfig"]["temperature"] for c in checks} == {0.0}
    assert store.spend("2026-11-20", "2026-11")[0] > 0


def test_only_lines_after_the_marker_are_read_and_an_empty_night_makes_no_call(
    app, feed, bedrock, store
):
    feed.line(ALICE, "old news", ago=900)
    run(app)
    bedrock.calls.clear()

    run(app)

    assert bedrock.calls == []
    feed.line(ALICE, "fresh", ago=10)
    run(app)
    (call,) = bedrock.calls
    content = call["messages"][0]["content"][0]["text"]
    assert "fresh" in content and "old news" not in content


def test_lines_older_than_twenty_six_hours_are_ignored(app, feed, bedrock):
    feed.line(ALICE, "ancient", ago=27 * 3600)

    run(app)

    assert bedrock.calls == []


def test_own_lines_dm_lines_and_game_lines_are_not_conversation(app, feed, bedrock, db):
    owner = "daVE|!~erin@2001:db8:754:3c00:1:2:3:4"
    feed.line("camosur!~c@h", "the door creaks open", own=True, activity="west_marches")
    feed.line(ALICE, "!seen bob")
    feed.line(owner, "person list", pk="PRIV#efnet#dave")
    feed.line(ALICE, "hi there", pk="PRIV#efnet#alice")
    db.put(
        "SELF",
        "STATE",
        {"answered": {"PRIV#efnet#dave": "x", "PRIV#efnet#alice": "y"}},
    )

    run(app)

    assert bedrock.calls == []


def test_bad_json_writes_nothing_and_leaves_the_lines_for_another_try(
    app, feed, bedrock, store, caplog
):
    feed.line(ALICE, "hello")
    bedrock.text = "sorry, no"

    run(app)

    assert "parse=error" in logged(caplog)
    assert store.notes("alice") == {"life": [], "style": [], "moments": []}
    assert store.stats("alice", "2026-01-01") == []
    assert "reflected" not in store.pk_state(PK)


def test_hard_budget_skips_the_run_without_a_call(app, feed, bedrock, store, caplog):
    feed.line(ALICE, "hello")
    store.update_budget_state({"hard_until": "2026-11-21"})

    run(app)

    assert bedrock.calls == []
    assert "skipped=budget" in logged(caplog)
    assert "reflected" not in store.pk_state(PK)


def test_a_revised_list_replaces_this_channels_notes_and_keeps_other_channels(
    app, feed, bedrock, store, db
):
    store.put_notes(
        "alice",
        {
            "life": [
                {"text": "three children", "date": "2026-10-01", "channel": CHANNEL},
                {"text": "stale", "date": "2026-10-01", "channel": CHANNEL},
                {"text": "moved", "date": "2026-09-01", "channel": "efnet##other"},
            ],
            "style": [
                {"text": "terse", "date": "2026-10-01", "channel": "efnet##other"}
            ],
        },
    )
    put_followup_item(db, "2026-11-22", "ask about the move")
    put_followup_item(db, "2026-11-23", "elsewhere", channel="efnet##other")
    feed.line(ALICE, SHARE)
    bedrock.text = json.dumps(
        entry(
            style=["terse", "answers fast"],
            life=["THREE children", "new puppy"],
            followups=[],
        )
    )

    run(app)

    notes = store.notes("alice")
    assert notes["life"] == [
        {"text": "moved", "date": "2026-09-01", "channel": "efnet##other"},
        {"text": "three children", "date": "2026-10-01", "channel": CHANNEL},
        {"text": "new puppy", "date": "2026-11-20", "channel": CHANNEL},
    ]
    assert notes["style"][0] == {
        "text": "terse",
        "date": "2026-10-01",
        "channel": "efnet##other",
    }
    assert [f["text"] for f in store.followups("alice", "9999-12-31")] == ["elsewhere"]
    system_and_user = bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert "three children" in system_and_user and "moved" not in system_and_user
    assert (
        "ask about the move" in system_and_user and "elsewhere" not in system_and_user
    )


def stored_about(db, handle="alice"):
    return [item["sk"] for item in db.between(f"PERSON#{handle}")]


def test_a_person_forgotten_during_the_model_call_stays_forgotten(
    app, feed, bedrock, store, db, caplog
):
    note = {"text": "three children", "date": "2026-10-01", "channel": CHANNEL}
    store.put_notes("alice", {"life": [note], "style": []})
    put_followup_item(db, "2026-11-22", "ask about the move")
    feed.line(ALICE, SHARE)
    bedrock.text = json.dumps(
        entry(
            style=["answers fast"],
            life=["three children", "nephew starts violin lessons"],
            followups=[{"text": "ask how the violin lesson went", "due": "2026-11-24"}],
        )
    )
    bedrock.during = lambda: CHAT.forget(store, "alice")

    run(app)

    assert stored_about(db) == []
    assert store.pk_state(PK)["reflected"].startswith("EV#")
    assert f"reflect pk={PK} events=1 changed=1" in logged(caplog)


def test_a_person_removed_during_the_model_call_gets_nothing_stored(
    app, feed, bedrock, db
):
    feed.line(ALICE, SHARE)
    bedrock.text = json.dumps(entry(style=["answers fast"]))
    bedrock.during = lambda: db.delete("MASK", "alice#1")

    run(app)

    assert stored_about(db) == []


def test_a_note_changed_during_the_model_call_is_kept(app, feed, bedrock, store):
    merged = {"text": "plays chess", "date": "2026-11-19", "channel": CHANNEL}
    feed.line(ALICE, SHARE)
    bedrock.text = json.dumps(entry(style=["answers fast"]))
    bedrock.during = lambda: store.put_notes("alice", {"life": [], "style": [merged]})

    run(app)

    assert store.notes("alice") == {"life": [], "style": [merged], "moments": []}


def test_an_unchanged_followup_is_not_rewritten(app, feed, bedrock, store, db):
    put_followup_item(db, "2026-11-22", "ask about the move")
    feed.line(ALICE, "hi")
    bedrock.text = json.dumps(
        entry(followups=[{"text": "ask about the move", "due": "2026-12-01"}])
    )

    run(app)

    (item,) = store.followups("alice", "9999-12-31")
    assert item["sk"] == "FOLLOWUP#2026-11-22#old"


def test_probable_and_guest_speakers_get_style_notes_only(
    app, feed, bedrock, store, db
):
    store.put_seen(
        "alice",
        "efnet",
        {
            "prefix": ALICE,
            "seen_at": int(NOON.timestamp()) - 3600,
            "confidence": "certain",
            "connected": False,
        },
    )
    feed.line("alyce!~alice@203.0.113.77", "bit of banter")
    feed.line(GUEST, "visiting from elsewhere")
    bedrock.text = json.dumps(
        {
            "people": [
                {"nick": "alyce", "style": ["jokes a lot"], "life": ["three children"]},
                {
                    "nick": "gus",
                    "style": ["polite"],
                    "life": ["three children"],
                    "followups": [{"text": "ask", "due": "2026-11-22"}],
                },
            ]
        }
    )

    run(app)

    assert store.notes("alice")["life"] == []
    assert [n["text"] for n in store.notes("alice")["style"]] == ["jokes a lot"]
    guest = db.get("GUEST#~gus@198.51.100.9", "NOTES")
    assert [n["text"] for n in guest["style"]] == ["polite"]
    assert guest["life"] == []
    assert int(guest["expires"]) == int(NOON.timestamp()) + 30 * 86400
    assert store.followups("alice", "9999-12-31") == []


def test_the_stats_note_is_replaced_each_night_and_the_model_never_sees_it(
    app, feed, bedrock, store
):
    store.put_notes(
        "alice",
        {
            "life": [],
            "style": [
                {"text": "old summary", "date": "2026-11-01", "source": "stats"},
                {"text": "terse", "date": "2026-11-01", "channel": CHANNEL},
            ],
        },
    )
    for i in range(20):
        feed.line(ALICE, f"line {i}", ago=500 - i)
    bedrock.text = json.dumps(entry(style=["terse"]))

    run(app)

    style = store.notes("alice")["style"]
    assert [n["text"] for n in style] == [
        "terse",
        "20 lines, runs of up to 20 lines (14 d)",
    ]
    assert style[1]["source"] == "stats"
    assert "old summary" not in bedrock.calls[0]["messages"][0]["content"][0]["text"]


def test_stats_are_stored_per_day_and_channel_for_certain_people_only(
    app, feed, bedrock, store, db
):
    feed.line(ALICE, "morning", ago=25 * 3600)
    feed.line(ALICE, "evening")
    feed.line(GUEST, "hi")
    run(app)

    days = {k["sk"] for k in db.prefixed("PERSON#alice", "STATS#")}

    assert days == {
        "STATS#2026-11-19#CHAN#efnet##lobby",
        "STATS#2026-11-20#CHAN#efnet##lobby",
    }
    assert db.between("PERSON#gus") == []


def sincerity_run(app, feed, bedrock, life=("new puppy",), followups=()):
    feed.line(ALICE, SHARE, ago=300)
    bedrock.text = json.dumps(
        entry(
            life=list(life),
            followups=[{"text": t, "due": "2026-11-24"} for t in followups],
        )
    )
    run(app)


def guard_calls(bedrock):
    return [c for c in bedrock.calls if c["modelId"] == "model.g"]


def test_a_new_note_the_guard_keeps_is_written_and_shown_its_evidence(
    app, feed, bedrock, store
):
    sincerity_run(app, feed, bedrock, followups=["ask about the puppy"])

    assert [n["text"] for n in store.notes("alice")["life"]] == ["new puppy"]
    assert len(store.followups("alice", "9999-12-31")) == 1
    (first, _) = guard_calls(bedrock)
    content = first["messages"][0]["content"][0]["text"]
    assert "Note: new puppy" in content
    assert f"- {SHARE}" in content
    assert "<alice> " + SHARE in content


@pytest.mark.parametrize("verdict", ["DROP", "maybe", ""])
def test_a_new_note_without_a_leading_keep_is_dropped_and_counted(
    app, feed, bedrock, store, caplog, verdict
):
    bedrock.verdict = verdict
    sincerity_run(app, feed, bedrock, followups=["ask about the puppy"])

    assert store.notes("alice")["life"] == []
    assert store.followups("alice", "9999-12-31") == []
    assert "life=0 style=0 followups=0 dropped=2" in logged(caplog)


def test_a_guard_error_drops_the_candidate_and_the_run_completes(
    app, feed, bedrock, store, caplog, monkeypatch
):
    real = bedrock.converse

    def failing(**kwargs):
        if kwargs["modelId"] == "model.g":
            raise RuntimeError("boom")
        return real(**kwargs)

    monkeypatch.setattr(bedrock, "converse", failing)
    sincerity_run(app, feed, bedrock)

    assert store.notes("alice")["life"] == []
    assert "dropped=1" in logged(caplog)
    assert store.pk_state(PK)["reflected"].startswith("EV#")
    (warning,) = [
        r
        for r in caplog.records
        if r.levelname == "WARNING" and r.name == "brain.reflect"
    ]
    assert warning.getMessage() == "sincerity_check result=error error=RuntimeError"
    assert warning.exc_info is None


def test_a_denied_guard_call_drops_the_candidate(
    app, feed, bedrock, store, monkeypatch
):
    def denied(**kwargs):
        raise llm.Denied

    real = bedrock.converse
    monkeypatch.setattr(
        bedrock,
        "converse",
        lambda **kw: denied(**kw) if kw["modelId"] == "model.g" else real(**kw),
    )
    sincerity_run(app, feed, bedrock)

    assert store.notes("alice")["life"] == []


def test_stored_notes_and_open_followups_are_not_rechecked(
    app, feed, bedrock, store, db
):
    store.put_notes(
        "alice",
        {
            "life": [{"text": "has a dog", "date": "2026-11-01", "channel": CHANNEL}],
            "style": [],
        },
        None,
    )
    put_followup_item(db, "2026-11-22", "ask about the vet")
    bedrock.verdict = "DROP"
    sincerity_run(
        app, feed, bedrock, life=["has a dog"], followups=["ask about the vet"]
    )

    assert guard_calls(bedrock) == []
    assert [n["text"] for n in store.notes("alice")["life"]] == ["has a dog"]
    assert len(store.followups("alice", "9999-12-31")) == 1


def test_only_the_new_candidate_among_stored_ones_is_checked(app, feed, bedrock, store):
    store.put_notes(
        "alice",
        {
            "life": [{"text": "has a dog", "date": "2026-11-01", "channel": CHANNEL}],
            "style": [],
        },
        None,
    )
    sincerity_run(app, feed, bedrock, life=["has a dog", "new puppy"])

    (check,) = guard_calls(bedrock)
    assert "Note: new puppy" in check["messages"][0]["content"][0]["text"]


def test_the_check_shows_only_the_last_ten_lines(app, feed, bedrock):
    for n in range(12):
        feed.line(ALICE, f"filler line number {n}", ago=900 - n)
    sincerity_run(app, feed, bedrock)

    (check,) = guard_calls(bedrock)
    content = check["messages"][0]["content"][0]["text"]
    assert "filler line number 0" not in content
    assert "filler line number 11" in content


def stored_stats(db, day="2026-11-20"):
    return db.get("PERSON#alice", f"STATS#{day}#{PK}")


def test_a_later_run_on_the_same_day_adds_to_the_stored_counts(app, feed, bedrock, db):
    feed.line(ALICE, "one", ago=900)
    feed.line(ALICE, "two", ago=800)
    run(app)
    feed.line(ALICE, "three", ago=300)
    feed.line(GUEST, "hi", ago=200)
    feed.line(ALICE, "four", ago=100)
    run(app)

    item = stored_stats(db)

    assert item["lines"] == 4
    assert item["longest_run"] == 2


def test_a_retry_after_a_failed_run_does_not_count_stats_twice(
    app, feed, bedrock, db, monkeypatch
):
    feed.line(ALICE, "one", ago=900)
    feed.line(ALICE, "two", ago=800)

    real = write.write_notes

    def boom(*args):
        raise RuntimeError("write failed")

    monkeypatch.setattr(write, "write_notes", boom)
    with pytest.raises(RuntimeError):
        run(app)
    monkeypatch.setattr(write, "write_notes", real)
    run(app)

    assert stored_stats(db)["lines"] == 2


def test_reflection_skips_channels_on_unconfigured_networks(app, db):
    db.put(
        "CHAN#tilde##bots",
        "META",
        {"network": "tilde", "name": "#bots", "joined": True},
    )
    assert job.all_pks(app) == [PK]


def two_channels(app, feed, db):
    db.put(
        "CHAN#efnet##other",
        "META",
        {"network": "efnet", "name": "#other", "joined": True},
    )
    feed.line(ALICE, "one", pk="CHAN#efnet##other")
    feed.line(ALICE, "two")


def test_a_failing_pk_does_not_stop_the_others_and_the_run_then_raises(
    app, feed, bedrock, db, store, monkeypatch, caplog
):
    two_channels(app, feed, db)
    real = job.reflect_pk

    def flaky(app_, pk):
        if pk == "CHAN#efnet##other":
            raise ValueError("secret text")
        real(app_, pk)

    monkeypatch.setattr(job, "reflect_pk", flaky)

    with pytest.raises(ValueError):
        run(app)

    out = logged(caplog)
    assert "reflect pk=CHAN#efnet##other error=ValueError" in out
    assert "secret text" not in out
    assert "reflected" in store.pk_state(PK)
    assert "reflected" not in store.pk_state("CHAN#efnet##other")


def test_the_least_recently_reflected_pk_goes_first(app, feed, bedrock, db, store):
    two_channels(app, feed, db)
    store.update_pk_state("CHAN#efnet##other", {"reflected": "2026-11-01"})

    run(app)

    first = bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert "two" in first


def test_prompts_name_the_configured_nick():
    people = [person()]
    system, _ = prompts.prompt(people, [], "2026-11-20", "carol")
    check, _ = prompts.sincerity_prompt("a note", ("quote",), [], "carol")

    assert "for carol, a chat persona" in system and "camosur" not in system
    assert "that carol, an IRC regular" in check and "camosur" not in check


def test_life_notes_are_capped_across_channels_keeping_the_newest():
    notes = [
        {"text": f"{channel}{n}", "date": f"2026-10-{day:02d}", "channel": channel}
        for day, (channel, n) in enumerate(
            [(c, n) for c in ("efnet##a", "efnet##b", "efnet##c") for n in range(5)],
            start=1,
        )
    ]

    kept = write.cap_life(notes)

    assert len(kept) == write.MAX_LIFE_TOTAL == 10
    assert kept == notes[5:]


def test_a_night_trims_stored_life_notes_past_the_cap(app, feed, bedrock, store):
    store.put_notes(
        "alice",
        {
            "life": [
                {"text": f"fact {n}", "date": f"2026-09-{n + 1:02d}", "channel": ch}
                for n, ch in enumerate(["efnet##x", "efnet##y", "efnet##z"] * 5)
            ],
            "style": [],
        },
    )
    feed.line(ALICE, SHARE)
    bedrock.text = json.dumps(entry(style=[], life=[], followups=[]))

    run(app)

    life = store.notes("alice")["life"]
    assert len(life) == 10
    assert min(n["date"] for n in life) == "2026-09-06"


def test_the_night_purges_expired_items_even_when_a_pk_fails(
    app, feed, store, monkeypatch
):
    purged = []
    monkeypatch.setattr(store, "purge_expired", lambda: purged.append(1) or 0)
    feed.line(ALICE, "hi there")
    monkeypatch.setattr(
        job, "reflect_pk", lambda *_: (_ for _ in ()).throw(ValueError())
    )

    with pytest.raises(ValueError):
        run(app)

    assert purged == [1]


def test_reflection_drops_plugin_commands_even_with_empty_ignore_prefixes(
    app, feed, bedrock
):
    app.config.networks["efnet"] = NetworkConfig(
        "efnet",
        ("camosur", "camosur_"),
        ("*!*erin@2001:db8:754:3c??:*",),
        ignore_prefixes=(),
    )
    feed.line(ALICE, "!weather")
    feed.line(ALICE, "!slap bob")
    feed.line(ALICE, "!help")

    run(app)

    assert bedrock.calls == []


def test_style_notes_and_stats_are_channel_scoped(app, feed, bedrock, store, db):
    store.put_notes(
        "alice",
        {
            "life": [],
            "style": [
                {
                    "text": "other channel style",
                    "date": "2026-11-01",
                    "channel": "efnet##other",
                },
                {
                    "text": "other channel stats",
                    "date": "2026-11-01",
                    "source": "stats",
                    "channel": "efnet##other",
                },
                {
                    "text": "legacy global stats",
                    "date": "2026-11-01",
                    "source": "stats",
                },
            ],
        },
    )
    store.put_stats("alice", "2026-11-19", "CHAN#efnet##other", {"lines": 25})
    feed.line(ALICE, SHARE, ago=100)
    bedrock.text = json.dumps(entry(style=["dry humor"]))

    run(app)

    prompt_text = bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert "other channel style" not in prompt_text
    assert "legacy global stats" not in prompt_text
    style = store.notes("alice")["style"]
    assert style == [
        {
            "text": "other channel style",
            "date": "2026-11-01",
            "channel": "efnet##other",
        },
        {
            "text": "other channel stats",
            "date": "2026-11-01",
            "source": "stats",
            "channel": "efnet##other",
        },
        {"text": "dry humor", "date": "2026-11-20", "channel": CHANNEL},
    ]


def test_room_note_is_revised_screened_and_persisted(app, feed, bedrock, store, caplog):
    store.put_room_note(PK, "Old room note", "2026-11-19")
    feed.line(ALICE, SHARE, ago=100)
    bedrock.text = json.dumps(
        {
            "room": "homelabs\nand retro gaming; regulars: alice",
            "people": [{"nick": "alice", "style": ["dry humor"]}],
        }
    )

    run(app)

    prompt_text = bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert "Channel note: Old room note" in prompt_text
    assert store.room_note(PK) == "homelabs and retro gaming; regulars: alice"
    assert "room=1" in logged(caplog)


@pytest.mark.parametrize(
    "bad_room",
    [
        "call 555-123-4567",
        "alice is laid off from work",
        "x" * 121,
        123,
    ],
)
def test_bad_room_note_is_dropped_and_leaves_stored_unchanged(bad_room):
    got = revise({"room": bad_room, "people": []})
    assert got.room_note is None
    assert got.dropped == 1


def test_empty_room_note_clears_stored_note(app, feed, bedrock, store):
    store.put_room_note(PK, "Old room note", "2026-11-19")
    feed.line(ALICE, SHARE, ago=100)
    bedrock.text = json.dumps({"room": "   ", "people": []})

    run(app)

    assert store.room_note(PK) == ""


def test_reflect_reads_lines_under_the_runtime_fallback_nick_as_its_own(
    app, feed, bedrock, store
):
    from camosur.shared.keys import NICK_SK, net_pk

    store.db.put(net_pk("efnet"), NICK_SK, {"nick": "Guest123"})
    feed.line("Guest123!~bot@example.invalid", "just me talking", ago=100)
    feed.line(ALICE, SHARE, ago=50)
    bedrock.text = json.dumps({"people": []})

    run(app)

    notes, memory = bedrock.calls
    prompt_text = notes["messages"][0]["content"][0]["text"]
    assert "for Guest123," in notes["system"][0]["text"]
    assert "Guest123" not in prompt_text
    assert "<alice>" in prompt_text
    content = memory["messages"][0]["content"][0]["text"]
    assert "<Guest123> just me talking\n<alice>" in content


@pytest.mark.parametrize("style", [[], ["answers fast"]])
def test_a_reflection_write_keeps_stored_moments_of_every_channel(
    app, feed, bedrock, store, style
):
    moments = [
        {"text": "called every tea soup", "channel": CHANNEL},
        {"text": "counted pigeons as a bit", "channel": "efnet##other"},
    ]
    store.put_notes("alice", {"life": [], "style": [], "moments": moments})
    feed.line(ALICE, SHARE)
    bedrock.text = json.dumps(entry(style=style))

    run(app)

    notes = store.notes("alice")
    assert [n["text"] for n in notes["style"]] == style
    assert notes["moments"] == moments


OWN = "camosur!~c@h"
TOLD = "my cousin keeps bees out back"


def proposal(text="has a cousin", evidence=TOLD, **fields):
    return {"kind": "about", "text": text, "evidence": evidence, **fields}


def proposing(bedrock, *items, **reply):
    bedrock.text = json.dumps({"self": list(items), **reply})


def stored_fact(store, text="has a cousin", today="2026-11-19"):
    kept = (biography.Proposal("about", text, "said", TOLD, told=(CHANNEL,)),)
    store.admit_facts(biography.Admission(kept, (), 0), today)


def test_an_own_line_becomes_a_fact_of_its_channel(app, feed, bedrock, store, caplog):
    feed.line(ALICE, "any kids?", ago=300)
    feed.line(OWN, TOLD, ago=200, own=True)
    proposing(bedrock, proposal())

    run(app)

    assert store.facts() == [
        biography.Fact(1, "about", "has a cousin", "2026-11-20", (CHANNEL,), "said")
    ]
    content = bedrock.calls[1]["messages"][0]["content"][0]["text"]
    assert f"<alice> any kids?\n<camosur> {TOLD}" in content
    assert f"reflect pk={PK} events=2 bio kept=1 dropped=0 replaced=0 full=0" in logged(
        caplog
    )


def test_stored_facts_are_listed_with_their_ids_and_one_can_be_replaced(
    app, feed, bedrock, store, caplog
):
    stored_fact(store, "lives alone")
    feed.line(OWN, TOLD, own=True)
    proposing(bedrock, proposal(replaces=1))

    run(app)

    content = bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert "1. about: lives alone" in content
    assert [f.text for f in store.facts()] == ["has a cousin"]
    assert "bio kept=1 dropped=0 replaced=1 full=0" in logged(caplog)


def imagined_fact(store, text="repotted the basil"):
    kept = (biography.Proposal("lately", text, "lived"),)
    store.admit_facts(biography.Admission(kept, (), 0), "2026-11-19")


def test_facts_are_listed_once_and_a_corrected_imagined_one_is_replaced(
    app, feed, bedrock, store
):
    stored_fact(store, "lives alone")
    imagined_fact(store)
    feed.line(OWN, TOLD, own=True)
    told = proposal("put the basil in a bigger pot", kind="lately", replaces=2)
    proposing(bedrock, told)

    run(app)

    content = bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert (
        "On record about camosur:\n1. about: lives alone\n2. lately: repotted the basil"
        in content
    )
    assert "told here" not in content
    assert store.facts()[1:] == [
        biography.Fact(
            3,
            "lately",
            "put the basil in a bigger pot",
            "2026-11-20",
            (CHANNEL,),
            "said",
        )
    ]


def test_a_known_fact_said_again_is_told_in_the_channel(app, feed, bedrock, store):
    imagined_fact(store)
    feed.line(OWN, TOLD, own=True)
    proposing(bedrock, {"again": 1, "evidence": TOLD})

    run(app)

    assert store.facts() == [
        biography.Fact(
            2, "lately", "repotted the basil", "2026-11-20", (CHANNEL,), "said"
        )
    ]


@pytest.mark.parametrize(
    ("item", "reason"),
    [
        ({"again": 1, "evidence": "repotted the basil"}, "evidence"),
        ({"again": 1}, "evidence"),
        ({"again": 7, "evidence": TOLD}, "invalid"),
        ({"again": "1", "evidence": TOLD}, "invalid"),
    ],
)
def test_a_known_fact_given_again_without_its_line_stays_untold(
    app, feed, bedrock, store, caplog, item, reason
):
    imagined_fact(store)
    feed.line(OWN, TOLD, own=True)
    proposing(bedrock, item)

    run(app)

    assert [(f.id, f.source, f.told) for f in store.facts()] == [(1, "lived", ())]
    assert f"reflect drop list=fact reason={reason}" in logged(caplog)


def test_telling_an_imagined_fact_word_for_word_is_still_checked(
    app, feed, bedrock, store
):
    imagined_fact(store, "has a cousin")
    feed.line(OWN, TOLD, own=True)
    proposing(bedrock, proposal(kind="lately"))

    run(app)

    assert len(guard_calls(bedrock)) == 2
    assert [(f.source, f.told) for f in store.facts()] == [("said", (CHANNEL,))]


@pytest.mark.parametrize(
    "activity", ["west_marches", "slap", "weather", "seen", "yomama"]
)
def test_an_activity_line_never_becomes_a_fact(app, feed, bedrock, store, activity):
    feed.line(ALICE, "hello there", ago=300)
    feed.line(OWN, TOLD, ago=200, own=True, activity=activity)
    proposing(bedrock, proposal())

    run(app)

    assert TOLD not in bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert store.facts() == []


def test_a_persons_line_is_not_evidence_for_a_fact(app, feed, bedrock, store):
    feed.line(ALICE, TOLD)
    proposing(bedrock, proposal())

    run(app)

    assert store.facts() == []


def test_a_night_with_no_human_lines_reflects_own_lines_and_leaves_the_room_note(
    app, feed, bedrock, store
):
    store.put_room_note(PK, "Old room note", "2026-11-19")
    feed.line(OWN, TOLD, own=True)
    proposing(bedrock, proposal(), room="a quiet room")

    run(app)

    assert [f.text for f in store.facts()] == ["has a cousin"]
    assert store.room_note(PK) == "Old room note"
    assert "reflected" in store.pk_state(PK)


def test_an_own_line_is_not_evidence_for_a_persons_life_note(app, feed, bedrock, store):
    feed.line(ALICE, "hello there", ago=300)
    feed.line(OWN, SHARE, ago=200, own=True)
    bedrock.text = json.dumps(entry(life=["nephew starts violin lessons"]))

    run(app)

    assert store.notes("alice")["life"] == []


def test_the_check_of_a_persons_note_does_not_show_own_lines(app, feed, bedrock):
    feed.line(OWN, "so your nephew plays violin now", ago=400, own=True)
    sincerity_run(app, feed, bedrock)

    (check,) = guard_calls(bedrock)
    assert "plays violin now" not in check["messages"][0]["content"][0]["text"]


def test_own_lines_do_not_change_a_persons_stats(app, feed, bedrock, db):
    feed.line(ALICE, "one", ago=300)
    feed.line(OWN, TOLD, ago=200, own=True)

    run(app)

    assert stored_stats(db)["lines"] == 1


@pytest.mark.parametrize("verdict", ["DROP", "maybe", ""])
def test_an_own_line_about_being_a_bot_does_not_pass_the_sincerity_check(
    app, feed, bedrock, store, caplog, verdict
):
    bedrock.verdict = verdict
    line = "i'm just a bot, built to be useful"
    feed.line(OWN, line, own=True)
    proposing(bedrock, proposal("is a bot built to be useful", line))

    run(app)

    (check,) = guard_calls(bedrock)
    assert "being an AI, a bot" in check["system"][0]["text"]
    assert line in check["messages"][0]["content"][0]["text"]
    assert store.facts() == []
    assert "reflect drop list=fact reason=insincere" in logged(caplog)
    assert "bio kept=0 dropped=1" in logged(caplog)


def test_a_guard_error_drops_the_fact(app, feed, bedrock, store, caplog, monkeypatch):
    real = bedrock.converse

    def failing(**kwargs):
        if kwargs["modelId"] == "model.g":
            raise RuntimeError("boom")
        return real(**kwargs)

    monkeypatch.setattr(bedrock, "converse", failing)
    feed.line(OWN, TOLD, own=True)
    proposing(bedrock, proposal())

    run(app)

    assert store.facts() == []
    assert "reflect drop list=fact reason=error" in logged(caplog)
    assert "reflected" in store.pk_state(PK)


def test_the_fact_check_shows_the_lines_around_the_evidence(app, feed, bedrock):
    feed.line(ALICE, "any kids?", ago=910)
    feed.line(OWN, TOLD, ago=900, own=True)
    for n in range(12):
        feed.line(ALICE, f"filler line number {n}", ago=800 - n)
    proposing(bedrock, proposal())

    run(app)

    earnest, own_life = guard_calls(bedrock)
    assert "sincerely said" in earnest["system"][0]["text"]
    assert "whose life" in own_life["system"][0]["text"]
    for check in (earnest, own_life):
        content = check["messages"][0]["content"][0]["text"]
        assert "<alice> any kids?" in content
        assert "filler line number 11" not in content


def test_the_earnest_check_reads_the_line_and_not_the_wording_of_the_fact(
    app, feed, bedrock
):
    feed.line(OWN, TOLD, own=True)
    proposing(bedrock, proposal())

    run(app)

    earnest, own_life = (
        c["messages"][0]["content"][0]["text"] for c in guard_calls(bedrock)
    )
    assert "Fact:" not in earnest
    assert "Fact:" in own_life
    assert TOLD in earnest


def test_a_passing_fact_said_again_is_renewed_only_when_its_line_says_it(
    app, feed, bedrock, store
):
    bedrock.verdict = "DROP"
    fact = biography.Proposal(
        biography.LATELY, "painted the shed", biography.SAID, told=(CHANNEL,)
    )
    store.admit_facts(biography.Admission((fact,), (), 0), "2026-11-15")
    feed.line(OWN, TOLD, own=True)
    proposing(bedrock, {"again": 1, "evidence": TOLD})

    run(app)

    assert len(guard_calls(bedrock)) == 1
    assert [(f.id, f.said) for f in store.facts()] == [(1, "2026-11-15")]


def test_a_new_fact_with_a_stray_again_key_is_still_a_new_fact(
    app, feed, bedrock, store
):
    feed.line(OWN, TOLD, own=True)
    proposing(bedrock, proposal(again=None))

    run(app)

    assert [f.text for f in store.facts()] == ["has a cousin"]


def test_an_expired_lately_fact_said_again_is_rechecked(
    app, feed, bedrock, store, caplog
):
    bedrock.verdict = "DROP"
    fact = biography.Proposal(
        biography.LATELY, "painted the shed", biography.SAID, told=(CHANNEL,)
    )
    store.admit_facts(biography.Admission((fact,), (), 0), "2026-10-20")
    feed.line(OWN, TOLD, own=True)
    proposing(bedrock, proposal("painted the shed", kind="lately"))

    run(app)

    assert len(guard_calls(bedrock)) == 1
    assert "reflect drop list=fact reason=insincere" in logged(caplog)


@pytest.mark.parametrize(
    ("deletion", "item"),
    [
        (lambda store: store.delete_fact(1), proposal("lives alone")),
        (lambda store: store.delete_fact(1), proposal(replaces=1)),
        (lambda store: store.clear_facts(), proposal("LIVES ALONE")),
    ],
    ids=["same-text", "replacement", "cleared"],
)
def test_a_fact_deleted_during_the_model_call_stays_deleted(
    app, feed, bedrock, store, caplog, deletion, item
):
    stored_fact(store, "lives alone")
    feed.line(OWN, TOLD, own=True)
    proposing(bedrock, item)
    bedrock.during = lambda: deletion(store)

    run(app)

    assert store.facts() == []
    assert "reflect drop list=fact reason=deleted" in logged(caplog)


def test_a_fact_refused_at_the_cap_is_logged(app, feed, bedrock, store, caplog):
    for n in range(17):
        stored_fact(store, f"{n:02d} " + "x" * 116)
    feed.line(OWN, TOLD, own=True)
    proposing(bedrock, proposal())

    run(app)

    assert "reflect drop list=fact reason=full" in logged(caplog)
    assert "bio kept=0 dropped=0 replaced=0 full=1" in logged(caplog)


@pytest.mark.parametrize(
    ("item", "reason"),
    [
        ("nope", "invalid"),
        (proposal(kind="myth"), "kind"),
        (proposal("x" * 121), "length"),
        (proposal(evidence="never said this"), "evidence"),
        (proposal("call 555-123-4567"), "identifier"),
        (proposal("plays chess with grace"), "nick"),
    ],
)
def test_a_screened_fact_is_logged_by_reason(caplog, item, reason):
    caplog.set_level("INFO", logger="brain.reflect")
    text = json.dumps({"self": [item]})

    got = revising.remember(text, [], {}, [TOLD], {"grace"})

    assert got.facts == ()
    assert got.facts_dropped == 1
    assert drops(caplog) == [f"reflect drop list=fact reason={reason}"]


def drops(caplog):
    return [
        r.getMessage()
        for r in caplog.records
        if r.getMessage().startswith("reflect drop")
    ]


@pytest.mark.parametrize(
    "note",
    ["is rude to camosur", "thanks Camosur_ a lot", "talks to camosur: every day"],
)
def test_a_style_note_naming_the_persona_is_dropped(note, caplog):
    text = json.dumps(entry(style=[note, "terse"]))
    kept = revising.revise(
        text, [person()], TODAY, {"alice": [SHARE]}, ("camosur", "camosur_")
    )
    assert kept.people["alice"].style == ["terse"]
    assert drops(caplog) == ["reflect drop list=style reason=attitude"]


def test_a_style_note_may_name_other_words_that_hold_the_nick(caplog):
    text = json.dumps(entry(style=["likes camosurf boards"]))
    kept = revising.revise(text, [person()], TODAY, {"alice": [SHARE]}, ("camosur",))
    assert kept.people["alice"].style == ["likes camosurf boards"]


def test_the_notes_prompt_keeps_attitude_out_of_style():
    style = next(
        line for line in prompts.PROMPT.splitlines() if line.startswith("style:")
    )
    assert "treats or feels about {nick}" in style


@pytest.mark.parametrize(
    ("reply", "who", "expected"),
    [
        (entry(style=["has a chronic illness"]), person(), ["style reason=life-topic"]),
        (entry(style=["x" * 121]), person(), ["style reason=length"]),
        (
            entry(style=[f"habit {i}" for i in range(6)]),
            person(),
            ["style reason=cap"],
        ),
        (entry(life=["birthday is 12 Mar"]), person(), ["life reason=identifier"]),
        (
            {"people": [{"nick": "alice", "life": ["new puppy"]}]},
            person(),
            ["life reason=evidence"],
        ),
        (
            entry(life=["new puppy"], followups=[{"text": "ask"}]),
            person(confidence="none"),
            ["life reason=uncertain", "followup reason=uncertain"],
        ),
        (entry(followups=[{"text": "ask"}]), person(), ["followup reason=due"]),
        (entry(followups=["ask"]), person(), ["followup reason=invalid"]),
        (
            {
                "people": [
                    {
                        "nick": "alice",
                        "followups": [{"text": "ask", "due": "2026-11-24"}],
                    }
                ]
            },
            person(),
            ["followup reason=evidence"],
        ),
        (
            entry(followups=[{"text": t, "due": "2026-11-24"} for t in "abc"]),
            person(),
            ["followup reason=cap"],
        ),
        ({"people": [{"nick": "zed"}]}, person(), ["person reason=unknown"]),
        ({"room": 123}, person(), ["room reason=invalid"]),
        ({"room": "call 555-123-4567"}, person(), ["room reason=identifier"]),
    ],
)
def test_every_dropped_item_is_logged_with_its_list_and_reason(
    caplog, reply, who, expected
):
    caplog.set_level("INFO", logger="brain.reflect")

    got = revise(reply, who)

    assert drops(caplog) == [f"reflect drop list={e}" for e in expected]
    assert got.dropped == len(expected)


@pytest.mark.parametrize(("verdict", "reason"), [("DROP", "insincere")])
def test_a_note_the_guard_drops_is_logged_without_its_text_or_nick(
    app, feed, bedrock, caplog, verdict, reason
):
    bedrock.verdict = verdict
    sincerity_run(app, feed, bedrock, followups=["ask about the puppy"])

    assert drops(caplog) == [
        f"reflect drop list=life reason={reason}",
        f"reflect drop list=followup reason={reason}",
    ]


BIT = "yes but soup is a drink"
MOMENT = "insisted soup is a drink, as a bit"


def moment(text=MOMENT, evidence=(BIT,)):
    return {"text": text, "evidence": list(evidence)}


def with_moments(*items, confidence="certain", stored=()):
    who = person(confidence=confidence)._replace(moments=tuple(stored))
    said = {"alice": [BIT], "bob": [SHARE]}
    return revising.remember(moments_reply(*items), [who], said, [], ())


def moments_reply(*items):
    named = [{"nick": "alice", **i} if isinstance(i, dict) else i for i in items]
    return json.dumps({"moments": named})


def test_a_moment_quoting_the_persons_line_is_proposed():
    got = with_moments(moment())

    assert got.moments["alice"] == (model.MomentProposal(MOMENT, (BIT,)),)
    assert got.moments_dropped == 0


@pytest.mark.parametrize(
    ("item", "reason"),
    [
        ("nope", "invalid"),
        (moment(""), "invalid"),
        (moment(evidence=()), "evidence"),
        (moment(evidence=[SHARE]), "evidence"),
        (moment("insisted " + "x" * 120), "length"),
        (moment("insisted on 555-123-4567"), "identifier"),
        (moment("joked about being laid off"), "life-topic"),
        (moment("soup is a drink"), "unattributed"),
        (moment("I insisted soup is a drink"), "unattributed"),
        ({"again": 3}, "again"),
        ({"again": 0}, "again"),
        ({"again": True}, "invalid"),
    ],
)
def test_a_screened_moment_is_logged_by_reason(caplog, item, reason):
    caplog.set_level("INFO", logger="brain.reflect")

    got = with_moments(item, stored=("told a pun", "argued about tea"))

    assert got.moments == {}
    assert drops(caplog) == [f"reflect drop list=moment reason={reason}"]
    assert got.moments_dropped == 1


@pytest.mark.parametrize("confidence", ["probable", "none"])
def test_uncertain_people_get_no_moments(caplog, confidence):
    caplog.set_level("INFO", logger="brain.reflect")

    got = with_moments(moment(), confidence=confidence)

    assert got.moments == {}
    assert drops(caplog) == ["reflect drop list=moment reason=uncertain"]


def test_again_names_a_moment_shown_for_the_person():
    got = with_moments({"again": 2}, stored=("told a pun", "argued about tea"))

    assert got.moments["alice"] == (model.MomentProposal(again=2),)


def test_the_guard_check_leaves_proposed_moments_in_place(app, feed, bedrock, store):
    feed.line(ALICE, BIT, ago=400)
    sincerity_run(app, feed, bedrock)
    assert guard_calls(bedrock)

    feed.line(ALICE, BIT, ago=100)
    feed.line(OWN, TOLD, ago=50, own=True)
    notes = json.dumps({"people": [{"nick": "alice", "life": ["new puppy"]}]})
    bedrock.texts = [notes, moments_reply(moment())]
    run(app)

    assert [m["text"] for m in store.notes("alice")["moments"]] == [MOMENT]


def stored_moment(text, last, channel=CHANNEL):
    return {"text": text, "first": "2026-10-01", "last": last, "channel": channel}


def moments_night(app, feed, bedrock, store, stored, *items):
    store.put_notes("alice", {"life": [], "style": [], "moments": list(stored)})
    feed.line(ALICE, BIT)
    feed.line(OWN, TOLD, ago=500, own=True)
    bedrock.texts = ["{}", moments_reply(*items)]
    run(app)
    return store.notes("alice")["moments"]


def test_a_new_moment_is_dated_with_the_night(app, feed, bedrock, store):
    got = moments_night(app, feed, bedrock, store, [], moment())

    assert got == [
        {
            "text": MOMENT,
            "first": "2026-11-20",
            "last": "2026-11-20",
            "channel": CHANNEL,
        }
    ]


def test_a_new_moment_is_first_dated_with_its_earliest_quoted_line(
    app, feed, bedrock, store
):
    store.put_notes("alice", {"life": [], "style": [], "moments": []})
    feed.line(ALICE, BIT, ago=20 * 3600)
    feed.line(ALICE, BIT)
    feed.line(OWN, TOLD, ago=500, own=True)
    bedrock.texts = ["{}", moments_reply(moment())]
    run(app)

    (kept,) = store.notes("alice")["moments"]
    assert (kept["first"], kept["last"]) == ("2026-11-19", "2026-11-20")


def test_again_moves_last_on_the_moment_numbered_within_the_channel(
    app, feed, bedrock, store
):
    elsewhere = stored_moment("counted pigeons", "2026-11-01", "efnet##other")
    pun, tea = (
        stored_moment("told a pun", "2026-11-02"),
        stored_moment("argued about tea", "2026-11-03"),
    )

    got = moments_night(app, feed, bedrock, store, [elsewhere, pun, tea], {"again": 2})

    assert got == [elsewhere, pun, {**tea, "last": "2026-11-20"}]
    content = bedrock.calls[1]["messages"][0]["content"][0]["text"]
    assert "  moment 1: told a pun\n  moment 2: argued about tea" in content
    assert "pigeons" not in content


def test_a_new_moment_with_a_stored_text_moves_last(app, feed, bedrock, store):
    pun = stored_moment(MOMENT, "2026-11-02")

    got = moments_night(app, feed, bedrock, store, [pun], moment(MOMENT.upper()))

    assert got == [{**pun, "last": "2026-11-20"}]


def test_a_sixth_moment_displaces_the_one_with_the_oldest_last(
    app, feed, bedrock, store
):
    days = ["11-05", "11-01", "11-09", "11-07", "11-03"]
    held = [stored_moment(f"argued about {d}", f"2026-{d}") for d in days]
    elsewhere = stored_moment("counted pigeons", "2026-09-01", "efnet##other")

    got = moments_night(app, feed, bedrock, store, [elsewhere, *held], moment())

    assert [m["text"] for m in got] == [
        "counted pigeons",
        *(f"argued about {d}" for d in days if d != "11-01"),
        MOMENT,
    ]


def test_an_uncertain_speaker_is_not_shown_moments(app, feed, bedrock, store):
    store.put_notes(
        "alice",
        {"life": [], "style": [], "moments": [stored_moment("told a pun", "x")]},
    )
    store.put_seen(
        "alice",
        "efnet",
        {
            "prefix": ALICE,
            "seen_at": int(NOON.timestamp()) - 3600,
            "confidence": "certain",
            "connected": False,
        },
    )
    feed.line("alyce!~alice@203.0.113.77", "bit of banter")
    feed.line(OWN, TOLD, ago=500, own=True)

    run(app)

    assert len(bedrock.calls) == 2
    assert "told a pun" not in str(bedrock.calls)


@pytest.mark.parametrize(
    "text",
    [
        "Ted says soup is a drink",
        "Fred reckons soup is a drink",
        "Jared thinks soup is a drink",
        "red is the best colour, as a bit",
        "need to settle whether soup is a drink",
        "bed is for quitters, as a bit",
    ],
)
def test_a_moment_opening_with_a_name_or_a_non_verb_is_unattributed(text, caplog):
    caplog.set_level("INFO", logger="brain.reflect")

    got = with_moments(moment(text))

    assert got.moments == {}
    assert drops(caplog) == ["reflect drop list=moment reason=unattributed"]


@pytest.mark.parametrize(
    "text",
    ["Argued that tea is soup", "lied about owning a boat, as a bit", "agreed to feud"],
)
def test_a_moment_opening_with_a_past_tense_verb_is_kept(text):
    assert with_moments(moment(text)).moments_dropped == 0


def moment_in_room(text, *room):
    said = {"alice": [BIT]}
    reply = moments_reply(moment(text))
    return revising.remember(reply, [person()], said, [], set(room))


@pytest.mark.parametrize("nick", ["banked", "Alice", "puzzled"])
def test_a_moment_whose_first_word_is_a_room_nick_is_unattributed(nick, caplog):
    caplog.set_level("INFO", logger="brain.reflect")
    text = f"{nick} insisted soup is a drink"

    got = moment_in_room(text, "alice", nick.lower())

    assert got.moments == {}
    assert drops(caplog) == ["reflect drop list=moment reason=unattributed"]


@pytest.mark.parametrize("text", ["argued with BOB about kites", "blamed bob's cat"])
def test_a_moment_naming_someone_else_in_the_room_is_dropped(text, caplog):
    caplog.set_level("INFO", logger="brain.reflect")

    got = moment_in_room(text, "alice", "bob")

    assert got.moments == {}
    assert drops(caplog) == ["reflect drop list=moment reason=nick"]


@pytest.mark.parametrize(
    "text", ["told camosur that alice owns every kite", "argued about bobsleds"]
)
def test_a_moment_may_name_its_person_and_camosur(text):
    got = moment_in_room(text, "alice", "bob")

    assert [m.text for m in got.moments["alice"]] == [text]


def split_night(app, feed, bedrock, store, memory_reply):
    store.put_notes(
        "alice",
        {
            "life": [],
            "style": [],
            "moments": [stored_moment("told a pun", "2026-11-02")],
        },
    )
    stored_fact(store, "lives alone")
    feed.line(ALICE, SHARE, ago=300)
    feed.line(OWN, TOLD, ago=200, own=True)
    bedrock.texts = [
        json.dumps(entry(life=["nephew starts violin lessons"])),
        memory_reply,
    ]
    run(app)
    return [c for c in bedrock.calls if c["modelId"] == "model.r"]


def test_the_notes_call_sees_no_own_lines_facts_or_moments(app, feed, bedrock, store):
    notes, memory = split_night(app, feed, bedrock, store, "{}")

    system, messages = prompts.prompt(
        [person()],
        [{"kind": "say", "source": ALICE, "text": SHARE}],
        TODAY.isoformat(),
        "camosur",
    )
    assert notes["system"][0]["text"] == system
    assert notes["messages"][0]["content"][0]["text"] == messages[0]["content"]
    assert "moment" not in system + messages[0]["content"]
    assert '"self"' not in system


def test_the_memory_call_has_its_own_prompt_with_the_whole_night(
    app, feed, bedrock, store
):
    notes, memory = split_night(app, feed, bedrock, store, "{}")

    assert memory["system"][0]["text"] != notes["system"][0]["text"]
    content = memory["messages"][0]["content"][0]["text"]
    assert f"<alice> {SHARE}\n<camosur> {TOLD}" in content
    assert "1. about: lives alone" in content
    assert "- alice\n  moment 1: told a pun" in content


@pytest.mark.parametrize(
    ("memory_reply", "logged_as"),
    [
        ("sorry, no", "memory parse=error"),
        ('{"self": [', "memory parse=error"),
        (RuntimeError("boom"), "memory error=RuntimeError"),
    ],
)
def test_a_failed_memory_call_leaves_the_notes_written_and_the_pk_marked(
    app, feed, bedrock, store, caplog, memory_reply, logged_as
):
    split_night(app, feed, bedrock, store, memory_reply)

    assert [n["text"] for n in store.notes("alice")["life"]] == [
        "nephew starts violin lessons"
    ]
    assert [f.text for f in store.facts()] == ["lives alone"]
    assert "reflected" in store.pk_state(PK)
    assert f"reflect pk={PK} {logged_as}" in logged(caplog)


def test_a_failed_notes_parse_makes_no_memory_call(app, feed, bedrock, store):
    feed.line(ALICE, SHARE, ago=300)
    feed.line(OWN, TOLD, ago=200, own=True)
    bedrock.text = "sorry, no"

    run(app)

    assert len(bedrock.calls) == 1
    assert "reflected" not in store.pk_state(PK)


def test_a_night_without_own_lines_makes_no_memory_call(app, feed, bedrock):
    feed.line(ALICE, "hello there")

    run(app)

    assert len(bedrock.calls) == 1


def test_a_night_of_own_lines_alone_makes_only_the_memory_call(app, feed, bedrock):
    feed.line(OWN, TOLD, own=True)

    run(app)

    (call,) = bedrock.calls
    assert call["system"][0]["text"] == context.named(prompts.MEMORY_PROMPT, "camosur")


def test_the_memory_prompt_holds_no_example_moment_to_copy():
    from camosur.brain.reflect import prompts

    assert "soup" not in prompts.MEMORY_PROMPT.casefold()
