from types import SimpleNamespace

from camosur.brain.feed import FLOOR_SECONDS, Feed
from camosur.brain.rhythm import PRIOR
from camosur.brain.store import LockBusy, Store
from camosur.brain.tests.conftest import Clock
from camosur.shared.keys import event_sk
from camosur.shared.sqlite import Db

NOW = 1_800_000_000.0
A = "CHAN#efnet##a"
B = "CHAN#efnet##b"


class Served:
    def __init__(self, busy=(), broken=()):
        self.calls: list[tuple[str, list[str]]] = []
        self.busy = set(busy)
        self.broken = set(broken)

    def __call__(self, app, pk, events):
        if pk in self.busy:
            self.busy.discard(pk)
            raise LockBusy
        if pk in self.broken:
            raise RuntimeError("boom")
        self.calls.append((pk, [e["sk"] for e in events]))


def setup(**kwargs):
    clock = Clock(NOW)
    db = Db()
    app = SimpleNamespace(store=Store(db, clock))
    served = Served(**kwargs)
    return app, db, clock, served


def put(db, pk, offset, seq, **fields):
    sk = event_sk(NOW + offset, seq)
    db.put(pk, sk, {"source": "x!y@z", "kind": "say", "text": "hi", **fields})
    return sk


def test_serves_each_new_event_once_in_sk_order_across_pks():
    app, db, _, served = setup()
    a1 = put(db, A, -300, 1)
    b1 = put(db, B, -200, 2)
    a2 = put(db, A, -100, 3)
    feed = Feed(app, db, served)
    feed.poll()
    feed.poll()
    assert served.calls == [(A, [a1, a2]), (B, [b1])]


def test_a_new_feed_resumes_from_the_served_cursor():
    app, db, _, served = setup()
    put(db, A, -300, 1)
    Feed(app, db, served).poll()
    a2 = put(db, A, -100, 2)
    Feed(app, db, served).poll()
    assert served.calls[-1] == (A, [a2])
    assert len(served.calls) == 2


def test_skips_events_older_than_an_hour():
    app, db, _, served = setup()
    put(db, A, -FLOOR_SECONDS - 60, 1)
    fresh = put(db, A, -60, 2)
    Feed(app, db, served).poll()
    assert served.calls == [(A, [fresh])]


def test_a_busy_pk_is_retried_without_serving_the_others_again():
    app, db, _, served = setup(busy=[A])
    a1 = put(db, A, -300, 1)
    b1 = put(db, B, -200, 2)
    feed = Feed(app, db, served)
    feed.poll()
    assert served.calls == [(B, [b1])]
    a2 = put(db, A, -100, 3)
    feed.poll()
    assert served.calls == [(B, [b1]), (A, [a1, a2])]


def test_a_failing_batch_is_dropped_and_the_rest_are_served(caplog):
    app, db, _, served = setup(broken=[A])
    put(db, A, -30, 1)
    b1 = put(db, B, -20, 2)
    feed = Feed(app, db, served)
    feed.poll()
    feed.poll()
    assert served.calls == [(B, [b1])]
    assert "RuntimeError" in caplog.text


def test_ignores_ctcp_and_non_conversation_items():
    app, db, _, served = setup()
    put(db, "CTCP", -30, 1, kind="CTCP")
    db.put(A, "MEMBERS", {})
    a = put(db, A, -100, 2)
    Feed(app, db, served).poll()
    assert served.calls == [(A, [a])]


def test_own_lines_reach_serve_as_the_stream_delivered_them():
    app, db, _, served = setup()
    own = put(db, A, -10, 1, **{"self": True})
    Feed(app, db, served).poll()
    assert served.calls == [(A, [own])]


def settled(feed, clock, seconds):
    clock.now = NOW + seconds
    feed.poll()


def test_a_channel_line_is_held_until_quiet_for_settle():
    app, db, clock, served = setup()
    a1 = put(db, A, 0, 1)
    feed = Feed(app, db, served)
    feed.poll()
    assert served.calls == []
    settled(feed, clock, PRIOR.settle - 1)
    assert served.calls == []
    settled(feed, clock, PRIOR.settle)
    assert served.calls == [(A, [a1])]


def test_a_continuing_burst_is_served_as_one_batch_once_quiet():
    app, db, clock, served = setup()
    a1 = put(db, A, 0, 1)
    feed = Feed(app, db, served)
    feed.poll()
    a2 = put(db, A, 15, 2)
    settled(feed, clock, 25)
    assert served.calls == []
    a3 = put(db, A, 30, 3)
    settled(feed, clock, 40)
    assert served.calls == []
    settled(feed, clock, 30 + PRIOR.settle)
    assert served.calls == [(A, [a1, a2, a3])]


def test_settle_cap_serves_a_burst_that_never_goes_quiet():
    app, db, clock, served = setup()
    first = put(db, A, 0, 1)
    feed = Feed(app, db, served)
    feed.poll()
    last = put(db, A, PRIOR.settle_cap - 5, 2)
    settled(feed, clock, PRIOR.settle_cap - 1)
    assert served.calls == []
    settled(feed, clock, PRIOR.settle_cap)
    assert served.calls == [(A, [first, last])]


def test_a_private_chat_is_never_held():
    app, db, _, served = setup()
    dm = put(db, "PRIV#efnet#nick", 0, 1)
    Feed(app, db, served).poll()
    assert served.calls == [("PRIV#efnet#nick", [dm])]


def test_a_batch_with_no_human_line_is_served():
    app, db, _, served = setup()
    join = put(db, A, 0, 1, kind="JOIN")
    Feed(app, db, served).poll()
    assert served.calls == [(A, [join])]


def test_own_lines_do_not_extend_the_hold():
    app, db, clock, served = setup()
    heard = put(db, A, 0, 1)
    feed = Feed(app, db, served)
    own = put(db, A, PRIOR.settle - 5, 2, **{"self": True})
    settled(feed, clock, PRIOR.settle)
    assert served.calls == [(A, [heard, own])]


def test_a_batch_of_only_own_lines_is_served():
    app, db, _, served = setup()
    own = put(db, A, 0, 1, **{"self": True})
    Feed(app, db, served).poll()
    assert served.calls == [(A, [own])]


def test_the_rooms_stored_rhythm_replaces_the_prior():
    app, db, clock, served = setup()
    rhythm = PRIOR._replace(settle=5, settle_cap=8)
    app.store.update_pk_state(A, {"rhythm": rhythm._asdict()})
    a1 = put(db, A, 0, 1)
    feed = Feed(app, db, served)
    settled(feed, clock, 4)
    assert served.calls == []
    settled(feed, clock, 5)
    assert served.calls == [(A, [a1])]
    assert PRIOR.settle > 5


def test_a_held_batch_does_not_hold_other_channels():
    app, db, _, served = setup()
    put(db, A, 0, 1)
    b1 = put(db, B, -300, 2)
    Feed(app, db, served).poll()
    assert served.calls == [(B, [b1])]


def test_command_only_batches_bypass_mid_burst_while_mixed_and_chat_wait():
    app, db, clock, served = setup()
    slap = put(db, A, 0, 1, text="!slap bob")
    dnd = put(db, A, 0, 2, text="!dnd help")
    feed = Feed(app, db, served)
    feed.poll()
    assert served.calls == [(A, [slap, dnd])]

    mixed_slap = put(db, B, 0, 3, text="!slap bob")
    chat = put(db, B, 1, 4, text="and another thing")
    feed.poll()
    assert served.calls == [(A, [slap, dnd])]
    settled(feed, clock, 1 + PRIOR.settle)
    assert served.calls == [(A, [slap, dnd]), (B, [mixed_slap, chat])]
