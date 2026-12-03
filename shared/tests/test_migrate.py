from shared.keys import (
    BUDGET_KEY,
    CHANNEL,
    CTCP,
    RUNTIME_KEY,
    SELF,
    STATE_KEY,
    chan_pk,
    net_pk,
    person_pk,
    priv_pk,
    seen_sk,
)
from shared.migrate import MigrationReport, migrate
from shared.sqlite import Db


def _seed_legacy(db: Db) -> None:
    chan = chan_pk("efnet", "#lobby")
    dm = priv_pk("efnet", "alice")
    db.put(
        *STATE_KEY,
        {
            "served": "EV#2026-11-26T00:00:00.000Z#000001",
            "reflected_night": "2026-11-25",
            "claim_hash": "abc123",
            "owner_handle": "erin",
            "hard_until": "2026-11-27",
            "signed_off": "2026-11-26",
            "here": True,
            "until": "2026-11-26T23:00:00",
            "window_end": "2026-11-26T23:30:00",
            "since": "2026-11-26T20:00:00",
            "owner_masks": {"efnet": ["*!*erin@example.com"]},
            "owner_accounts": {"tilde": ["erin"]},
            "answered": {chan: "EV#1", dm: "EV#2"},
            "opened": {chan: "2026-11-26T20:00:00"},
            "caught_up": {chan: "2026-11-26T20:00:00"},
            "signoff_pending": {chan: True},
            "rhythm": {
                chan: {
                    "settle": 20,
                    "settle_cap": 45,
                    "thread": 840,
                    "thread_lines": 14,
                }
            },
            "reflected": {chan: "EV#0"},
            "pages": {"alice": ["line 1", "line 2"]},
        },
    )
    db.put(
        CHANNEL,
        "efnet##Lobby",
        {
            "network": "efnet",
            "name": "#Lobby",
            "joined": True,
            "chattiness": 4,
            "campaign": "west",
        },
    )
    db.put(SELF, f"LOCK#{chan}", {"holder": "h1", "lock_until": 9999999999})
    db.put(
        CTCP,
        "EV#2026-11-26T01:00:00.000Z#000001",
        {"command": "VERSION", "source": "a!b@c", "target": "camosur"},
    )
    db.put(
        person_pk("alice"),
        "SEEN",
        {
            "prefix": "alice!a@host",
            "channel": chan,
            "seen_at": 1700000000.0,
            "connected": True,
            "confidence": "certain",
        },
    )


def test_migrate_empty_db_is_noop():
    db = Db(":memory:")
    report = migrate(db, ("efnet",), "efnet")
    assert report == MigrationReport()


def test_migrate_dry_run_leaves_db_untouched():
    db = Db(":memory:")
    _seed_legacy(db)
    report = migrate(db, ("efnet", "tilde"), "efnet", dry_run=True)
    assert report == MigrationReport(
        state_split=1, channels_moved=1, locks_moved=1, ctcp_moved=1, seen_moved=1
    )
    assert db.get(*STATE_KEY) is not None
    assert db.get(*RUNTIME_KEY) is None
    assert len(db.between(CHANNEL)) == 1


def test_migrate_splits_and_moves_all_scopes_idempotently():
    db = Db(":memory:")
    _seed_legacy(db)
    report = migrate(db, ("efnet", "tilde"), "efnet")
    assert report.total == 5

    # Legacy keys removed
    assert db.get(*STATE_KEY) is None
    assert db.between(CHANNEL) == []
    assert db.prefixed(SELF, "LOCK#") == []
    assert db.between(CTCP) == []
    assert db.get(person_pk("alice"), "SEEN") is None

    # SELF/RUNTIME & SELF/BUDGET
    runtime = db.get(*RUNTIME_KEY)
    assert runtime["served"] == "EV#2026-11-26T00:00:00.000Z#000001"
    assert runtime["owner_handle"] == "erin"
    assert runtime["claim_hash"] == "abc123"
    budget = db.get(*BUDGET_KEY)
    assert budget["hard_until"] == "2026-11-27"
    assert budget["signed_off"] == "2026-11-26"

    # NET#<net>/PRESENCE, AUTH, CTCP
    for net in ("efnet", "tilde"):
        pres = db.get(net_pk(net), "PRESENCE")
        assert pres["here"] is True
        assert pres["until"] == "2026-11-26T23:00:00"
    assert db.get(net_pk("efnet"), "AUTH")["owner_masks"] == ["*!*erin@example.com"]
    assert db.get(net_pk("tilde"), "AUTH")["owner_accounts"] == ["erin"]
    ctcp = db.get(net_pk("efnet"), "CTCP#2026-11-26T01:00:00.000Z#000001")
    assert ctcp["command"] == "VERSION"

    # CHAN#<net>#<folded>
    chan = chan_pk("efnet", "#lobby")
    meta = db.get(chan, "META")
    assert meta["name"] == "#Lobby"
    assert meta["joined"] is True
    assert meta["chattiness"] == 4
    assert meta["campaign"] == "west"
    cstate = db.get(chan, "STATE")
    assert cstate["answered"] == "EV#1"
    assert cstate["signoff_pending"] is True
    assert cstate["rhythm"]["settle"] == 20
    assert db.get(chan, "LOCK")["holder"] == "h1"

    # PRIV#<net>#<folded>
    dm = priv_pk("efnet", "alice")
    assert db.get(dm, "STATE")["answered"] == "EV#2"
    pages = db.get(dm, "PAGES")
    assert pages["lines"] == ["line 1", "line 2"]
    assert "expires" in pages

    # PERSON#/SEEN#<net>
    seen = db.get(person_pk("alice"), seen_sk("efnet"))
    assert seen["prefix"] == "alice!a@host"

    # Idempotency: second run is a complete no-op
    second = migrate(db, ("efnet", "tilde"), "efnet")
    assert second == MigrationReport()
