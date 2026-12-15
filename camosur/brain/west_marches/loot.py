"""Loot: the coins a search pays by hex tier, and their split among the living."""

from collections.abc import Mapping
from dataclasses import replace
from random import Random
from typing import NamedTuple

from camosur.brain.west_marches import dice
from camosur.brain.west_marches.characters import DEAD, Character, shares

LOOT_DICE = {1: "2d6", 2: "4d6", 3: "6d6"}
LOOT_CP = 100


class Split(NamedTuple):
    pcs: dict[str, Character]
    each: int
    heirs: int
    half: int
    hired: int


def roll_cp(tier: int, rng: Random) -> int:
    return dice.roll(dice.parse(LOOT_DICE[tier]), rng).total * LOOT_CP


def mean_cp(tier: int) -> int:
    rolled = dice.parse(LOOT_DICE[tier])
    return (rolled.count * (rolled.sides + 1) + 2 * rolled.bonus) * LOOT_CP // 2


def share(pcs: Mapping[str, Character], total: int) -> Split:
    """`pcs` with `total` cp split by shares among the living; the first takes the
    remainder."""
    living = {h: c for h, c in pcs.items() if c.status != DEAD}
    whole = sum(map(shares, living.values()))
    cuts = {h: total * shares(c) // whole for h, c in living.items()}
    extra = total - sum(cuts.values())
    paid = {
        h: replace(c, money=c.money + cuts[h] + (extra if i == 0 else 0))
        for i, (h, c) in enumerate(living.items())
    }
    players = [cuts[h] for h, c in living.items() if c.hirer is None]
    hired = [cuts[h] for h, c in living.items() if c.hirer is not None]
    return Split(
        {**pcs, **paid},
        max(players, default=0),
        len(players),
        max(hired, default=0),
        len(hired),
    )
