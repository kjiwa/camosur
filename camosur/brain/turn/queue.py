"""Pacing and queueing of outgoing lines."""

from camosur.brain import outbox
from camosur.brain.lines import epoch_of
from camosur.brain.transport import fold as casefold
from camosur.brain.turn.session import Session


def queue(
    session: Session,
    target: str,
    read_text: str,
    lines: list[outbox.Line],
    pace: outbox.Pace,
    activity: str | None = None,
    min_delay: float = 0.0,
    reply_to: str | None = None,
    opener: bool = False,
):
    if not lines:
        return
    app = session.app
    backlog = _pending(session, target)
    times = [
        max(min_delay, t + session.notice + backlog)
        for t in outbox.delays(read_text, lines, app.rng, pace)
    ]
    if pace.hourly:
        times = _within_hour(session, times)
    items = outbox.items(
        session.network,
        target,
        lines,
        times,
        session.now,
        activity,
        reply_to,
        opener,
    )
    session.store.put_outbox(items)
    if casefold(target) == casefold(session.target):
        session.queued += items


def _pending(session: Session, target: str) -> float:
    """Seconds until the last line still queued for `target` is due; a new reply follows it."""
    due = [
        outbox.outbox_epoch(item["sk"])
        for item in session.queued
        if casefold(item["target"]) == casefold(target)
    ]
    return max(max(due, default=0.0) - session.now, 0.0)


def _within_hour(session: Session, times: list[float]) -> list[float]:
    recent = sum(
        1
        for e in session.recent
        if e.get("self") and epoch_of(e["sk"]) > session.now - outbox.HOUR
    )
    return outbox.pace(times, recent, session.app.config.budget.lines_per_hour)
