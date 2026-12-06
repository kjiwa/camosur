from dataclasses import replace

import pytest

from brain.west_marches import characters, hexmap, loot, sites, town
from brain.west_marches.characters import build
from brain.west_marches.srd import SRD_DIR, Srd

srd = Srd.load(SRD_DIR)


def fighter(**changes):
    return replace(build(srd, "Ada", "Human", "Fighter"), **changes)


def test_bearing_counts_hexes_and_names_the_heading_from_any_origin():
    assert town.bearing((0, 1)) == "1 hex se"
    assert town.bearing((-1, 1), (1, 0)) == "2 hexes w"
    assert town.bearing((1, 0), (1, 0)) == "here"


def test_terms_give_the_bearing_and_the_bounty_in_one_phrase():
    assert town.terms(srd, (0, 1)) == "1 hex se, bounty 200 xp and 700 cp"
    assert town.terms(srd, (-1, 1), (1, 0)) == "2 hexes w, bounty 200 xp and 700 cp"


def test_town_name_is_stable_ascii_and_seed_dependent():
    assert town.name(11) == town.name(11)
    assert town.name(11).isascii()
    assert town.name(11)
    assert len({town.name(seed) for seed in range(50)}) > 10


ACTIONS = {
    "inn": lambda c: town.inn(srd, c),
    "temple": lambda c: town.temple(c),
    "buy": lambda c: town.buy(srd, c, "Torch"),
    "sell": lambda c: town.sell(srd, c, "Torch"),
}


@pytest.mark.parametrize("action", ACTIONS)
def test_actions_refuse_a_pc_on_expedition(action):
    c = fighter(expedition="0001", gear={"Torch": 1}, money=100000)
    with pytest.raises(town.TownError, match="expedition"):
        ACTIONS[action](c)


@pytest.mark.parametrize("action", ACTIONS)
def test_actions_refuse_the_dead(action):
    c = fighter(status=characters.DEAD, gear={"Torch": 1}, money=100000)
    with pytest.raises(town.TownError, match="dead"):
        ACTIONS[action](c)


def test_inn_rests_for_the_price():
    c = fighter(hp=1, money=town.INN_CP + 5)
    rested = town.inn(srd, c)
    assert rested.hp == c.hp_max
    assert rested.money == 5


def test_inn_and_temple_refuse_short_money():
    with pytest.raises(town.TownError, match="afford"):
        town.inn(srd, fighter(money=town.INN_CP - 1))
    with pytest.raises(town.TownError, match="afford"):
        town.temple(fighter(money=town.TEMPLE_CP - 1))


def test_inn_refuses_a_dying_pc():
    with pytest.raises(town.TownError):
        town.inn(srd, fighter(status=characters.DYING, hp=0, money=1000))


def test_temple_heals_to_full_and_stabilises():
    c = fighter(hp=0, status=characters.DYING, death_failures=2, money=town.TEMPLE_CP)
    healed = town.temple(c)
    assert (healed.hp, healed.status, healed.death_failures) == (
        c.hp_max,
        characters.ALIVE,
        0,
    )
    assert healed.money == 0


def test_buy_adds_gear_and_charges_srd_price():
    price = srd.equipment["gear"]["Torch"]["price_cp"]
    c = fighter(gear={}, money=price * 3)
    bought = town.buy(srd, c, "Torch", 2)
    assert bought.gear == {"Torch": 2}
    assert bought.money == price


def test_buy_refuses_unknown_item_short_money_and_bad_quantity():
    c = fighter(money=100000)
    with pytest.raises(town.TownError, match="nothing in town sells"):
        town.buy(srd, c, "Vorpal Blade")
    with pytest.raises(town.TownError, match="afford"):
        town.buy(srd, replace(c, money=0), "Plate armor")
    with pytest.raises(town.TownError, match="quantity"):
        town.buy(srd, c, "Torch", 0)


def test_buying_armor_changes_ac():
    c = fighter(gear={}, money=srd.equipment["armor"]["Plate armor"]["price_cp"])
    c = replace(c, ac=characters.armor_class(srd, c.class_, c.level, c.abilities, {}))
    bought = town.buy(srd, c, "Plate armor")
    assert bought.ac == characters.armor_class(
        srd, c.class_, c.level, c.abilities, bought.gear
    )
    assert bought.ac > c.ac


def test_buying_a_weapon_uses_the_weapon_price():
    price = srd.equipment["weapons"]["Dagger"]["price_cp"]
    bought = town.buy(srd, fighter(gear={}, money=price), "Dagger")
    assert bought.gear == {"Dagger": 1}
    assert bought.money == 0


def test_sell_pays_the_fixed_fraction_and_removes_the_item():
    price = srd.equipment["gear"]["Torch"]["price_cp"]
    c = fighter(gear={"Torch": 1}, money=0)
    sold = town.sell(srd, c, "Torch")
    assert sold.gear == {}
    assert sold.money == price * town.SELL_PERCENT // 100


def test_sell_keeps_the_remainder_and_refuses_what_is_not_held():
    c = fighter(gear={"Torch": 3}, money=0)
    assert town.sell(srd, c, "Torch", 2).gear == {"Torch": 1}
    with pytest.raises(town.TownError, match="carry"):
        town.sell(srd, c, "Torch", 4)
    with pytest.raises(town.TownError, match="carry"):
        town.sell(srd, c, "Dagger")


def test_selling_armor_recomputes_ac():
    c = fighter(gear={"Plate armor": 1})
    c = replace(c, ac=18)
    sold = town.sell(srd, c, "Plate armor")
    assert sold.ac == characters.armor_class(
        srd, c.class_, c.level, c.abilities, sold.gear
    )
    assert sold.ac < 18


def featured(seed):
    return sorted(
        (hexmap.distance((q, r)), (q, r))
        for q in range(-6, 7)
        for r in range(-6, 7)
        if 0 < hexmap.distance((q, r)) <= town.RUMOR_RADIUS
        and hexmap.feature(seed, q, r)
    )


def test_rumors_name_features_nearest_first():
    rumors = town.rumors(5, set())
    assert len(rumors) == 3
    expected = featured(5)[:3]
    for rumor, (distance, (q, r)) in zip(rumors, expected, strict=True):
        feature, n, word, direction = rumor.split()
        assert feature == hexmap.feature(5, q, r)
        assert int(n) == distance
        assert word == "hex" if distance == 1 else "hexes"
        assert direction == hexmap.direction((0, 0), (q, r))
    assert all(r.isascii() for r in rumors)


def test_rumors_skip_discovered_hexes():
    nearest = featured(5)[0][1]
    after = town.rumors(5, {nearest}, count=1)[0]
    _, (q, r) = featured(5)[1]
    assert after.split()[0] == hexmap.feature(5, q, r)


def test_rumors_empty_when_all_discovered():
    assert town.rumors(5, {h for _, h in featured(5)}) == []


def cleared(*hexes):
    return {h: {"stage": len(sites.KINDS)} for h in hexes}


def test_board_offers_the_nearest_features_as_contracts_with_their_site():
    contracts = town.board(5, {}, set())
    assert [c.hex for c in contracts] == [h for _, h in featured(5)[:3]]
    for c in contracts:
        assert c.site == sites.site(5, *c.hex).name
        assert c.goal == f"Clear the {c.site}"
        assert (
            c.bearing
            == town.rumors(5, set(), count=21)[
                [h for _, h in featured(5)].index(c.hex)
            ].split(" ", 1)[1]
        )
        assert c.goal.isascii()


def test_board_counts_what_it_is_asked_for():
    assert len(town.board(5, {}, set(), count=2)) == 2


def test_board_leaves_off_the_hexes_an_open_expedition_targets():
    first, second = (h for _, h in featured(5)[:2])
    offered = [c.hex for c in town.board(5, {}, {first})]
    assert first not in offered
    assert offered[0] == second
    assert len(offered) == 3


def test_board_offers_a_discovered_site_until_it_is_cleared():
    first, second = (h for _, h in featured(5)[:2])
    walked = {first: {"stage": 1}, second: {"stage": len(sites.KINDS)}}
    offered = [c.hex for c in town.board(5, walked, set())]
    assert offered[0] == first
    assert second not in offered


def test_board_never_offers_a_cleared_site():
    every = [h for _, h in featured(5)]
    assert town.board(5, cleared(*every), set()) == []
    assert town.board(5, {}, set(every)) == []


def test_bounty_xp_is_the_srd_xp_of_the_rings_cr_ceiling():
    for hex_ in ((1, 0), (2, 0), (3, 0), (4, 0), (5, 0), (6, 0)):
        ceiling = hexmap.max_cr(hexmap.distance(hex_))
        assert town.bounty(srd, hex_).xp == srd.monster_xp(ceiling)
    assert town.bounty(srd, (1, 0)).xp == 200
    assert town.bounty(srd, (6, 0)).xp == 700


def test_bounty_coin_is_the_mean_of_the_tiers_loot_roll():
    for hex_ in ((1, 0), (3, 0), (5, 0)):
        tier = hexmap.max_cr(hexmap.distance(hex_))
        assert town.bounty(srd, hex_).cp == loot.mean_cp(tier)
    assert town.bounty(srd, (1, 0)).cp == 700


def test_the_town_has_no_bounty():
    with pytest.raises(hexmap.HexError):
        town.bounty(srd, hexmap.TOWN_HEX)
