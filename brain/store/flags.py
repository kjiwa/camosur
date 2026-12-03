"""Flagged moments: owner bookmarks with a snapshot of the recent channel events."""

from brain.store.base import Base
from brain.store.common import strip
from shared.keys import SELF

FLAG_PREFIX = "FLAG#"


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
    ) -> int:
        """Stores a new flag with the next sequential id and returns that id."""
        with self.db.transaction():
            existing = self.db.between(SELF, FLAG_PREFIX, f"{FLAG_PREFIX}~")
            flag_id = max((int(item.get("id", 0)) for item in existing), default=0) + 1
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
                },
            )
        return flag_id

    def delete_flag(self, flag_id: int) -> bool:
        """Deletes the flag; False if it does not exist."""
        sk = flag_sk(flag_id)
        with self.db.transaction():
            if self.db.get(SELF, sk) is None:
                return False
            self.db.delete(SELF, sk)
        return True
