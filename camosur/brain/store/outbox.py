"""What the relay is asked to send, and the drafts the guard dropped."""

from camosur.brain.store.base import Base
from camosur.brain.transport import fold as casefold
from camosur.shared.keys import DROPPED_PREFIX, OUTBOX, SELF, iso

DROPPED_TTL_SECONDS = 7 * 86400


class Outbox(Base):
    def put_outbox(self, items: list[dict]) -> None:
        with self.db.transaction():
            for item in items:
                self.db.put(
                    OUTBOX, item["sk"], {k: v for k, v in item.items() if k != "sk"}
                )

    def queued_outbox(self, network: str, target: str) -> list[dict]:
        """The lines still waiting to be sent to `target` on `network`, in send order."""
        return [
            i
            for i in self.db.between(OUTBOX)
            if i["network"] == network and casefold(i["target"]) == casefold(target)
        ]

    def put_drop(self, drop_id: str, lines: list[str]) -> None:
        """Keeps a guard-dropped draft for review until it expires."""
        now = self.clock()
        self.db.put(
            SELF,
            f"{DROPPED_PREFIX}{iso(now)}#{drop_id}",
            {"text": "\n".join(lines), "expires": int(now) + DROPPED_TTL_SECONDS},
        )

    def dropped_count(self, since_iso: str) -> int:
        """How many dropped drafts were kept at or after `since_iso`."""
        return len(
            self.db.between(SELF, f"{DROPPED_PREFIX}{since_iso}", f"{DROPPED_PREFIX}~")
        )
