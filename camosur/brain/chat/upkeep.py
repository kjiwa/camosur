"""Chat's periodic work for one channel: farewell, answering the backlog, the catch-up, the opener."""

from camosur.brain.chat import stance
from camosur.brain.chat.attendance import is_here
from camosur.brain.chat.catchup import catch_up
from camosur.brain.chat.farewell import say_farewell
from camosur.brain.chat.log import Turn, record_turn
from camosur.brain.chat.opener import open_conversation
from camosur.brain.chat.policy import newest_sk, owed, situate
from camosur.brain.chat.reply import answer
from camosur.brain.chat.rules import TICK, decide
from camosur.brain.turn.session import Session, budget_status
from camosur.brain.turn.signoff import PENDING_SIGNOFFS


def tick(session: Session) -> None:
    if session.pk_state.get(PENDING_SIGNOFFS):
        say_farewell(session)
        session.store.update_pk_state(session.pk, {}, remove=(PENDING_SIGNOFFS,))
    if is_here(session) and budget_status(session) != "hard":
        serve_pending(session)


def serve_pending(session: Session) -> None:
    decision = decide(situate(session, []), TICK)
    if decision and (serve := SERVES.get(decision.action)):
        serve(session)


def _answer_backlog(session: Session) -> None:
    pending = owed(session, [])
    stance.hear(session, pending)
    said = answer(session, pending, directed=True)
    record_turn(
        session,
        "backlog",
        len(pending),
        len(pending),
        Turn("answer", said=said),
        anchor_sk=newest_sk(pending),
    )


SERVES = {
    "backlog": _answer_backlog,
    "catchup": catch_up,
    "opener": open_conversation,
}
