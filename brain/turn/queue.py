"""Pacing and queueing of outgoing lines."""

from brain import outbox
from brain.lines import epoch_of
from brain.transport import fold as casefold
from brain.turn.session import Session


def queue(
    session: Session,
    target: str,
    read_text: str,
    lines: list[outbox.Line],
    pace: outbox.Pace,
    activity: str | None = None,
    min_delay: float = 0.0,
    reply_to: str | None = None,
):
    if not lines:
        return
    app = session.app
    times = [
        max(min_delay, t + session.notice)
        for t in outbox.delays(read_text, lines, app.rng, pace)
    ]
    if pace.hourly:
        times = _within_hour(session, times)
    items = outbox.items(
        session.network, target, lines, times, session.now, activity, reply_to
    )
    session.store.put_outbox(items)
    if casefold(target) == casefold(session.target):
        session.queued += items


def _within_hour(session: Session, times: list[float]) -> list[float]:
    recent = sum(
        1
        for e in session.recent
        if e.get("self") and epoch_of(e["sk"]) > session.now - outbox.HOUR
    )
    return outbox.pace(times, recent, session.app.config.budget.lines_per_hour)
