"""The chattiness levels: the one knob for chiming in, room questions, openers and follow-ups."""

from dataclasses import dataclass

from camosur.brain.config import (
    CHATTINESS_NAMES as NAMES,
)
from camosur.brain.config import (
    DEFAULT_CHATTINESS as DEFAULT,
)
from camosur.brain.config import (
    MAX_CHATTINESS as MAX,
)
from camosur.brain.config import (
    Config,
)
from camosur.brain.config import (
    parse_chattiness as parse,
)


@dataclass(frozen=True)
class Level:
    name: str
    chime: float
    question: float
    opener: float
    engaged: float


LEVELS = (
    Level("silent", 0.0, 0.0, 0.0, 0.0),
    Level("shy", 0.10, 0.30, 0.0, 0.50),
    Level("quiet", 0.20, 0.50, 0.10, 0.60),
    Level("normal", 0.30, 0.70, 0.25, 0.70),
    Level("chatty", 0.45, 0.85, 0.40, 0.80),
    Level("lively", 0.60, 1.0, 0.60, 0.90),
)
assert tuple(lv.name for lv in LEVELS) == NAMES

__all__ = [
    "DEFAULT",
    "LEVELS",
    "MAX",
    "NAMES",
    "Level",
    "describe",
    "label",
    "level",
    "parse",
]


def level(n: int) -> Level:
    return LEVELS[min(max(n, 0), MAX)]


def channel_level(item: dict, config: Config | None = None) -> int:
    if "chattiness" in item:
        return int(item["chattiness"])
    if config is not None:
        return config.default_chattiness_for(item["network"])
    return DEFAULT


def label(n: int) -> str:
    return f"{n} {level(n).name}"


def describe(n: int) -> str:
    current = level(n)
    return (
        f"{label(n)}: chimes in {current.chime:.0%}, "
        f"room questions {current.question:.0%}, "
        f"opens {current.opener:.0%} of sessions, "
        f"follows up {current.engaged:.0%}"
    )
