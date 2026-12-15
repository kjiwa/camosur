"""The database handle and the clock the store modules share."""

import time
from collections.abc import Callable
from contextlib import AbstractContextManager

from camosur.shared.sqlite import Db


class Base:
    def __init__(self, db: Db, clock: Callable[[], float] = time.time):
        self.db = db
        self.clock = clock

    def transaction(self) -> AbstractContextManager[None]:
        return self.db.transaction()

    def delete_items(self, keys: list[dict]) -> None:
        with self.db.transaction():
            for key in keys:
                self.db.delete(key["pk"], key["sk"])

    def purge_expired(self) -> int:
        """Deletes items past their `expires`."""
        return self.db.purge_expired(self.clock())
