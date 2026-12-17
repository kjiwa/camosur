"""Who a line is for, as camosur takes it."""

from camosur.brain.chat.stance import speaker_stance
from camosur.brain.lines import ROOM, SELF, Audience, audience, chat_events, names
from camosur.brain.turn.session import Session


def audience_of(session: Session, event: dict) -> Audience:
    """`lines.audience`, except that every line of a private message is for camosur and
    a line from a distant person that does not name camosur is for the room."""
    if session.is_dm:
        return Audience(SELF)
    found = audience(
        event,
        chat_events(session.recent, session.ignore_prefixes),
        session.nicks,
        session.rhythm,
        session.has_spoken,
    )
    if (
        found.kind != ROOM
        and not names(event["text"], session.nicks)
        and speaker_stance(session, event).distant
    ):
        return Audience(ROOM)
    return found
