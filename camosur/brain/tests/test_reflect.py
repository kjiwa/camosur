import json
import random
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from camosur.brain import context, llm
from camosur.brain.app import App
from camosur.brain.chat.activity import CHAT
from camosur.brain.config import Budget, Config, NetworkConfig, Route
from camosur.brain.reflect import job, model, prompts, write
from camosur.brain.reflect import revise as revising
from camosur.brain.tests.conftest import logged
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

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        guarding = kwargs["modelId"] == "model.g"
        if self.during and not guarding:
            self.during()
        return {
            "output": {
                "message": {
                    "content": [{"text": self.verdict if guarding else self.text}]
                }
            },
            "stopReason": "end_turn",
            "usage": {"inputTokens": 1000, "outputTokens": 100},
        }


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

    def line(self, source, text, ago=600, pk=PK, own=False):
        self.seq += 1
        self.db.put(
            pk,
            event_sk(self.clock.now - ago, self.seq),
            {
                "kind": "say",
                "source": source,
                "text": text,
                **({"self": True} if own else {}),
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
    feed.line("camosur!~c@h", "talking to myself", own=True)
    feed.line(ALICE, "!dnd character new Aldric Fighter Human")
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
    assert store.notes("alice") == {"life": [], "style": []}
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

    assert store.notes("alice") == {"life": [], "style": [merged]}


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
    feed.line(ALICE, "!dnd roll stealth")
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


def test_reflect_loads_active_nick_and_ignores_runtime_fallback_own_lines(
    app, feed, bedrock, store
):
    from camosur.shared.keys import NICK_SK, net_pk

    store.db.put(net_pk("efnet"), NICK_SK, {"nick": "Guest123"})
    feed.line("Guest123!~bot@example.invalid", "just me talking", ago=100)
    feed.line(ALICE, SHARE, ago=50)
    bedrock.text = json.dumps({"people": []})

    run(app)

    system = bedrock.calls[0]["system"][0]["text"]
    prompt_text = bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert "for Guest123," in system
    assert "Guest123" not in prompt_text
    assert "<alice>" in prompt_text
