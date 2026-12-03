"""The turn log line."""

from typing import NamedTuple

from brain import LOG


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
