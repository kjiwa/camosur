import pytest

from relay.store import Store
from shared.keys import chan_pk, iso, net_pk
from shared.sqlite import Db


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def db():
    return Db()


@pytest.fixture
def store(db, clock):
    return Store(db, clock)


def test_iso_sorts_as_time():
    assert iso(1_800_000_000.5) == "2027-01-15T08:00:00.500Z"
    assert iso(1_800_000_000.5) < iso(1_800_000_001.0)


def test_put_event_key_order_and_ttl(store, db, clock):
    store.put_event("CHAN#a", clock.now, 2, {"kind": "say", "text": "second"})
    store.put_event("CHAN#a", clock.now, 1, {"kind": "say", "text": "first"})
    items = db.prefixed("CHAN#a", "EV#")
    assert [i["text"] for i in items] == ["first", "second"]
    assert int(items[0]["expires"]) == int(clock.now) + 30 * 86400


def test_put_members_round_trip(store, db):
    store.put_members("CHAN#efnet##a", {"bob": "bob!u@h"})
    item = db.get("CHAN#efnet##a", "MEMBERS")
    assert item["members"] == {"bob": "bob!u@h"}


def test_joined_channels_filters_on_flag(store, db):
    db.put(
        chan_pk("efnet", "#on"),
        "META",
        {"network": "efnet", "name": "#on", "joined": True},
    )
    db.put(
        chan_pk("efnet", "#off"),
        "META",
        {"network": "efnet", "name": "#off", "joined": False},
    )
    db.put(
        chan_pk("efnet", "#unset"),
        "META",
        {"network": "efnet", "name": "#unset"},
    )
    assert store.joined_channels("efnet") == ["#on"]


def test_put_ctcp_stores_under_network_and_ttl(store, db, clock):
    store.put_ctcp("tilde", clock.now, 1, {"command": "VERSION", "source": "a!b@c"})
    items = db.prefixed(net_pk("tilde"), "CTCP#")
    assert len(items) == 1
    assert items[0]["command"] == "VERSION"
    assert int(items[0]["expires"]) == int(clock.now) + 30 * 86400


def test_due_outbox_excludes_future_items(store, db, clock):
    past = f"{iso(clock.now - 5)}#a"
    future = f"{iso(clock.now + 5)}#b"
    now = f"{iso(clock.now)}#c"
    for sk in (past, future, now):
        db.put("OUTBOX", sk, {"target": "#a", "text": "x"})
    assert [i["sk"] for i in store.due_outbox()] == [past, now]


def test_claim_succeeds_once(store, db, clock):
    sk = f"{iso(clock.now)}#a"
    db.put("OUTBOX", sk, {"target": "#a", "text": "x"})
    item = store.due_outbox()[0]
    assert store.claim(item)
    assert not store.claim(item)
    assert store.due_outbox() == []


def test_due_outbox_filters_by_network(store, db, clock):
    db.put(
        "OUTBOX",
        f"{iso(clock.now - 2)}#a",
        {"network": "efnet", "target": "#a", "text": "1"},
    )
    db.put(
        "OUTBOX",
        f"{iso(clock.now - 1)}#b",
        {"network": "tilde", "target": "#b", "text": "2"},
    )
    assert [i["text"] for i in store.due_outbox("efnet")] == ["1"]
    assert [i["text"] for i in store.due_outbox("tilde")] == ["2"]


def test_put_nick_stores_under_network(store, db):
    store.put_nick("efnet", "Guest123")
    assert db.get(net_pk("efnet"), "NICK")["nick"] == "Guest123"
