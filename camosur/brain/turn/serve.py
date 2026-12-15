"""Serving a batch of new events or a tick, under the pk's lock."""

import uuid
from collections.abc import Callable

from camosur.brain import LOG, activities
from camosur.brain.app import App
from camosur.brain.lines import is_own, sk_of
from camosur.brain.rhythm import calibrate
from camosur.brain.store import LockBusy
from camosur.brain.turn.marks import mark_answered
from camosur.brain.turn.owner import run_commands
from camosur.brain.turn.people import observe
from camosur.brain.turn.session import (
    BACKLOG_EVENTS,
    BACKLOG_SECONDS,
    STREAM_EVENTS,
    TRANSCRIPT_SECONDS,
    Heard,
    Session,
    open_session,
)
from camosur.shared.keys import chan_pk, iso

RHYTHM_SECONDS = 7 * 86400
RHYTHM_EVENTS = 5000


def serve_batch(app: App, pk: str, events: list[dict]) -> None:
    holder = uuid.uuid4().hex
    app.store.acquire_lock(pk, holder)
    try:
        session = open_session(app, pk, TRANSCRIPT_SECONDS, STREAM_EVENTS)
        _hold(session, holder)
        heard = observe(
            session,
            [
                e
                for e in events
                if not is_own(e, app.config, session.network, extra_nicks=session.nicks)
            ],
        )
        chat, deferred = run_commands(session, heard)
        dispatch(session, chat)
        if deferred:
            mark_answered(session, deferred)
    finally:
        app.store.release_lock(pk, holder)


def _hold(session: Session, holder: str) -> None:
    session.holder = holder
    session.held = any(
        a.holds(session)
        for a in activities.activities()
        if a is not activities.FALLBACK
    )


def dispatch(session: Session, heard: list[Heard]) -> None:
    """Offers the lines after the answered mark to each activity in order; each takes a
    turn on what it claims."""
    remaining = [h for h in heard if sk_of(h.event) > session.answered]
    turns: list[Callable[[], None]] = []
    for activity in activities.activities():
        mine = activity.claim(session, remaining)
        taken = {id(h) for h in mine}
        remaining = [h for h in remaining if id(h) not in taken]
        if mine:
            turns.append(lambda a=activity, m=mine: a.turn(session, m))
    run_isolated(turns)
    if remaining:
        mark_answered(session, sk_of(remaining[-1].event))


def run_isolated(steps: list[Callable[[], None]]) -> None:
    """Runs every step; each failure is logged and the first is re-raised after the rest ran."""
    failed = []
    for step in steps:
        try:
            step()
        except Exception as error:  # noqa: BLE001 - one activity's failure must not skip the rest
            LOG.exception("activity failed")
            failed.append(error)
    if failed:
        raise failed[0]


def present_pks(app: App) -> list[str]:
    """The joined channels, less those the relay left until an owner is in them."""
    waiting = {
        chan_pk(network, name)
        for network in app.config.networks
        for name in app.store.waiting(network)
    }
    pks = app.store.channel_pks(app.config.networks)
    return [pk for pk in pks if pk not in waiting]


def tick(app: App) -> None:
    pks = present_pks(app)
    for activity in activities.activities():
        hook = getattr(activity, "pre_tick", None)
        if hook:
            hook(app, pks)
    busy, failed = 0, 0
    for pk in pks:
        try:
            serve_backlog(app, pk)
        except LockBusy:
            busy += 1
        except Exception:  # noqa: BLE001 - one channel's failure must not skip the rest
            LOG.exception("tick failed for a channel")
            failed += 1
    LOG.info("tick channels=%d busy=%d failed=%d", len(pks), busy, failed)


def serve_backlog(app: App, pk: str) -> None:
    holder = uuid.uuid4().hex
    app.store.acquire_lock(pk, holder)
    try:
        session = open_session(app, pk, BACKLOG_SECONDS, BACKLOG_EVENTS)
        _hold(session, holder)
        run_isolated([lambda: store_rhythm(session), lambda: run_ticks(session)])
    finally:
        app.store.release_lock(pk, holder)


def run_ticks(session: Session) -> None:
    """Ticks every activity, isolated."""
    run_isolated([lambda a=a: a.tick(session) for a in activities.activities()])


def store_rhythm(session: Session) -> None:
    """Measures the channel's rhythm from its last 7 days of lines and stores it."""
    events = session.store.recent_events(
        session.pk, iso(session.now - RHYTHM_SECONDS), RHYTHM_EVENTS
    )
    session.store.update_pk_state(
        session.pk,
        {
            "rhythm": calibrate(
                events, ignore_prefixes=session.ignore_prefixes
            )._asdict()
        },
    )
