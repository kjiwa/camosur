import json
import random
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from camosur.brain import biography, llm
from camosur.brain.app import App
from camosur.brain.config import Budget, Config, NetworkConfig, Route
from camosur.brain.reflect import job, lately
from camosur.brain.testing import logged
from camosur.shared.keys import event_sk

PK = "CHAN#efnet##room"
CONFIG = Config(
    timezone="America/Los_Angeles",
    owner_handle="grace",
    networks={"efnet": NetworkConfig("efnet", ("camosur",), ())},
    routes={
        "banter": Route("model.a", True, 300, 1.0, 4.0),
        "guard": Route("model.g", False, 5, 0.1, 0.4),
        "reflection": Route("model.r", False, 4000, 1.0, 4.0),
    },
    budget=Budget(
        usd_per_day=1.0, usd_per_month=20.0, soft_ratio=0.8, lines_per_hour=30
    ),
)
MORNING = datetime(2026, 11, 20, 4, 30, tzinfo=ZoneInfo("America/Los_Angeles"))
PAINTED = "repainted the shed door a bad green"


class Model:
    def __init__(self):
        self.calls = []
        self.lately = [PAINTED]
        self.text = None
        self.error = None
        self.during = None

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        imagining = "lately" in kwargs["system"][0]["text"].split("\n")[-1]
        if imagining and self.error:
            raise self.error
        if imagining and self.during:
            self.during()
        reply = json.dumps({"lately": self.lately}) if imagining else "{}"
        return {
            "output": {"message": {"content": [{"text": self.text or reply}]}},
            "stopReason": "end_turn",
            "usage": {"inputTokens": 1000, "outputTokens": 100},
        }


@pytest.fixture
def clock(clock):
    clock.now = MORNING.timestamp()
    return clock


@pytest.fixture
def model(monkeypatch):
    fake = Model()
    monkeypatch.setattr(llm, "_model", llm.ConverseChatModel(fake))
    return fake


@pytest.fixture
def app(store, persona, db):
    db.put(PK, "META", {"network": "efnet", "name": "#room", "joined": True})
    return App(CONFIG, persona, store, random.Random(0))


def stored(store, text, kind="about"):
    source = "said" if kind == "about" else "lived"
    told = ("efnet##room",) if source == "said" else ()
    kept = (biography.Proposal(kind, text, source, told=told),)
    store.admit_facts(biography.Admission(kept, (), 0), "2026-11-18")


def test_a_night_keeps_an_imagined_fact_as_lived_and_lately(app, model, store, caplog):
    job.reflect(app)

    assert store.facts() == [
        biography.Fact(1, "lately", PAINTED, "2026-11-20", (), "lived")
    ]
    assert "lately kept=1" in logged(caplog)


def test_the_prompt_has_the_persona_the_date_and_the_stored_facts(
    app, model, store, persona
):
    stored(store, "has a cousin")

    job.reflect(app)

    (call,) = model.calls
    assert call["modelId"] == "model.r"
    assert persona.name in call["system"][0]["text"]
    content = call["messages"][0]["content"][0]["text"]
    assert "Today is Friday, 2026-11-20." in content
    assert persona.background in content
    assert all(interest in content for interest in persona.interests)
    assert "- about, 2026-11-18: has a cousin" in content


def test_one_call_a_night_however_many_channels(app, model, db, clock):
    db.put(
        "CHAN#efnet##other",
        "META",
        {"network": "efnet", "name": "#other", "joined": True},
    )
    for seq, pk in enumerate((PK, "CHAN#efnet##other")):
        db.put(
            pk,
            event_sk(clock.now - 600, seq),
            {"kind": "say", "source": "ada!~ada@203.0.113.5", "text": "morning"},
        )

    job.reflect(app)

    imagining = [c for c in model.calls if "Today is Friday" in json.dumps(c)]
    assert len(imagining) == 1


def test_a_retry_of_the_same_night_adds_nothing(app, model, store, clock):
    job.reflect(app)
    model.lately = ["lost an argument with a printer"]
    clock.now += 3600
    job.reflect(app)

    assert [f.text for f in store.facts()] == [PAINTED]
    assert len(model.calls) == 1


def test_the_next_night_imagines_again(app, model, store, clock):
    job.reflect(app)
    model.lately = ["lost an argument with a printer"]
    clock.now += timedelta(days=1).total_seconds()
    job.reflect(app)

    assert [f.text for f in store.facts()] == [
        PAINTED,
        "lost an argument with a printer",
    ]


def test_a_night_with_nothing_is_still_done(app, model, store, caplog):
    model.lately = []

    job.reflect(app)
    job.reflect(app)

    assert store.facts() == []
    assert len(model.calls) == 1
    assert "lately kept=0" in logged(caplog)


def test_at_most_two_are_kept(app, model, store, caplog):
    model.lately = [PAINTED, "found a good radio valve", "burned the rice"]

    job.reflect(app)

    assert len(store.facts()) == 2
    assert "reflect drop list=fact reason=cap" in logged(caplog)


@pytest.mark.parametrize(
    ("item", "reason"),
    [
        (7, "invalid"),
        ("", "length"),
        ("call 555-123-4567", "identifier"),
        ("lent bob a ladder", "nick"),
    ],
)
def test_imagined_facts_are_screened(app, model, store, caplog, item, reason):
    store.db.put(PK, "MEMBERS", {"members": {"bob": ""}})
    model.lately = [item]

    job.reflect(app)

    assert store.facts() == []
    assert f"reflect drop list=fact reason={reason}" in logged(caplog)


def test_a_fact_deleted_during_the_call_stays_deleted(app, model, store):
    stored(store, PAINTED, kind="lately")
    model.during = lambda: store.delete_fact(1)

    job.reflect(app)

    assert store.facts() == []


def test_a_failed_call_does_not_fail_the_night_or_undo_reflection(
    app, model, store, db, clock, caplog
):
    db.put(
        PK,
        event_sk(clock.now - 600, 1),
        {"kind": "say", "source": "ada!~ada@203.0.113.5", "text": "morning"},
    )
    model.error = RuntimeError("secret text")

    job.reflect(app)

    assert "reflected" in store.pk_state(PK)
    out = logged(caplog)
    assert "lately error=" in out
    assert "secret text" not in out
    assert "lately_night" not in store.runtime()


def test_a_failed_write_is_rolled_back_whole(app, model, store, monkeypatch):
    def boom(fields, remove=()):
        raise RuntimeError("write failed")

    monkeypatch.setattr(store, "update_runtime", boom)

    job.reflect(app)

    assert store.facts() == []


def test_lately_runs_when_a_channel_failed(app, model, store, monkeypatch):
    def failing(app_, pk):
        raise ValueError

    monkeypatch.setattr(job, "reflect_pk", failing)

    with pytest.raises(ValueError):
        job.reflect(app)

    assert [f.text for f in store.facts()] == [PAINTED]


def test_unusable_json_leaves_the_night_for_another_try(app, model, store, caplog):
    model.text = "sorry, no"

    job.reflect(app)

    assert "lately parse=error" in logged(caplog)
    assert "lately_night" not in store.runtime()


def test_a_hard_budget_skips_the_call(app, model, store, caplog):
    store.update_budget_state({"hard_until": "2026-11-21"})

    job.reflect(app)

    assert model.calls == []
    assert "lately skipped=budget" in logged(caplog)


def test_offline_skips_the_call(app, model, monkeypatch, caplog):
    monkeypatch.setattr(type(CONFIG), "offline", property(lambda self: True))

    lately.imagine(app)

    assert model.calls == []
    assert "lately skipped=offline" in logged(caplog)
