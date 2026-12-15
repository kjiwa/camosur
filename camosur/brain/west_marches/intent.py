"""Reads a travel line ("go sw", "flee", "return to town") into the hex headings it names."""

import re

from camosur.brain.west_marches import hexmap

VERBS = frozenset(
    {"go", "move", "head", "walk", "travel", "return", "flee", "retreat", "run"}
)
HOMEWARD = frozenset({"return", "flee", "retreat"})
HOME_WORDS = frozenset({"town", "home"})
AXES = {"north": ("nw", "ne"), "south": ("sw", "se")}
PRONOUNS = frozenset({"i", "we", "let's", "lets"})
FILLER = frozenset({"to", "toward", "towards", "the", "back", "now"})
WORDS = re.compile(r"[a-z']+")


def move_intent(text: str, here: tuple) -> tuple[str, ...] | None:
    """One heading to move by, two when the line names due north or south, None when the
    line is not a plain travel order."""
    words = [
        w for w in WORDS.findall(text.lower().replace("-", "")) if w not in PRONOUNS
    ]
    if not words or words[0] not in VERBS:
        return None
    verb, rest = words[0], [w for w in words[1:] if w not in FILLER]
    if not rest:
        return _homeward(here) if verb in HOMEWARD else None
    target = "".join(rest)
    if target in HOME_WORDS:
        return _homeward(here)
    if target in AXES:
        return AXES[target]
    found = hexmap.heading(target)
    return (found,) if found else None


def _homeward(here: tuple) -> tuple[str, ...] | None:
    if here == hexmap.TOWN_HEX:
        return None
    return (hexmap.direction(here, hexmap.TOWN_HEX),)
