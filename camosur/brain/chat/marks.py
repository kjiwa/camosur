"""Chat-specific marks: opened, caught up on, and asked."""

from camosur.brain import outbox
from camosur.brain.lines import names
from camosur.brain.transport import display_name as nick_of
from camosur.brain.turn.session import Session

OPENED = "opened"
CAUGHT_UP = "caught_up"
HUSHED = "hushed"


def mark_session(session: Session, key: str) -> None:
    """Records that `key` was done in this session of the channel; without `since` there is no session."""
    since = session.store.presence(session.network).get("since")
    if since and not done(session, key):
        session.pk_state[key] = since
        session.store.update_pk_state(session.pk, {key: since})


def done(session: Session, key: str) -> bool:
    """True when `key` was done in this session, or when there is no session to do it in."""
    since = session.store.presence(session.network).get("since")
    return not since or session.pk_state.get(key) == since


def mark_hushed(session: Session, sk: str) -> None:
    """Records that camosur backed off at the line `sk` for this session of the channel.
    A private message is never hushed."""
    since = session.store.presence(session.network).get("since")
    if since and not session.is_dm:
        session.pk_state[HUSHED] = {"since": since, "sk": sk}
        session.store.update_pk_state(session.pk, {HUSHED: session.pk_state[HUSHED]})


def mark_asked(session: Session, lines: list[outbox.Line]) -> None:
    text = " ".join(x.text for x in lines)
    for handle, seen in session.seens.items():
        nick = nick_of(seen["prefix"])
        if seen.get("asked") != session.today and names(text, (nick,)):
            seen["asked"] = session.today
            session.store.put_seen(handle, session.network, seen)
