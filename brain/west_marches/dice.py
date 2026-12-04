"""Dice notation and rolls over an injected random.Random."""

import re
from random import Random
from typing import NamedTuple

SIDES = (4, 6, 8, 10, 12, 20, 100)
MAX_COUNT = 100
MODES = ("normal", "advantage", "disadvantage")
FORM = "NdM+K with N 1-100, M one of 4, 6, 8, 10, 12, 20, 100, and an optional +K or -K"
PATTERN = re.compile(r"(\d*)d(\d+)([+-]\d+)?")


class DiceError(ValueError):
    pass


class Dice(NamedTuple):
    count: int
    sides: int
    bonus: int


class Roll(NamedTuple):
    total: int
    rolls: tuple[int, ...]


class D20(NamedTuple):
    rolls: tuple[int, ...]
    kept: int


def parse(text: str) -> Dice:
    match = PATTERN.fullmatch(text)
    if not match:
        raise DiceError(f"bad dice {text!r}: use {FORM}")
    count = int(match[1] or 1)
    sides = int(match[2])
    if not 1 <= count <= MAX_COUNT or sides not in SIDES:
        raise DiceError(f"bad dice {text!r}: use {FORM}")
    return Dice(count, sides, int(match[3] or 0))


def roll(dice: Dice, rng: Random) -> Roll:
    rolls = tuple(rng.randint(1, dice.sides) for _ in range(dice.count))
    return Roll(sum(rolls) + dice.bonus, rolls)


def d20(rng: Random, mode: str = "normal") -> D20:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    rolls = tuple(rng.randint(1, 20) for _ in range(1 if mode == "normal" else 2))
    kept = min(rolls) if mode == "disadvantage" else max(rolls)
    return D20(rolls, kept)
