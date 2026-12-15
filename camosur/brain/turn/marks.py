"""Marks written to the stored state: what was answered."""

from camosur.brain.turn.session import Session


def mark_answered(session: Session, sk: str) -> None:
    """Never lowers the stored value, so a later command is not re-run after chat."""
    if sk > session.pk_state.get("answered", ""):
        session.pk_state["answered"] = sk
        session.store.update_pk_state(session.pk, {"answered": sk})
