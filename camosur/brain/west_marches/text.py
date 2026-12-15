"""What the host decides about a player's words: whether they name someone, and how a
command is typed."""

from collections.abc import Callable
from typing import NamedTuple


class TextPolicy(NamedTuple):
    names_someone: Callable[[str], bool]
    command: Callable[..., str]
