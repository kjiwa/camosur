"""The site a feature hex holds: a name and three stages, derived from the seed."""

import hashlib
from dataclasses import dataclass

from camosur.brain.west_marches import hexmap

KINDS = ("approach", "challenge", "sanctum")
ADJECTIVES = (
    "Ashen",
    "Hollow",
    "Sunken",
    "Gilded",
    "Broken",
    "Silent",
    "Crooked",
    "Forgotten",
    "Weeping",
    "Iron",
    "Pale",
    "Drowned",
)
STAGES = {
    "ruins": ("a tumbled gatehouse", "the guarded hall", "the buried vault"),
    "cave": ("a narrow mouth", "the bone-strewn dark", "the deep chamber"),
    "shrine": ("an overgrown path", "the defiled nave", "the hidden altar"),
    "tower": ("a crumbling stair", "the garrison floor", "the topmost room"),
    "lair": ("a trampled track", "the nesting ground", "the hoard"),
}
SEVERITY_DC = {1: 10, 2: 15, 3: 20}
# SRD 5.1, Traps, Damage Severity by Level: (highest level, dice for setback/dangerous/deadly)
HAZARD_DICE = (
    (4, ("1d10", "2d10", "4d10")),
    (10, ("2d10", "4d10", "10d10")),
    (16, ("4d10", "10d10", "18d10")),
    (20, ("10d10", "18d10", "24d10")),
)


@dataclass(frozen=True)
class Site:
    name: str
    stages: tuple[str, str, str]


def site(seed: int, q: int, r: int) -> Site | None:
    kind = hexmap.feature(seed, q, r)
    if kind is None:
        return None
    digest = hashlib.blake2b(f"site:{seed}:{q}:{r}".encode(), digest_size=1).digest()
    return Site(
        f"{ADJECTIVES[digest[0] % len(ADJECTIVES)]} {kind.title()}", STAGES[kind]
    )


def cleared(item: dict | None) -> bool:
    """Whether a stored hex item holds a site walked to its end; None is an unseen hex."""
    return item is not None and item["stage"] >= len(KINDS)


def dc(severity: int) -> int:
    return SEVERITY_DC[severity]


def hazard(level: int, severity: int) -> str:
    for highest, dice in HAZARD_DICE:
        if level <= highest:
            return dice[severity - 1]
    raise ValueError(f"no hazard damage for level {level}")
