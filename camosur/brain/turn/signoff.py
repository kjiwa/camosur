"""The canned sign-off posted when the hard spend cap stops camosur; a session end is a farewell."""

from camosur.brain import budget, outbox
from camosur.brain.lines import last_self_epoch
from camosur.brain.turn.queue import queue
from camosur.brain.turn.session import Session
from camosur.shared.events import SAY

PENDING_SIGNOFFS = "signoff_pending"


def queue_signoff(session: Session) -> None:
    """The one canned sign-off, only in a channel camosur spoke in within 10 minutes."""
    if session.is_dm:
        return
    spoke = last_self_epoch(session.recent) or None
    if budget.signoff_due(session.store, session.today, spoke, session.now):
        post_signoff(session, session.app.persona.signoff)


def post_signoff(session: Session, pool: tuple[str, ...]) -> None:
    text = session.app.rng.choice(pool)
    queue(session, session.target, "", [outbox.Line(SAY, text)], outbox.CHAT_PACE)
