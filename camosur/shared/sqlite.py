"""The SQLite database the stores share: one items table keyed by pk and sk."""

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from camosur.shared.events import ACT, SAY
from camosur.shared.keys import CHAN_PREFIX, EVENT_END, EVENT_PREFIX, PRIV_PREFIX

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS items (
    pk TEXT NOT NULL,
    sk TEXT NOT NULL,
    body TEXT NOT NULL,
    expires INTEGER,
    PRIMARY KEY (pk, sk)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS items_expires ON items (expires) WHERE expires IS NOT NULL;
CREATE INDEX IF NOT EXISTS items_events ON items (sk, pk)
    WHERE sk >= '{EVENT_PREFIX}' AND sk < '{EVENT_END}';
"""
BUSY_TIMEOUT_MS = 5000


def _encode(fields: dict) -> str:
    return json.dumps(fields, default=_number)


def _number(value):
    """A JSON number for a Decimal or similar value."""
    as_float = float(value)
    return int(as_float) if as_float.is_integer() else as_float


def _expires(fields: dict) -> int | float | None:
    return _number(fields["expires"]) if "expires" in fields else None


def _item(row) -> dict:
    return {"pk": row[0], "sk": row[1], **json.loads(row[2])}


class Db:
    """One connection behind a lock: the relay writes from worker threads.

    Statements outside `transaction()` commit on their own. Sort keys compare as UTF-8
    bytes, so ranges over the iso timestamps are byte-ordered.
    """

    def __init__(self, path: str = ":memory:"):
        self.lock = threading.RLock()
        self.depth = 0
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        self.conn.executescript(SCHEMA)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Writes inside commit together; the outermost block takes the write lock first."""
        with self.lock:
            if self.depth:
                yield
                return
            self.conn.execute("BEGIN IMMEDIATE")
            self.depth = 1
            try:
                yield
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self._commit()
            finally:
                self.depth = 0

    def _commit(self) -> None:
        try:
            self.conn.execute("COMMIT")
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise

    def get(self, pk: str, sk: str) -> dict | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT pk, sk, body FROM items WHERE pk = ? AND sk = ?", (pk, sk)
            ).fetchone()
        return _item(row) if row else None

    def put(self, pk: str, sk: str, fields: dict) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO items (pk, sk, body, expires) VALUES (?, ?, ?, ?)",
                (pk, sk, _encode(fields), _expires(fields)),
            )

    def put_new(self, pk: str, sk: str, fields: dict) -> bool:
        """Writes only when the key is free; False when it is taken."""
        with self.lock:
            cursor = self.conn.execute(
                "INSERT OR IGNORE INTO items (pk, sk, body, expires) VALUES (?, ?, ?, ?)",
                (pk, sk, _encode(fields), _expires(fields)),
            )
        return cursor.rowcount == 1

    def update(
        self, pk: str, sk: str, set_: dict, remove: tuple[str, ...] = ()
    ) -> None:
        """Sets each field and drops each `remove` name, creating the item when missing."""
        with self.transaction():
            fields = {
                k: v
                for k, v in (self.get(pk, sk) or {}).items()
                if k not in ("pk", "sk")
            }
            fields.update(set_)
            for name in remove:
                fields.pop(name, None)
            self.put(pk, sk, fields)

    def delete(self, pk: str, sk: str) -> bool:
        with self.lock:
            cursor = self.conn.execute(
                "DELETE FROM items WHERE pk = ? AND sk = ?", (pk, sk)
            )
        return cursor.rowcount == 1

    def between(
        self,
        pk: str,
        low: str = "",
        high: str | None = None,
        newest: bool = False,
        limit: int = -1,
    ) -> list[dict]:
        """Items of `pk` with low <= sk <= high (no upper bound when None), in sk order."""
        order = "DESC" if newest else "ASC"
        upper = "" if high is None else "AND sk <= ?"
        args = (pk, low) if high is None else (pk, low, high)
        with self.lock:
            rows = self.conn.execute(
                f"SELECT pk, sk, body FROM items WHERE pk = ? AND sk >= ? {upper} "
                f"ORDER BY sk {order} LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [_item(row) for row in rows]

    def prefixed(self, pk: str, prefix: str) -> list[dict]:
        """Items of `pk` whose sk starts with `prefix`, in sk order."""
        return self.between(pk, prefix, prefix + "\U0010ffff")

    def with_pk_prefix(self, prefix: str, sk: str) -> list[dict]:
        """Items under any pk that starts with `prefix` and has exactly this sk."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT pk, sk, body FROM items WHERE sk = ? AND pk >= ? AND pk <= ? "
                "ORDER BY pk",
                (sk, prefix, prefix + "\U0010ffff"),
            ).fetchall()
        return [_item(row) for row in rows]

    def events_after(self, sk: str, limit: int) -> list[dict]:
        """Up to `limit` event items after `sk`, across pks, in sk order.

        The literal bounds repeat the `items_events` predicate so the planner uses it.
        """
        with self.lock:
            rows = self.conn.execute(
                "SELECT pk, sk, body FROM items WHERE sk > ? "
                f"AND sk >= '{EVENT_PREFIX}' AND sk < '{EVENT_END}' "
                "ORDER BY sk, pk LIMIT ?",
                (sk, limit),
            ).fetchall()
        return [_item(row) for row in rows]

    def first_lines(self, pk: str) -> dict[str, str]:
        """Each source that said a line under `pk`, with the sk of its first one."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT json_extract(body, '$.source'), MIN(sk) FROM items "
                "WHERE pk = ? AND sk >= ? AND sk < ? "
                "AND json_extract(body, '$.kind') IN (?, ?) GROUP BY 1",
                (pk, EVENT_PREFIX, EVENT_END, SAY, ACT),
            ).fetchall()
        return {source: sk for source, sk in rows if source}

    def chat_lines(self, pk: str, now: float) -> list[dict]:
        """The lines said under `pk`, in sk order, without those due for purging."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT pk, sk, body FROM items WHERE pk = ? AND sk >= ? AND sk < ? "
                "AND json_extract(body, '$.kind') IN (?, ?) "
                "AND (expires IS NULL OR expires >= ?) ORDER BY sk",
                (pk, EVENT_PREFIX, EVENT_END, SAY, ACT, int(now)),
            ).fetchall()
        return [_item(row) for row in rows]

    def conversation_events(self) -> list[dict]:
        """Every stored event of a channel or a private message."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT pk, sk, body FROM items WHERE sk >= ? AND sk < ? "
                "AND (pk LIKE ? OR pk LIKE ?)",
                (EVENT_PREFIX, EVENT_END, f"{CHAN_PREFIX}%", f"{PRIV_PREFIX}%"),
            ).fetchall()
        return [_item(row) for row in rows]

    def purge_expired(self, now: float) -> int:
        with self.lock:
            cursor = self.conn.execute(
                "DELETE FROM items WHERE expires IS NOT NULL AND expires < ?",
                (int(now),),
            )
        return cursor.rowcount
