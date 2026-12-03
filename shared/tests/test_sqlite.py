import sqlite3

import pytest

from shared.sqlite import Db


def test_the_file_database_runs_in_wal_mode_with_a_busy_timeout(tmp_path):
    db = Db(str(tmp_path / "camosur.db"))
    assert db.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert db.conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_sort_keys_range_in_byte_order_and_either_direction():
    db = Db()
    for sk in ("EV#2026-01-01", "EV#2026-01-02", "EV#2026-01-03", "MEMBERS"):
        db.put("p", sk, {})
    assert [i["sk"] for i in db.between("p", "EV#2026-01-02", "EV#~")] == [
        "EV#2026-01-02",
        "EV#2026-01-03",
    ]
    newest = db.between("p", "EV#", "EV#~", newest=True, limit=1)
    assert [i["sk"] for i in newest] == ["EV#2026-01-03"]
    assert [i["sk"] for i in db.prefixed("p", "EV#")] == [
        "EV#2026-01-01",
        "EV#2026-01-02",
        "EV#2026-01-03",
    ]


def test_put_new_refuses_a_taken_key():
    db = Db()
    assert db.put_new("p", "s", {"n": 1}) is True
    assert db.put_new("p", "s", {"n": 2}) is False
    assert db.get("p", "s") == {"pk": "p", "sk": "s", "n": 1}


def test_a_failed_transaction_rolls_every_write_back():
    db = Db()
    with pytest.raises(RuntimeError), db.transaction():
        db.put("p", "a", {})
        with db.transaction():
            db.put("p", "b", {})
        raise RuntimeError
    assert db.between("p") == []


def test_update_sets_and_removes_fields_in_place():
    db = Db()
    db.put("p", "s", {"keep": 1, "drop": 2})
    db.update("p", "s", {"new": 3}, remove=("drop", "absent"))
    assert db.get("p", "s") == {"pk": "p", "sk": "s", "keep": 1, "new": 3}


def test_is_empty_follows_the_items():
    db = Db()
    assert db.is_empty()
    db.put("p", "s", {})
    assert not db.is_empty()


def test_purge_removes_only_items_past_their_expiry():
    db = Db()
    db.put("p", "old", {"expires": 100})
    db.put("p", "fresh", {"expires": 200})
    db.put("p", "forever", {})
    assert db.purge_expired(150) == 1
    assert [i["sk"] for i in db.between("p")] == ["forever", "fresh"]


def test_expires_is_stored_as_an_integer_from_any_number_type():
    from decimal import Decimal

    db = Db()
    db.put("p", "a", {"expires": Decimal("100")})
    db.put_new("p", "b", {"expires": 100.0})
    assert db.purge_expired(150) == 2


def test_a_failed_commit_rolls_back_and_the_next_transaction_works():
    db = Db()
    real = db.conn

    class FailingCommit:
        def __init__(self):
            self.fail = True

        def __getattr__(self, name):
            return getattr(real, name)

        def execute(self, sql, *args):
            if sql == "COMMIT" and self.fail:
                self.fail = False
                raise sqlite3.OperationalError("database is locked")
            return real.execute(sql, *args)

    db.conn = FailingCommit()
    with pytest.raises(sqlite3.OperationalError), db.transaction():
        db.put("p", "a", {})
    with db.transaction():
        db.put("p", "b", {})
    assert [i["sk"] for i in db.between("p")] == ["b"]


def test_events_after_reads_conversation_events_across_pks_in_sk_order_up_to_the_bound():
    db = Db()
    db.put("CHAN#b", "EV#2026-01-02#000002", {})
    db.put("CHAN#a", "EV#2026-01-01#000001", {})
    db.put("CHAN#a", "MEMBERS", {})
    db.put("CHAN#a", "EV#2026-01-03#000003", {})
    after = db.events_after("EV#2026-01-01#000001", 10)
    assert [(i["pk"], i["sk"]) for i in after] == [
        ("CHAN#b", "EV#2026-01-02#000002"),
        ("CHAN#a", "EV#2026-01-03#000003"),
    ]
    assert len(db.events_after("", 2)) == 2


def test_events_after_uses_the_events_index():
    db = Db()
    plan = db.conn.execute(
        "EXPLAIN QUERY PLAN SELECT pk, sk, body FROM items WHERE sk > ? "
        "AND sk >= 'EV#' AND sk < 'EV$' ORDER BY sk, pk LIMIT ?",
        ("", 5),
    ).fetchall()
    assert any("items_events" in row[3] for row in plan)
