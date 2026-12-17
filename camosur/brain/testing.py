"""Test doubles and builders for tests of camosur and of plugins written against it.

Imports neither pytest nor botocore: a plugin's test suite takes the helpers from here and
wraps the ones it needs as fixtures."""

import random
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from camosur.brain import llm
from camosur.brain.commands import run
from camosur.brain.config import Budget, Config, NetworkConfig, Route
from camosur.brain.turn.serve import serve_batch
from camosur.shared.keys import OUTBOX, SCHEDULE_KEY, chan_pk, event_sk

PK = chan_pk("efnet", "#lobby")
ALICE = "alice!~alice@203.0.113.5"
BOB = "bob!~bob@198.51.100.7"
FRIDAY_8PM = datetime(2026, 11, 20, 20, tzinfo=ZoneInfo("America/Los_Angeles"))

# The configuration the brain's turn tests run under: guard and game routes beside banter.
APP_CONFIG = Config(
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
    },
    budget=Budget(
        usd_per_day=1.0, usd_per_month=20.0, soft_ratio=0.8, lines_per_hour=30
    ),
)

# The configuration the command tests run under.
CONFIG = Config(
    timezone="America/Los_Angeles",
    owner_handle="erin",
    networks={
        "efnet": NetworkConfig("efnet", ("camosur",), ("*!*erin@2001:db8:754:3c??:*",))
    },
    routes={
        "banter": Route("model.a", True, 300, 1.0, 4.0),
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

# The weekly windows the presence and turn tests run on.
WEEK_ITEM = {
    "week": {
        **dict.fromkeys(
            ("mon", "tue", "wed", "thu", "fri"),
            ["07:30-08:15", "12:10-13:00", "19:30-23:45"],
        ),
        **dict.fromkeys(("sat", "sun"), ["10:00-13:00", "21:00-01:30"]),
    },
    "extra": [],
}

LOCAL = datetime(2026, 11, 20, 20, tzinfo=ZoneInfo("America/Los_Angeles"))

RUNTIME_FIELDS = (
    "served",
    "reflected_night",
    "lately_night",
    "claim_hash",
    "owner_handle",
)
BUDGET_FIELDS = ("hard_until", "signed_off")
PRESENCE_FIELDS = ("here", "until", "window_end", "rested_until", "since")
PK_MAP_FIELDS = (
    "answered",
    "opened",
    "caught_up",
    "signoff_pending",
    "rhythm",
    "reflected",
)


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def logged(caplog) -> str:
    """The captured messages, one per line, without level or logger."""
    return "".join(f"{message}\n" for message in caplog.messages)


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
        self.stop_text = "talk"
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


@contextmanager
def stubbed_model(target=None) -> Iterator:
    """Makes `target`, a Converse client or a chat model, the model for the block."""
    before = llm._model
    llm.use(target)
    try:
        yield target
    finally:
        llm._model = before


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


def outbox(db):
    return db.between(OUTBOX)


def put_state(store, state: dict, network: str = "efnet") -> None:
    runtime = {k: state[k] for k in RUNTIME_FIELDS if k in state}
    budget = {k: state[k] for k in BUDGET_FIELDS if k in state}
    presence = {k: state[k] for k in PRESENCE_FIELDS if k in state}
    if runtime:
        store.update_runtime(runtime)
    if budget:
        store.update_budget_state(budget)
    if presence:
        store.update_presence(network, presence)
    for field in PK_MAP_FIELDS:
        for pk, val in (state.get(field) or {}).items():
            store.update_pk_state(pk, {field: val})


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
