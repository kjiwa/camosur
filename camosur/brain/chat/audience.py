"""Who a line is for, as camosur takes it."""

from camosur.brain.chat.marks import hushed
from camosur.brain.chat.stance import speaker_stance
from camosur.brain.lines import ROOM, SELF, Audience, audience, chat_events, names
from camosur.brain.turn.session import Session


def audience_of(session: Session, event: dict) -> Audience:
    """`lines.audience`, except that every line of a private message is for camosur, a
    line from a distant person that does not name camosur is for the room, and a hushed
    channel does not wait on a late reply."""
    if session.is_dm:
        return Audience(SELF)
    found = _audience(session, event)
    if found.kind == ROOM or names(event["text"], session.nicks):
        return found
    if speaker_stance(session, event).distant:
        return Audience(ROOM)
    if found.kind == SELF and hushed(session):
        return _audience(session, event, late=False)
    return found


def _audience(session: Session, event: dict, late: bool = True) -> Audience:
    return audience(
        event,
        chat_events(session.recent, session.ignore_prefixes),
        session.nicks,
        session.rhythm,
        session.has_spoken,
        late,
    )
