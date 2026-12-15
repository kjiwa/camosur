"""Queues a table's lines at command spacing, on the channel's own schedule."""

from camosur.brain import outbox
from camosur.brain.outbox import COMMAND_STEP
from camosur.brain.transport import fold as casefold
from camosur.brain.turn.session import Session
from camosur.brain.west_marches import ACTIVITY
from camosur.shared.events import SAY


def queue(
    session: Session, target: str, lines: list[outbox.Line], step: int = 0
) -> int:
    """Puts `lines` in the outbox one command step apart from `step`; returns the next step."""
    if not lines:
        return step
    times = [COMMAND_STEP * (step + i) for i in range(len(lines))]
    items = outbox.items(
        session.network, target, lines, times, session.now, activity=ACTIVITY
    )
    session.store.put_outbox(items)
    if casefold(target) == casefold(session.target):
        session.queued += items
    return step + len(lines)


def say(session: Session, target: str, texts: list[str], step: int = 0) -> int:
    return queue(session, target, [outbox.Line(SAY, t) for t in texts], step)
