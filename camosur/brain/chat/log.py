"""The turn log line."""

from typing import NamedTuple

from camosur.brain import LOG
from camosur.brain.turn.session import Session


class Turn(NamedTuple):
    action: str
    chance: float | None = None
    said: int | None = None


def log_turn(
    kind: str, heard: int, addressed: int, turn: Turn, others: int = 0
) -> None:
    chance = "" if turn.chance is None else f" chance={turn.chance:.2f}"
    said = "" if turn.said is None else f" said={turn.said}"
    other = f" others={others}" if others else ""
    LOG.info(
        "turn kind=%s heard=%d addressed=%d%s action=%s%s%s",
        kind,
        heard,
        addressed,
        other,
        turn.action,
        chance,
        said,
    )


def record_turn(
    session: Session,
    kind: str,
    heard: int,
    addressed: int,
    turn: Turn,
    others: int = 0,
    anchor_sk: str = "",
) -> None:
    """Logs the turn and stores it beside the lines it read; `anchor_sk` is the newest of them."""
    log_turn(kind, heard, addressed, turn, others)
    session.store.put_turn(
        session.pk,
        session.now,
        {
            "kind": kind,
            "heard": heard,
            "addressed": addressed,
            "others": others,
            "action": turn.action,
            **({} if turn.chance is None else {"chance": turn.chance}),
            **({} if turn.said is None else {"said": turn.said}),
            "anchor_sk": anchor_sk,
        },
    )
