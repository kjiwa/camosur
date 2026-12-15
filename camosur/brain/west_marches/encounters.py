"""Foes fitted to a ring and a party by the SRD 5.2.1 XP budget."""

from fractions import Fraction

from camosur.brain.west_marches import hexmap
from camosur.brain.west_marches.srd import Srd

DIFFICULTY = "moderate"
# SRD 5.2.1 p.202, Combat Encounters step 3: past two creatures per character, use weaker ones.
CROWD_PER_PC = 2


def _within(srd: Srd, ring: int) -> dict:
    ceiling = hexmap.max_cr(ring)
    return {n: m for n, m in srd.monsters.items() if Fraction(m["cr"]) <= ceiling}


def foes(srd: Srd, ring: int, party: int, rng, kind: str | None = None) -> tuple:
    """A monster name and how many of it, spending the ring's budget for `party` characters
    without going over (SRD 5.2.1 p.202: XP Budget per Character x characters), except that
    a lone foe is fielded when even the cheapest eligible monster exceeds it. The ring's
    tier stands for the party level. `kind` keeps a monster already chosen."""
    party = max(1, party)
    level = hexmap.max_cr(ring)
    budget = srd.encounters["budget"][DIFFICULTY][level - 1] * party
    monsters = _within(srd, ring)
    if kind is None:
        pool = sorted(n for n, m in monsters.items() if m["xp"] <= budget)
        cheapest = min(monsters, key=lambda n: (monsters[n]["xp"], n))
        kind = pool[rng.randint(1, len(pool)) - 1] if pool else cheapest
    cost = max(1, srd.monsters[kind]["xp"])
    return kind, max(1, min(budget // cost, CROWD_PER_PC * party))
