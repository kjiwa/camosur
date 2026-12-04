from datetime import datetime
from zoneinfo import ZoneInfo

from brain.commands import run
from brain.config import Budget, Config, NetworkConfig, Route
from shared.keys import SCHEDULE_KEY

CONFIG = Config(
    timezone="America/Los_Angeles",
    bedrock_region="us-west-2",
    owner_handle="erin",
    networks={
        "efnet": NetworkConfig("efnet", ("camosur",), ("*!*erin@2001:db8:754:3c??:*",))
    },
    routes={
        "banter": Route("model.a", True, 300, 1.0, 4.0),
        "west_marches": Route("model.b", True, 300, 1.0, 4.0),
        "reflection": Route("model.c", False, 4000, 1.0, 4.0),
    },
    budget=Budget(
        usd_per_day=1.0, usd_per_month=20.0, soft_ratio=0.8, lines_per_hour=30
    ),
)


SCHEDULE = {
    "week": {
        **dict.fromkeys(
            ("mon", "tue", "wed", "thu", "fri"), ["09:00-12:00", "19:00-23:00"]
        ),
        **dict.fromkeys(("sat", "sun"), ["10:00-14:00"]),
    },
    "extra": [],
}


LOCAL = datetime(2026, 11, 20, 20, tzinfo=ZoneInfo("America/Los_Angeles"))


def ask(store, text, local=LOCAL, config=CONFIG, sender=None):
    """The reply lines; the store holds `SCHEDULE` unless a test stored its own."""
    if not store.db.get(*SCHEDULE_KEY):
        store.db.put(*SCHEDULE_KEY, SCHEDULE)
    return run(store, config, local, text, sender).lines


def add_person(store, handle="bob", mask="*!~bob@198.51.100.7"):
    assert ask(store, f"person add {handle} {mask}") == [f"added {handle} with mask 1"]


def seen_at(day, hour, minute):
    return int(
        datetime(2026, 11, day, hour, minute, tzinfo=ZoneInfo("America/Los_Angeles"))
        .astimezone(ZoneInfo("UTC"))
        .timestamp()
    )
