import logging
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from camosur.brain.chat.schedule import Week
from camosur.brain.persona import Persona
from camosur.brain.store import Store
from camosur.brain.tests.schedule_support import WEEK_ITEM
from camosur.brain.weather import WEATHER
from camosur.shared.sqlite import Db

PERSONA_PATH = Path(__file__).parents[1] / "persona.example.toml"


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def info_logs(caplog):
    caplog.set_level(logging.INFO)


@pytest.fixture(autouse=True)
def reset_weather_help_limits():
    WEATHER.reset()
    yield
    WEATHER.reset()


def logged(caplog) -> str:
    """The captured messages, one per line, without level or logger."""
    return "".join(f"{message}\n" for message in caplog.messages)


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
    return Persona.load(PERSONA_PATH)


@pytest.fixture
def week():
    return Week.from_item(WEEK_ITEM, ZoneInfo("America/Los_Angeles"))
