import logging
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from camosur.brain.chat.schedule import Week
from camosur.brain.persona import Persona
from camosur.brain.store import Store
from camosur.brain.testing import WEEK_ITEM, Clock
from camosur.brain.weather import WEATHER
from camosur.shared.sqlite import Db

PERSONA_PATH = Path(__file__).parents[1] / "persona.example.toml"


@pytest.fixture(autouse=True)
def info_logs(caplog):
    caplog.set_level(logging.INFO)


@pytest.fixture(autouse=True)
def reset_weather_help_limits():
    WEATHER.reset()
    yield
    WEATHER.reset()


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
