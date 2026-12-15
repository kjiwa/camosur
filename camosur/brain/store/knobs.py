"""Knob moves: each chattiness change the review or the owner made, numbered for undo, and
whether a channel is pinned against the review."""

from camosur.brain.store.base import Base
from camosur.brain.store.common import next_id, strip
from camosur.brain.transport import fold as casefold
from camosur.shared.keys import SELF, iso

KNOB_PREFIX = "KNOB#"


class Knobs(Base):
    def add_knob(
        self,
        network: str,
        channel: str,
        old: int,
        new: int,
        source: str,
        reason: str,
        run: str = "",
    ) -> int:
        """Records a chattiness move, made by review run `run` if any, with the next number
        and returns that number."""
        with self.db.transaction():
            move = next_id(self.db, KNOB_PREFIX)
            now = self.clock()
            self.db.put(
                SELF,
                f"{KNOB_PREFIX}{iso(now)}#{move:04d}",
                {
                    "id": move,
                    "at": now,
                    "network": network,
                    "channel": channel,
                    "knob": "chattiness",
                    "old": old,
                    "new": new,
                    "source": source,
                    "reason": reason,
                    "run": run,
                    "undone": False,
                },
            )
        return move

    def knobs(self) -> list[dict]:
        """Every move, oldest first."""
        return [strip(i) for i in self._items()]

    def knob(self, move: int) -> dict | None:
        return next((k for k in self.knobs() if k["id"] == move), None)

    def undo_knob(self, move: int) -> None:
        for item in self._items():
            if item["id"] == move:
                self.db.update(SELF, item["sk"], {"undone": True})

    def last_review_run(self, network: str, channel: str) -> str:
        """The newest run that moved the channel, or empty."""
        runs = [
            k.get("run", "")
            for k in self.knobs()
            if k["source"] == "review"
            and k["network"] == network
            and casefold(k["channel"]) == casefold(channel)
        ]
        return max(runs, default="")

    def pin_channel(self, network: str, channel: str, pinned: bool) -> None:
        if pinned:
            self.put_channel(network, channel, {"pinned": True})
        else:
            self.put_channel(network, channel, {}, remove=("pinned",))

    def _items(self) -> list[dict]:
        return self.db.between(SELF, KNOB_PREFIX, f"{KNOB_PREFIX}~")
