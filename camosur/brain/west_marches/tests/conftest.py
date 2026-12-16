import logging
from zoneinfo import ZoneInfo

import pytest

from camosur.brain import llm
from camosur.brain.app import EXAMPLE_PERSONA, App
from camosur.brain.chat.schedule import Week
from camosur.brain.config import Route
from camosur.brain.persona import Persona
from camosur.brain.store import Store
from camosur.brain.testing import (
    APP_CONFIG,
    PK,
    WEEK_ITEM,
    Clock,
    FakeBedrock,
    Feed,
    StubRng,
    put_state,
    stubbed_model,
)
from camosur.shared.sqlite import Db

HERE_STATE = {
    "here": True,
    "until": "2026-11-20T21:00:00",
    "window_end": "2026-11-20T23:45:00",
}


@pytest.fixture(autouse=True)
def info_logs(caplog):
    caplog.set_level(logging.INFO)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def db():
    return Db()


@pytest.fixture
def store(db, clock):
    return Store(db, clock)


@pytest.fixture(scope="session")
def persona():
    return Persona.load(EXAMPLE_PERSONA)


@pytest.fixture
def week():
    return Week.from_item(WEEK_ITEM, ZoneInfo("America/Los_Angeles"))


@pytest.fixture
def bedrock():
    fake = FakeBedrock()
    with stubbed_model(fake):
        yield fake


@pytest.fixture
def app(store, persona, db):
    db.put(
        PK,
        "META",
        {"network": "efnet", "name": "#lobby", "joined": True, "chattiness": 3},
    )
    db.put("MASK", "alice#1", {"handle": "alice", "mask": "*!*alice@203.0.113.5"})
    db.put("SELF", "SCHEDULE", {**WEEK_ITEM})
    return App(APP_CONFIG, persona, store, StubRng())


@pytest.fixture
def here(store):
    put_state(store, HERE_STATE)


@pytest.fixture
def feed(db, clock):
    return Feed(db, clock)


@pytest.fixture
def west_marches_app(app, db, monkeypatch):
    """`app` with a route for the game master and bob's mask."""
    monkeypatch.setattr(llm, "_model", None)
    route = Route("model.a", True, 400, 1.0, 4.0)
    app.config = app.config.__class__(
        **{
            **app.config.__dict__,
            "routes": {**app.config.routes, "west_marches": route},
        }
    )
    db.put("MASK", "bob#1", {"handle": "bob", "mask": "*!*bob@198.51.100.7"})
    return app
