from dataclasses import replace
from fractions import Fraction

import pytest

from camosur.brain.tests.test_west_marches_tools import (
    ANY_DIE,
    at_site,
    explore,
    make,
    pc,
)
from camosur.brain.tests.west_marches_support import SRD, ScriptedRng
from camosur.brain.west_marches import encounters, hexmap, rules, tools
from camosur.brain.west_marches.characters import build

MODERATE = (50, 100, 150, 250, 500)
SOLO_LEVEL_ONE = {
    "Kobold": 2,
    "Goblin": 1,
    "Giant Rat": 2,
    "Jackal": 2,
    "Wolf": 1,
    "Skeleton": 1,
    "Zombie": 1,
    "Bandit": 2,
    "Cultist": 2,
}


class Seeded:
    """A deterministic rng that walks every draw of a die."""

    def __init__(self, seed):
        import random

        self.rng = random.Random(seed)

    def randint(self, low, high):
        return self.rng.randint(low, high)


def test_srd_loads_the_xp_budget_per_character():
    budget = SRD.encounters["budget"]
    assert budget["low"] == [50, 100, 150, 250, 500]
    assert budget["moderate"] == [75, 150, 225, 375, 750]
    assert budget["high"] == [100, 200, 400, 500, 1100]


@pytest.mark.parametrize("ring", range(1, 7))
@pytest.mark.parametrize("party", range(1, 6))
def test_a_fresh_draw_fits_the_budget_and_the_crowd_cap(ring, party):
    level = hexmap.max_cr(ring)
    budget = SRD.encounters["budget"]["moderate"][level - 1] * party
    seen = set()
    for seed in range(200):
        name, count = encounters.foes(SRD, ring, party, Seeded(seed))
        monster = SRD.monsters[name]
        seen.add(name)
        assert Fraction(monster["cr"]) <= level
        assert 1 <= count <= 2 * party
        assert monster["xp"] * count <= budget or count == 1
    assert seen


def test_the_cheapest_monster_stands_alone_when_none_is_affordable():
    ghost = {"xp": 1_000_000, "cr": "1"}
    poor = replace(SRD, monsters={"Dragon": ghost, "Wyrm": {**ghost, "xp": 2_000_000}})
    assert encounters.foes(poor, 1, 1, Seeded(1)) == ("Dragon", 1)


def test_a_named_kind_is_kept_and_recounted_from_the_party():
    assert encounters.foes(SRD, 1, 1, Seeded(1), kind="Goblin") == ("Goblin", 1)
    assert encounters.foes(SRD, 1, 3, Seeded(1), kind="Goblin") == ("Goblin", 4)
    assert encounters.foes(SRD, 1, 1, Seeded(1), kind="Giant Spider") == (
        "Giant Spider",
        1,
    )


def test_a_solo_level_one_draw_in_ring_one_is_one_of_these():
    seen = {encounters.foes(SRD, 1, 1, Seeded(s)) for s in range(500)}
    assert dict(seen) == SOLO_LEVEL_ONE


def test_the_second_challenge_at_a_site_yields_the_same_kind():
    t = at_site(rng=Seeded(3), stage=1)
    first, _, ok, _ = explore(t)
    assert ok
    kind = first.hexes[first.expedition.hex]["guardian"]
    assert {f["name"] for f in first.expedition.foes} == {kind}
    walked = replace(
        first,
        expedition=replace(first.expedition, foes=(), spent=()),
        hexes={first.expedition.hex: {**first.hexes[first.expedition.hex], "stage": 1}},
        rng=Seeded(4),
        acted={},
    )
    second, _, ok, _ = explore(walked)
    assert ok and {f["name"] for f in second.expedition.foes} == {kind}


def test_a_revisit_recounts_from_the_party_at_hand():
    t = at_site(rng=Seeded(5), stage=1)
    item = {**t.hexes[t.expedition.hex], "guardian": "Goblin"}
    solo = replace(t, hexes={t.expedition.hex: item}, pcs={"ada": pc()})
    after, _, ok, _ = explore(solo)
    assert ok and [f["name"] for f in after.expedition.foes] == ["Goblin"]
    pair = replace(t, hexes={t.expedition.hex: item})
    after, _, ok, _ = explore(pair)
    assert ok and len(after.expedition.foes) == 3


def test_an_encounter_draws_for_the_living_and_stores_no_guardian():
    t = make(Seeded(6), here=(1, 0))
    after, _, ok = tools.run(t, "encounter", {})[:3]
    assert ok and after.hexes == {}


SPIDER = {"id": "giant-spider-1", "name": "Giant Spider", "hp": 26, "hp_max": 26}


def bite(rolls):
    target = replace(build(SRD, "Ada", "Human", "Fighter"), hp=40, hp_max=40)
    return rules.monster_attack(
        SRD, "Giant Spider", "Bite", target, ScriptedRng(*rolls, sides=ANY_DIE)
    )


def test_a_spider_bite_poisons_in_full_on_a_failed_save():
    result = bite((15, 4, 2, 3, 5))
    assert result.damage.total == 7
    assert not result.rider.save.success and result.rider.save.dc == 11
    assert (result.rider.damage.total, result.rider.damage.damage_type) == (8, "poison")


def test_a_spider_bite_poison_is_halved_on_a_successful_save():
    result = bite((15, 4, 15, 3, 5))
    assert result.rider.save.success
    assert result.rider.damage.total == 4


def test_a_missed_bite_rolls_no_rider():
    assert bite((1,)).rider is None


def test_the_ledger_shows_the_save_and_both_damages():
    tough = {"ada": pc(hp=40, hp_max=40)}
    t = make(ScriptedRng(15, 4, 2, 3, 5, sides=ANY_DIE), pcs=tough, foes=(SPIDER,))
    args = {"foe": "giant-spider-1", "attack": "Bite", "pc": "ada"}
    after, line, ok = tools.run(t, "foe_attack", args)[:3]
    assert (
        ok and ", 7 piercing; ada con save: d20 2+4=6 vs DC 11: fail, 8 poison;" in line
    )
    assert after.pcs["ada"].hp == 40 - 15


def test_a_stored_guardian_missing_from_the_srd_is_redrawn_and_stored():
    t = at_site(rng=Seeded(5), stage=1)
    item = {**t.hexes[t.expedition.hex], "guardian": "no-such-monster"}
    after, _, ok, _ = explore(replace(t, hexes={t.expedition.hex: item}))
    kind = after.hexes[after.expedition.hex]["guardian"]
    assert ok and kind in SRD.monsters
    assert {f["name"] for f in after.expedition.foes} == {kind}
