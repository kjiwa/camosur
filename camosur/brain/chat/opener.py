"""Starting a conversation in a quiet room, once per session and channel."""

import re
from collections.abc import Sequence

from camosur.brain import LOG, context
from camosur.brain.chat import chattiness
from camosur.brain.chat.marks import OPENED, done, mark_session
from camosur.brain.chat.reply import converse
from camosur.brain.lines import HUMAN_KINDS, chat_events, epoch_of, is_own, sk_of
from camosur.brain.turn.session import Session
from camosur.shared.keys import iso

OPENER_QUIET_SECONDS = 3600
# Matches camosur.brain.reflect.stats.WINDOW_DAYS and revise.DUE_DAYS.
OPENER_WINDOW_DAYS = 14
OPENER_WINDOW_SECONDS = OPENER_WINDOW_DAYS * 86400
# CloudWatch /camosur/relay 2026-11-23..12-03: 0.54 opens/d normal (~7.5/14d), 1.29/d lively (~10/8d).
OPENER_HISTORY_LIMIT = 10
OPENER_INTEREST_SEEDS = 2

_WORD = re.compile(r"[a-z0-9]{4,}")
_STOPWORDS = frozenset(
    {
        "about",
        "days",
        "dials",
        "especially",
        "from",
        "into",
        "longer",
        "reminisces",
        "that",
        "their",
        "them",
        "they",
        "this",
        "with",
    }
)


def open_conversation(session: Session) -> None:
    """Once per session and channel, rolls to start a conversation in a quiet room."""
    chance = chattiness.level(session.chattiness).opener
    if not chance or not opener_due(session):
        return
    mark_session(session, OPENED)
    LOG.info("opener chance=%.2f action=%s", chance, roll_opener(session, chance))


def least_recent_interests(
    interests: tuple[str, ...],
    history: Sequence[dict],
    count: int = OPENER_INTEREST_SEEDS,
) -> tuple[str, ...]:
    """Picks `count` interests used least recently in `history` (by seeds or keywords)."""
    if not interests or count <= 0:
        return ()
    ranked: list[tuple[int, int, str]] = []
    for idx, interest in enumerate(interests):
        folded = interest.casefold()
        keywords = frozenset(_WORD.findall(folded)) - _STOPWORDS
        last_used = -1
        for pos, entry in enumerate(history):
            seeds = {str(s).casefold() for s in entry.get("seeds", ())}
            words = set(_WORD.findall(str(entry.get("text", "")).casefold()))
            if folded in seeds or (keywords & words):
                last_used = pos
        ranked.append((last_used, idx, interest))
    ranked.sort()
    return tuple(text for _, _, text in ranked[:count])


def roll_opener(session: Session, chance: float) -> str:
    """An opener is optional: any failure is logged and the tick goes on."""
    if session.app.rng.random() >= chance:
        return "pass"
    try:
        history = session.store.recent_openers(
            session.pk,
            iso(session.now - OPENER_WINDOW_SECONDS),
            OPENER_HISTORY_LIMIT,
        )
        seeds = least_recent_interests(session.app.persona.interests, history)
        room_note = session.store.room_note(session.pk)
        out = converse(
            session,
            [],
            cue=context.OPENER,
            room_note=room_note,
            recent_openers=[str(h.get("text", "")) for h in history],
            interest_seeds=seeds,
        )
        if out:
            session.store.put_opener(
                session.pk,
                session.now,
                " ".join(line.text for line in out),
                seeds=seeds,
                expires=int(session.now) + OPENER_WINDOW_SECONDS,
            )
            return "open"
        return "silent"
    except Exception:  # noqa: BLE001 - an optional opener must not stop other channels
        LOG.warning("opener failed", exc_info=True)
        return "error"


def opener_due(session: Session) -> bool:
    """True before this session's roll, when the room's last line is old and not camosur's."""
    if done(session, OPENED):
        return False
    lines = [
        e
        for e in chat_events(session.recent, session.ignore_prefixes)
        if e["kind"] in HUMAN_KINDS
    ]
    if not lines:
        return True
    last = max(lines, key=sk_of)
    quiet = session.now - epoch_of(last["sk"]) >= OPENER_QUIET_SECONDS
    return quiet and not is_own(
        last, session.app.config, session.network, extra_nicks=session.nicks
    )
