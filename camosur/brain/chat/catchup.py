"""Remarking, once per session and channel, on something said while camosur was away."""

from camosur.brain import LOG, context
from camosur.brain.chat import chattiness
from camosur.brain.chat.log import Turn, record_turn
from camosur.brain.chat.marks import CAUGHT_UP, mark_session
from camosur.brain.chat.policy import missed, room_question
from camosur.brain.chat.reply import PENDING_LINES, converse
from camosur.brain.chat.stance import speaker_stance
from camosur.brain.config import CatchUp
from camosur.brain.lines import epoch_of
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold
from camosur.brain.turn.session import Session


def catch_up(session: Session) -> None:
    """Rolls once to remark on the best-scored line missed while away; the roll is never repeated."""
    mark_session(session, CAUGHT_UP)
    lines = [e for e in missed(session) if not speaker_stance(session, e).distant]
    if not lines:
        return
    index, value = best(lines, session.now, session.app.config.catchup)
    focus = burst(lines, index)
    level = chattiness.level(session.chattiness)
    base = level.question if room_question(session, focus[-1]) else level.chime
    record_turn(
        session,
        "catchup",
        len(focus),
        0,
        _roll(session, focus, base * value),
        anchor_sk=focus[-1]["sk"],
    )


def score(age: float, lines_after: int, halves: CatchUp) -> float:
    """1 for a line just said, halved every `age_half_life_hours` and `lines_half_life` later lines."""
    return 0.5 ** (age / (halves.age_half_life_hours * 3600)) * 0.5 ** (
        lines_after / halves.lines_half_life
    )


def best(lines: list[dict], now: float, halves: CatchUp) -> tuple[int, float]:
    """The index and score of the highest-scored of `lines`, oldest first; the newest on a tie."""
    scores = [
        score(now - epoch_of(e["sk"]), len(lines) - 1 - i, halves)
        for i, e in enumerate(lines)
    ]
    index = max(range(len(scores)), key=lambda i: (scores[i], i))
    return index, scores[index]


def burst(lines: list[dict], index: int) -> list[dict]:
    """The author's consecutive lines ending at `lines[index]`, at most the last `PENDING_LINES`."""
    start = index
    while start > 0 and _by_same(lines[start - 1], lines[index]):
        start -= 1
    return lines[max(start, index + 1 - PENDING_LINES) : index + 1]


def _by_same(a: dict, b: dict) -> bool:
    return casefold(nick_of(a["source"])) == casefold(nick_of(b["source"]))


def _roll(session: Session, focus: list[dict], chance: float) -> Turn:
    """A catch-up is optional: any failure is logged and the tick goes on."""
    if session.app.rng.random() >= chance:
        return Turn("pass", chance)
    try:
        queued = converse(session, focus, cue=context.CATCHUP)
    except Exception:  # noqa: BLE001 - an optional remark must not stop other channels
        LOG.warning("catch-up failed", exc_info=True)
        return Turn("error", chance)
    return Turn("catchup", chance, len(queued or []))
