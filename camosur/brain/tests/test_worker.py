import asyncio
import logging
import threading
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from camosur.brain import worker
from camosur.brain.store import Store
from camosur.brain.testing import Clock
from camosur.brain.timers import TICK_SECONDS
from camosur.shared.sqlite import Db

ZONE = ZoneInfo("America/Los_Angeles")
# 09:00 local: the 04:30 slot of the 20th has passed.
NOON = datetime(2026, 11, 20, 9, tzinfo=ZONE).timestamp()


class Calls:
    def __init__(self):
        self.ticks = 0
        self.reflections = 0
        self.reviews = 0
        self.polls = 0
        self.release = threading.Event()
        self.block = False
        self.sections = {"presence": {"title": "Presence", "rows": []}}

    def tick(self, app):
        self.ticks += 1

    def review(self, app):
        self.reviews += 1

    def poll(self, app):
        self.polls += 1

    def reflect(self, app):
        self.reflections += 1
        if self.block:
            self.release.wait(5)


@pytest.fixture
def calls(monkeypatch):
    calls = Calls()
    monkeypatch.setattr(worker, "tick", calls.tick)
    monkeypatch.setattr(worker, "reflect", calls.reflect)
    monkeypatch.setattr(worker.inbox, "step", calls.review)
    monkeypatch.setattr(worker.inbox, "poll", calls.poll)
    monkeypatch.setattr(
        worker.statuspage,
        "build",
        lambda store, config, now, started=None: calls.sections,
    )
    return calls


def make():
    clock = Clock(NOON)
    db = Db()
    app = SimpleNamespace(
        store=Store(db, clock), config=SimpleNamespace(zone=ZONE), published=[]
    )
    app.publish_status = app.published.append
    return app, db, clock


def finish(w):
    if w.reflecting:
        w.reflecting.join(5)


def test_ticks_at_start_and_after_300_seconds_of_wall_clock(calls):
    app, db, clock = make()
    app.store.update_runtime({"reflected_night": "2026-11-20"})
    w = worker.Worker(app, db)
    w.step()
    w.step()
    assert calls.ticks == 1
    clock.now += TICK_SECONDS - 1
    w.step()
    assert calls.ticks == 1
    clock.now += 1
    w.step()
    assert calls.ticks == 2


def test_reviews_are_imported_on_each_tick_not_each_pass(calls):
    app, db, clock = make()
    app.store.update_runtime({"reflected_night": "2026-11-20"})
    w = worker.Worker(app, db)
    w.step()
    w.step()
    assert calls.reviews == 1
    clock.now += TICK_SECONDS
    w.step()
    assert calls.reviews == 2


def test_a_failing_review_import_does_not_stop_the_pass(monkeypatch, calls):
    app, db, _ = make()
    app.store.update_runtime({"reflected_night": "2026-11-20"})

    def boom(app):
        raise RuntimeError("s3 down")

    monkeypatch.setattr(worker.inbox, "step", boom)
    worker.Worker(app, db).step()
    assert calls.ticks == 1
    assert app.published


def test_runs_one_reflection_for_a_due_slot_and_not_again_once_recorded(calls):
    app, db, clock = make()
    w = worker.Worker(app, db)
    w.step()
    finish(w)
    w.step()
    finish(w)
    assert calls.reflections == 1
    assert app.store.runtime()["reflected_night"] == "2026-11-20"
    worker.Worker(app, db).step()
    assert calls.reflections == 1


def test_a_reflection_that_never_finished_runs_again_at_the_next_start(calls):
    app, db, _ = make()
    calls.block = True
    first = worker.Worker(app, db)
    first.step()
    first.step()
    assert calls.reflections == 1
    assert "reflected_night" not in app.store.runtime()
    second = worker.Worker(app, db)
    second.step()
    assert calls.reflections == 2
    calls.release.set()
    finish(first)
    finish(second)


def test_a_failing_reflection_is_recorded_after_it_tried_every_pk(monkeypatch, calls):
    app, db, _ = make()

    def boom(app, event):
        raise RuntimeError("one pk failed")

    monkeypatch.setattr(worker, "reflect", boom)
    w = worker.Worker(app, db)
    w.step()
    finish(w)
    assert app.store.runtime()["reflected_night"] == "2026-11-20"


def test_a_tick_error_is_logged_at_error_and_the_loop_continues(
    monkeypatch, calls, caplog
):
    app, db, _ = make()
    app.store.update_runtime({"reflected_night": "2026-11-20"})

    def boom(app):
        raise RuntimeError("boom")

    monkeypatch.setattr(worker, "tick", boom)
    worker.Worker(app, db).step()
    (record,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert record.name == "brain"
    assert record.getMessage() == "tick failed"
    assert "RuntimeError: boom" in caplog.text


def test_the_first_step_publishes_the_snapshot_with_its_time(calls):
    app, db, clock = make()
    app.store.update_runtime({"reflected_night": "2026-11-20"})
    worker.Worker(app, db).step()
    ((document,),) = [(d,) for d in app.published]
    assert document["as_of"].startswith("2026-11-20T17:00:00")
    assert document["sections"]["presence"]["title"] == "Presence"


def test_the_snapshot_is_published_once_a_minute_and_only_when_it_changed(calls):
    app, db, clock = make()
    app.store.update_runtime({"reflected_night": "2026-11-20"})
    w = worker.Worker(app, db)
    w.step()
    calls.sections = {"presence": {"title": "Presence", "rows": [{"label": "x"}]}}
    clock.now += worker.STATUS_SECONDS - 1
    w.step()
    assert len(app.published) == 1
    clock.now += 1
    w.step()
    assert len(app.published) == 2
    clock.now += worker.STATUS_SECONDS
    w.step()
    assert len(app.published) == 2


def test_a_failed_publish_is_logged_and_tried_again_after_a_minute(calls, caplog):
    app, db, clock = make()
    app.store.update_runtime({"reflected_night": "2026-11-20"})
    attempts = []

    def publish(document):
        attempts.append(document)
        if len(attempts) == 1:
            raise OSError("put failed")

    app.publish_status = publish
    w = worker.Worker(app, db)
    w.step()
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR] == [
        "status failed"
    ]
    clock.now += worker.STATUS_SECONDS
    w.step()
    assert len(attempts) == 2


def test_run_steps_when_woken_and_stops_on_the_stop_event(monkeypatch):
    steps = []
    stop, wake = None, None

    class Stub:
        def __init__(self, app, db):
            pass

        def step(self):
            steps.append(1)

    monkeypatch.setattr(worker, "Worker", Stub)

    async def scenario():
        nonlocal stop, wake
        stop, wake = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(worker.run(None, None, stop, wake))
        await asyncio.sleep(0.05)
        wake.set()
        await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(task, 2)

    asyncio.run(scenario())
    assert len(steps) >= 2


def test_first_step_publishes_public_commands_to_self_commands(calls):
    app, db, _ = make()
    app.store.update_runtime({"reflected_night": "2026-11-20"})
    worker.Worker(app, db).step()
    assert app.store.commands() == (
        "!help",
        "!dnd",
        "!slap",
        "!seen",
        "!weather",
        "!yomama",
    )


def test_each_step_hands_every_activity_its_map_state(calls, monkeypatch):
    seen = []
    plugin = SimpleNamespace(publish_maps=lambda app, state: seen.append((app, state)))
    bare = SimpleNamespace()
    monkeypatch.setattr(worker.activities, "activities", lambda: (bare, plugin))
    app, db, _ = make()
    app.store.update_runtime({"reflected_night": "2026-11-20"})
    w = worker.Worker(app, db)
    w.step()
    w.step()
    assert [a for a, _ in seen] == [app, app]
    assert seen[0][1] is seen[1][1] is w.published_maps


def test_a_failing_map_hook_is_logged_and_the_step_goes_on(calls, monkeypatch, caplog):
    def boom(app, state):
        raise RuntimeError("no bucket")

    monkeypatch.setattr(
        worker.activities, "activities", lambda: (SimpleNamespace(publish_maps=boom),)
    )
    app, db, _ = make()
    app.store.update_runtime({"reflected_night": "2026-11-20"})
    with caplog.at_level(logging.ERROR):
        worker.Worker(app, db).step()
    assert "maps" in caplog.text
    assert calls.ticks == 1


def test_answers_are_polled_every_5_seconds_while_the_link_is_live(calls):
    app, db, clock = make()
    app.store.update_runtime(
        {"reflected_night": "2026-11-20", "review_link_until": clock.now + 60}
    )
    w = worker.Worker(app, db)
    w.step()
    assert calls.polls == 1
    clock.now += worker.ANSWER_POLL_SECONDS - 1
    w.step()
    assert calls.polls == 1
    clock.now += 1
    w.step()
    assert calls.polls == 2


def test_answers_are_not_polled_once_the_link_has_lapsed(calls):
    app, db, clock = make()
    app.store.update_runtime(
        {"reflected_night": "2026-11-20", "review_link_until": clock.now + 8}
    )
    w = worker.Worker(app, db)
    w.step()
    clock.now += 10
    w.step()
    clock.now += 10
    w.step()
    assert calls.polls == 1


def test_answers_are_not_polled_when_no_link_was_issued(calls):
    app, db, clock = make()
    app.store.update_runtime({"reflected_night": "2026-11-20"})
    w = worker.Worker(app, db)
    w.step()
    clock.now += 10
    w.step()
    assert calls.polls == 0


def test_a_failing_answer_poll_is_logged_and_the_pass_goes_on(
    monkeypatch, calls, caplog
):
    app, db, clock = make()
    app.store.update_runtime(
        {"reflected_night": "2026-11-20", "review_link_until": clock.now + 60}
    )

    def boom(app):
        raise RuntimeError("down")

    monkeypatch.setattr(worker.inbox, "poll", boom)
    worker.Worker(app, db).step()

    assert "answers failed" in caplog.text
    assert calls.ticks == 1
