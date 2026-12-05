"""Loot: the coins a search pays by hex tier, and their split among the living."""

from collections.abc import Mapping
from dataclasses import replace
from random import Random
from typing import NamedTuple

from brain.west_marches import dice
from brain.west_marches.characters import DEAD, Character

LOOT_DICE = {1: "2d6", 2: "4d6", 3: "6d6"}
LOOT_CP = 100


class Split(NamedTuple):
    pcs: dict[str, Character]
    each: int
    heirs: int


def roll_cp(tier: int, rng: Random) -> int:
    return dice.roll(dice.parse(LOOT_DICE[tier]), rng).total * LOOT_CP


def mean_cp(tier: int) -> int:
    rolled = dice.parse(LOOT_DICE[tier])
    return (rolled.count * (rolled.sides + 1) + 2 * rolled.bonus) * LOOT_CP // 2


def share(pcs: Mapping[str, Character], total: int) -> Split:
    """`pcs` with `total` cp split among the living; the first takes the remainder."""
    living = [h for h, c in pcs.items() if c.status != DEAD]
    if not living:
        return Split(dict(pcs), 0, 0)
    each, extra = divmod(total, len(living))
    paid = {
        h: replace(pcs[h], money=pcs[h].money + each + (extra if i == 0 else 0))
        for i, h in enumerate(living)
    }
    return Split({**pcs, **paid}, each, len(living))
