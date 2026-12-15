"""The brain's loop: the event feed, the tick and the nightly reflection."""

import asyncio
import threading

from camosur.brain import LOG, activities, statuspage
from camosur.brain.app import App
from camosur.brain.feed import Feed
from camosur.brain.lines import local_time
from camosur.brain.reflect import LOG as REFLECT_LOG
from camosur.brain.reflect.job import reflect
from camosur.brain.review import inbox
from camosur.brain.timers import (
    REFLECT_AT,
    TICK_SECONDS,
    reflection_due,
    reflection_slot,
)
from camosur.brain.turn.serve import tick
from camosur.shared.sqlite import Db

POLL_SECONDS = 2
STATUS_SECONDS = 60
ANSWER_POLL_SECONDS = 5  # the map page's poll cadence


class Worker:
    """One pass runs the feed, then the tick, the status snapshot and the reflection when due.

    Schedules compare the wall clock, so a sleep or downtime is caught up on the next pass.
    """

    def __init__(self, app: App, db: Db):
        self.app = app
        self.feed = Feed(app, db)
        self.started = app.store.clock()
        self.last_tick: float | None = None
        self.last_status: float | None = None
        self.last_answers: float | None = None
        self.published: dict | None = None
        self.published_maps: dict[str, str] = {}
        self.reflecting: threading.Thread | None = None
        self._commands_published = False

    def step(self) -> None:
        if not self._commands_published:
            self._guarded("commands", self._publish_commands)
        self._guarded("feed", self.feed.poll)
        now = self.app.store.clock()
        if self.last_tick is None or now - self.last_tick >= TICK_SECONDS:
            self.last_tick = now
            self._guarded("tick", lambda: tick(self.app))
            self._guarded("reviews", lambda: inbox.step(self.app))
        self._guarded("answers", self._poll_answers)
        self._guarded("status", self._publish_status)
        self._guarded("maps", self._publish_maps)
        self._guarded("reflection", self._start_reflection)

    def _publish_commands(self) -> None:
        self.app.store.put_commands(activities.public_commands())
        self._commands_published = True

    def _guarded(self, name: str, action) -> None:
        try:
            action()
        except Exception:  # noqa: BLE001 - the loop outlives one pass's failure
            LOG.exception("%s failed", name)

    def _poll_answers(self) -> None:
        """While a review link is live, at most every ANSWER_POLL_SECONDS."""
        now = self.app.store.clock()
        if now >= self.app.store.runtime().get("review_link_until", 0):
            return
        if (
            self.last_answers is not None
            and now - self.last_answers < ANSWER_POLL_SECONDS
        ):
            return
        self.last_answers = now
        inbox.poll(self.app)

    def _publish_status(self) -> None:
        """At most once a minute, and only when the sections differ from the last put."""
        now = self.app.store.clock()
        if self.last_status is not None and now - self.last_status < STATUS_SECONDS:
            return
        self.last_status = now
        sections = statuspage.build(
            self.app.store, self.app.config, now, started=self.started
        )
        if sections == self.published:
            return
        self.app.publish_status(statuspage.document(sections, self.app.config, now))
        self.published = sections

    def _publish_maps(self) -> None:
        for activity in activities.activities():
            hook = getattr(activity, "publish_maps", None)
            if hook is not None:
                hook(self.app, self.published_maps)

    def _start_reflection(self) -> None:
        reflection = getattr(self.app.config, "reflection", None)
        if self.reflecting and self.reflecting.is_alive():
            return
        store = self.app.store
        local = local_time(self.app.config, store.clock())
        at = reflection.at_time if reflection is not None else REFLECT_AT
        if not reflection_due(store.runtime(), local, at=at):
            return
        night = reflection_slot(local, at=at).date().isoformat()
        self.reflecting = threading.Thread(
            target=self._reflect, args=(night,), daemon=True
        )
        self.reflecting.start()

    def _reflect(self, night: str) -> None:
        try:
            reflect(self.app)
        except Exception:  # noqa: BLE001 - reflect raises after it tried every pk
            REFLECT_LOG.exception("reflection failed")
        self.app.store.update_runtime({"reflected_night": night})


async def run(app: App, db: Db, stop: asyncio.Event, wake: asyncio.Event) -> None:
    worker = Worker(app, db)
    while not stop.is_set():
        await asyncio.to_thread(worker.step)
        await _wait(stop, wake)
        wake.clear()


async def _wait(stop: asyncio.Event, wake: asyncio.Event) -> None:
    waiting = [asyncio.ensure_future(event.wait()) for event in (stop, wake)]
    await asyncio.wait(
        waiting, timeout=POLL_SECONDS, return_when=asyncio.FIRST_COMPLETED
    )
    for task in waiting:
        task.cancel()
