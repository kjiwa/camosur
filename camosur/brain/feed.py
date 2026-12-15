"""Serves new conversation events from the database."""

from collections.abc import Callable

from camosur.brain import LOG, activities
from camosur.brain.app import App
from camosur.brain.lines import HUMAN_KINDS, epoch_of, is_conversation_event
from camosur.brain.rhythm import rhythm_of
from camosur.brain.store import LockBusy
from camosur.brain.turn.serve import serve_batch
from camosur.shared.keys import CHAN_PREFIX, EVENT_PREFIX, iso
from camosur.shared.sqlite import Db

BATCH = 500
FLOOR_SECONDS = 3600


class Feed:
    """Reads events after the `served` cursor in SELF/RUNTIME and serves them per pk.

    A pk whose lock is busy, or a channel whose speaker is mid-burst, keeps its events
    in memory for the next poll. The cursor moves past held events, so a restart drops them.
    """

    def __init__(self, app: App, db: Db, serve: Callable = serve_batch):
        self.app = app
        self.db = db
        self.serve = serve
        self.held: dict[str, list[dict]] = {}

    def poll(self) -> None:
        store = self.app.store
        floor = f"{EVENT_PREFIX}{iso(store.clock() - FLOOR_SECONDS)}"
        cursor = max(store.runtime().get("served", ""), floor)
        items = self.db.events_after(cursor, BATCH)
        batches = self._batches(items)
        for pk, events in batches.items():
            if self._mid_burst(pk, events):
                self.held[pk] = events
            else:
                self._serve(pk, events)
        if items:
            store.update_runtime({"served": items[-1]["sk"]})

    def _batches(self, items: list[dict]) -> dict[str, list[dict]]:
        batches, self.held = self.held, {}
        for item in items:
            if is_conversation_event(item):
                batches.setdefault(item["pk"], []).append(item)
        return {
            pk: sorted(events, key=lambda e: e["sk"])
            for pk, events in sorted(batches.items(), key=lambda kv: kv[1][0]["sk"])
        }

    def _mid_burst(self, pk: str, events: list[dict]) -> bool:
        """True while a channel's newest human line is younger than `settle` and its
        oldest is younger than `settle_cap`, unless every human line is an activity command."""
        human = [e for e in events if e["kind"] in HUMAN_KINDS and not e.get("self")]
        if not pk.startswith(CHAN_PREFIX) or not human:
            return False
        if all(activities.is_activity_command(e.get("text", "")) for e in human):
            return False
        lines = [epoch_of(e["sk"]) for e in human]
        rhythm = rhythm_of(self.app.store.pk_state(pk))
        now = self.app.store.clock()
        return now - max(lines) < rhythm.settle and now - min(lines) < rhythm.settle_cap

    def _serve(self, pk: str, events: list[dict]) -> None:
        try:
            self.serve(self.app, pk, events)
        except LockBusy:
            self.held[pk] = events
        except Exception:  # noqa: BLE001 - one pk's failure must not skip the others
            LOG.exception("serving a batch failed")
