"""Saying goodbye when a session ends, in the model's words and only after speaking."""

import re

from camosur.brain import LOG, context
from camosur.brain.chat.attendance import engaged
from camosur.brain.chat.presence import PresenceState
from camosur.brain.chat.reply import converse
from camosur.brain.lines import HUMAN_KINDS, chat_events, epoch_of, sk_of
from camosur.brain.turn.session import Session, budget_status

_CLOSING_FAREWELL = re.compile(
    r"(?:^|[.!?,]\s+|\s)(?:good\s*night|night|gn|bye|goodbye|later|cya|see\s+y(?:a|ou)|ttyl|peace(?:\s+out)?|take\s+care|sleep\s+well)[!.\s]*$",
    re.IGNORECASE,
)


def say_farewell(session: Session) -> None:
    """Logs `farewell action=`: say, silent, skip (no model, no speech this session, or
    spending not normal) or error."""
    LOG.info("farewell action=%s", farewell_action(session))


def _has_human_line(session: Session) -> bool:
    since = PresenceState.from_item(
        session.store.presence(session.network), session.app.config.zone
    ).since
    if since is None:
        return False
    floor = since.timestamp()
    return any(
        not event.get("self")
        and event.get("kind") in HUMAN_KINDS
        and epoch_of(event["sk"]) >= floor
        for event in chat_events(session.recent, session.ignore_prefixes)
    )


def _already_said_goodbye(session: Session) -> bool:
    lines = [
        e
        for e in chat_events(session.recent, session.ignore_prefixes)
        if e.get("kind") in HUMAN_KINDS
    ]
    if not lines:
        return False
    last = max(lines, key=sk_of)
    return bool(last.get("self")) and bool(
        _CLOSING_FAREWELL.search(last.get("text", ""))
    )


def farewell_action(session: Session) -> str:
    """A farewell is optional: any failure is logged and the tick goes on."""
    if (
        session.app.config.offline
        or not engaged(session)
        or not _has_human_line(session)
        or _already_said_goodbye(session)
        or budget_status(session) != "normal"
    ):
        return "skip"
    try:
        return "say" if converse(session, [], cue=context.FAREWELL) else "silent"
    except Exception:  # noqa: BLE001 - an optional farewell must not stop other channels
        LOG.warning("farewell failed", exc_info=True)
        return "error"
