from dataclasses import replace
from random import Random

from brain.west_marches import characters, dice, loot
from brain.west_marches.characters import build
from brain.west_marches.srd import SRD_DIR, Srd

srd = Srd.load(SRD_DIR)


def party(*names, **changes):
    return {n: replace(build(srd, n, "Human", "Fighter"), **changes) for n in names}


def test_a_tier_pays_its_dice_times_the_coin_unit():
    for tier, notation in loot.LOOT_DICE.items():
        rng = Random(tier)
        expected = dice.roll(dice.parse(notation), Random(tier)).total * loot.LOOT_CP
        assert loot.roll_cp(tier, rng) == expected


def test_the_mean_of_a_tier_is_the_mean_of_its_dice():
    assert {t: loot.mean_cp(t) for t in loot.LOOT_DICE} == {1: 700, 2: 1400, 3: 2100}
    for tier in loot.LOOT_DICE:
        rolls = [loot.roll_cp(tier, Random(n)) for n in range(4000)]
        assert abs(sum(rolls) / len(rolls) - loot.mean_cp(tier)) < loot.LOOT_CP


def test_share_splits_among_the_living_and_the_first_takes_the_remainder():
    pcs = party("ada", "bob", "cy", money=10)
    pcs["bob"] = replace(pcs["bob"], status=characters.DEAD)
    split = loot.share(pcs, 101)
    assert (split.each, split.heirs) == (50, 2)
    assert split.pcs["ada"].money == 10 + 51
    assert split.pcs["bob"].money == 10
    assert split.pcs["cy"].money == 10 + 50
    assert pcs["ada"].money == 10


def test_share_with_nobody_alive_pays_nothing():
    pcs = party("ada", status=characters.DEAD, money=3)
    split = loot.share(pcs, 500)
    assert (split.each, split.heirs) == (0, 0)
    assert split.pcs == pcs
