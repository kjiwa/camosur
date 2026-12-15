"""Turn decisions: what each turn heard and did, kept beside the lines it read."""

from camosur.brain.store.base import Base
from camosur.shared.keys import EVENT_TTL_SECONDS, TURN_PREFIX, iso


class Turns(Base):
    def put_turn(self, pk: str, epoch: float, fields: dict) -> None:
        """Stores a turn under `pk`; it expires with the lines it was decided on."""
        self.db.put(
            pk,
            f"{TURN_PREFIX}{iso(epoch)}",
            {"expires": int(epoch) + EVENT_TTL_SECONDS, **fields},
        )
