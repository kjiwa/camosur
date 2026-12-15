"""Flagged moments: owner bookmarks with a snapshot of the recent channel events."""

from camosur.brain.store.base import Base
from camosur.brain.store.common import next_id, strip
from camosur.shared.keys import SELF

FLAG_PREFIX = "FLAG#"
OWNER = "owner"


def flag_sk(flag_id: int) -> str:
    return f"{FLAG_PREFIX}{flag_id:04d}"


class Flags(Base):
    def flags(self) -> list[dict]:
        """All saved flags, oldest id first."""
        return [
            strip(item)
            for item in self.db.between(SELF, FLAG_PREFIX, f"{FLAG_PREFIX}~")
        ]

    def flag(self, flag_id: int) -> dict:
        return strip(self.db.get(SELF, flag_sk(flag_id)))

    def add_flag(
        self,
        channel: str,
        anchor_sk: str,
        note: str,
        flagged_at: str,
        events: list[dict],
        *,
        status: str = OWNER,
        **review: str | int,
    ) -> int:
        """Stores a new flag with the next sequential id and returns that id. A review
        finding also carries `property`, `reason`, `run`, `network`, `check` and
        `judge_verdict`."""
        with self.db.transaction():
            flag_id = next_id(self.db, FLAG_PREFIX)
            self.db.put(
                SELF,
                flag_sk(flag_id),
                {
                    "id": flag_id,
                    "channel": channel,
                    "anchor_sk": anchor_sk,
                    "note": note,
                    "time": flagged_at,
                    "events": events,
                    "status": status,
                    **review,
                },
            )
        return flag_id

    def update_flag(self, flag_id: int, fields: dict) -> None:
        self.db.update(SELF, flag_sk(flag_id), fields)

    def delete_flag(self, flag_id: int) -> bool:
        """Deletes the flag; False if it does not exist."""
        sk = flag_sk(flag_id)
        with self.db.transaction():
            if self.db.get(SELF, sk) is None:
                return False
            self.db.delete(SELF, sk)
        return True
