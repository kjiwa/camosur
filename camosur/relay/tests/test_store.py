import pytest

from camosur.irc import CLOSED
from camosur.relay.store import Store
from camosur.shared.keys import chan_pk, iso, net_pk
from camosur.shared.sqlite import Db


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


def test_put_event_key_order(store, db, clock):
    store.put_event("CHAN#a", clock.now, 2, {"kind": "say", "text": "second"})
    store.put_event("CHAN#a", clock.now, 1, {"kind": "say", "text": "first"})
    items = db.prefixed("CHAN#a", "EV#")
    assert [i["text"] for i in items] == ["first", "second"]


@pytest.mark.parametrize("kind", ["say", "act"])
def test_a_line_said_in_a_channel_is_kept(store, db, clock, kind):
    store.put_event("CHAN#a", clock.now, 1, {"kind": kind, "text": "hi"})
    assert db.purge_expired(clock.now + 60 * 86400) == 0


@pytest.mark.parametrize(
    "pk, kind",
    [
        ("CHAN#a", "JOIN"),
        ("CHAN#a", "PART"),
        ("CHAN#a", "QUIT"),
        ("CHAN#a", "NICK"),
        ("CHAN#a", "notice"),
        ("PRIV#a", "say"),
        ("PRIV#a", "act"),
    ],
)
def test_every_other_event_expires_after_30_days(store, db, clock, pk, kind):
    store.put_event(pk, clock.now, 1, {"kind": kind})
    [item] = db.prefixed(pk, "EV#")
    assert int(item["expires"]) == int(clock.now) + 30 * 86400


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


def link(db):
    return db.get(net_pk("efnet"), "LINK")


def test_put_link_up_and_down_record_state_and_time(store, db, clock):
    store.put_link("efnet", False, "Closing Link: x (G-lined: test reason)", clock.now)
    assert link(db)["connected"] is False
    assert link(db)["error"] == "Closing Link: x (G-lined: test reason)"
    assert link(db)["since"] == iso(clock.now)
    store.put_link("efnet", True, "", clock.now + 5)
    assert link(db)["connected"] is True
    assert link(db)["error"] == ""
    assert link(db)["since"] == iso(clock.now + 5)


def test_a_silent_close_keeps_the_stored_reason_and_time(store, db, clock):
    store.put_link("efnet", False, "Closing Link: x (G-lined: test reason)", clock.now)
    store.put_link("efnet", False, CLOSED, clock.now + 60)
    assert link(db)["error"] == "Closing Link: x (G-lined: test reason)"
    assert link(db)["since"] == iso(clock.now)


def test_a_silent_close_after_an_up_row_is_recorded(store, db, clock):
    store.put_link("efnet", True, "", clock.now)
    store.put_link("efnet", False, CLOSED, clock.now + 60)
    assert link(db)["error"] == CLOSED
    assert link(db)["since"] == iso(clock.now + 60)


def test_a_new_reason_replaces_the_stored_one(store, db, clock):
    store.put_link("efnet", False, "first", clock.now)
    store.put_link("efnet", False, "OSError", clock.now + 60)
    assert link(db)["error"] == "OSError"


def test_put_waiting_stores_the_channels_under_the_network(store, db):
    store.put_waiting("efnet", ["##ada|"])
    assert db.get(net_pk("efnet"), "WAITING")["channels"] == ["##ada|"]
    store.put_waiting("efnet", [])
    assert db.get(net_pk("efnet"), "WAITING")["channels"] == []
