"""Chat-specific marks: opened, caught up on, and asked."""

from camosur.brain import outbox
from camosur.brain.lines import HUMAN_KINDS, chat_events, is_own, names
from camosur.brain.transport import display_name as nick_of
from camosur.brain.turn.people import resolve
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


def mark_hushed(session: Session, sk: str, by: str = "") -> None:
    """Records that camosur backed off at the line `sk` for this session of the channel,
    and the handle `by` who told it to. A private message is never hushed."""
    since = session.store.presence(session.network).get("since")
    if since and not session.is_dm:
        mark = {"since": since, "sk": sk, **({"by": by} if by else {})}
        session.pk_state[HUSHED] = mark
        session.store.update_pk_state(session.pk, {HUSHED: mark})


def live_hush(session: Session) -> dict | None:
    """The hushed mark of this session of the channel, if there is one."""
    mark = session.pk_state.get(HUSHED)
    since = session.store.presence(session.network).get("since")
    if session.is_dm or not mark or mark.get("since") != since:
        return None
    return mark


def hushed(session: Session) -> bool:
    """True when camosur backed off in this session and no line has named it since."""
    mark = live_hush(session)
    return mark is not None and not named_since(session, mark["sk"])


def _speaker(session: Session, event: dict) -> str:
    return resolve(session, event["source"], account=event.get("account")).handle


def named_since(session: Session, sk: str, by: str = "") -> bool:
    """True when a line after `sk` names camosur, from `by` when given."""
    return any(
        e["sk"] > sk
        and e["kind"] in HUMAN_KINDS
        and not is_own(
            e, session.app.config, session.network, extra_nicks=session.nicks
        )
        and names(e["text"], session.nicks)
        and (not by or _speaker(session, e) == by)
        for e in chat_events(session.recent, session.ignore_prefixes)
    )


def mark_asked(session: Session, lines: list[outbox.Line]) -> None:
    text = " ".join(x.text for x in lines)
    for handle, seen in session.seens.items():
        nick = nick_of(seen["prefix"])
        if seen.get("asked") != session.today and names(text, (nick,)):
            seen["asked"] = session.today
            session.store.put_seen(handle, session.network, seen)
