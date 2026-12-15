import json
from dataclasses import asdict, replace

import pytest

from camosur.brain.tests.west_marches_support import ScriptedRng
from camosur.brain.west_marches import rules
from camosur.brain.west_marches.characters import build, uses_max
from camosur.brain.west_marches.srd import SRD_DIR, Srd

srd = Srd.load(SRD_DIR)


def fighter(race="Human", **changes):
    return replace(build(srd, "Ada", race, "Fighter"), **changes)


def rogue(**changes):
    return replace(build(srd, "Bo", "Human", "Rogue"), **changes)


def wizard(**changes):
    return replace(build(srd, "Cy", "Human", "Wizard"), **changes)


def cleric(**changes):
    return replace(build(srd, "Di", "Human", "Cleric"), **changes)


def test_modifier_and_proficiency():
    assert [rules.modifier(s) for s in (1, 8, 9, 10, 11, 15, 20)] == [
        -5,
        -1,
        -1,
        0,
        0,
        2,
        5,
    ]
    assert [rules.proficiency(srd, fighter(level=n)) for n in range(1, 6)] == [
        2,
        2,
        2,
        2,
        3,
    ]


def test_ability_check_has_no_proficiency():
    result = rules.check(srd, rogue(), "str", ScriptedRng(10))
    assert (result.bonus, result.total, result.success) == (-1, 9, None)


def test_save_adds_proficiency_only_for_class_saves():
    assert rules.save(srd, fighter(), "con", ScriptedRng(10)).total == 10 + 2 + 2
    assert rules.save(srd, fighter(), "dex", ScriptedRng(10)).total == 10 + 2
    assert rules.save(srd, fighter(level=5), "str", ScriptedRng(10)).total == 10 + 3 + 3


def test_skill_check_uses_the_mapped_ability_and_proficiency():
    assert rules.check(srd, fighter(), "Athletics", ScriptedRng(10)).total == 15
    assert rules.check(srd, fighter(), "Acrobatics", ScriptedRng(10)).total == 12
    assert rules.check(srd, fighter(level=5), "Athletics", ScriptedRng(10)).total == 16


def test_expertise_doubles_proficiency():
    assert rules.check(srd, rogue(), "Stealth", ScriptedRng(10)).total == 10 + 3 + 4
    assert rules.check(srd, rogue(), "Acrobatics", ScriptedRng(10)).total == 10 + 3 + 2
    assert rules.check(srd, rogue(), "Perception", ScriptedRng(10)).total == 10 + 2 + 2


def test_racial_skill_is_proficient():
    elf = replace(build(srd, "Ed", "High Elf", "Wizard"))
    assert rules.check(srd, elf, "Perception", ScriptedRng(10)).total == 10 + 1 + 2


def test_check_dc_and_mode():
    result = rules.check(
        srd, fighter(), "Athletics", ScriptedRng(3, 12), "advantage", dc=17
    )
    assert (result.kept, result.total, result.success) == (12, 17, True)
    assert (
        rules.check(srd, fighter(), "Athletics", ScriptedRng(10), dc=16).success
        is False
    )


def test_unknown_check_or_save_is_refused():
    with pytest.raises(rules.RulesError, match="skill"):
        rules.check(srd, fighter(), "Juggling", ScriptedRng(10))
    with pytest.raises(rules.RulesError, match="str"):
        rules.save(srd, fighter(), "luck", ScriptedRng(10))


def test_every_skill_maps_to_an_ability():
    assert len(rules.SKILLS) == 18
    assert set(rules.SKILLS.values()) <= set(rules.ABILITIES)


def test_attack_hits_misses_and_crits():
    assert rules.attack(srd, fighter(), "Longsword", ScriptedRng(10), 15).hit
    assert not rules.attack(srd, fighter(), "Longsword", ScriptedRng(9), 15).hit
    low = rules.attack(srd, fighter(), "Longsword", ScriptedRng(1), 1)
    assert not low.hit and not low.crit
    top = rules.attack(srd, fighter(), "Longsword", ScriptedRng(20), 30)
    assert top.hit and top.crit


def test_champion_crits_on_19_from_level_3():
    assert rules.attack(srd, fighter(level=3), "Longsword", ScriptedRng(19), 30).crit
    assert not rules.attack(
        srd, fighter(level=2), "Longsword", ScriptedRng(19), 30
    ).crit
    assert not rules.attack(srd, rogue(level=3), "Rapier", ScriptedRng(19), 30).crit


def test_attack_ability_and_proficiency():
    assert rules.attack(srd, fighter(), "Longsword", ScriptedRng(10), 1).bonus == 5
    assert (
        rules.attack(srd, fighter(), "Crossbow, light", ScriptedRng(10), 1).bonus == 4
    )
    assert rules.attack(srd, rogue(), "Rapier", ScriptedRng(10), 1).bonus == 5
    assert rules.attack(srd, rogue(), "Dagger", ScriptedRng(10), 1).bonus == 5
    assert rules.attack(srd, cleric(), "Mace", ScriptedRng(10), 1).bonus == 2 + 2
    elf = replace(build(srd, "Ed", "High Elf", "Wizard"), gear={"Longbow": 1})
    assert rules.attack(srd, elf, "Longbow", ScriptedRng(10), 1).bonus == 2 + 2
    novice = wizard(gear={"Longsword": 1})
    assert rules.attack(srd, novice, "Longsword", ScriptedRng(10), 1).bonus == -1


def test_attack_needs_a_carried_known_weapon():
    with pytest.raises(rules.RulesError, match="carry"):
        rules.attack(srd, wizard(), "Longsword", ScriptedRng(10), 10)
    with pytest.raises(rules.RulesError, match="unknown"):
        rules.attack(srd, wizard(), "Spoon", ScriptedRng(10), 10)


def test_extra_attack_comes_at_level_5():
    assert [rules.attacks_per_action(srd, fighter(level=n)) for n in (1, 4, 5)] == [
        1,
        1,
        2,
    ]
    assert rules.attacks_per_action(srd, wizard()) == 1


def test_damage_rolls_the_weapon_die_plus_modifier():
    rng = ScriptedRng(3, sides=(8,))
    result = rules.damage(srd, fighter(), "Longsword", rng)
    assert (result.rolls, result.total, result.damage_type) == ((3,), 6, "slashing")


def test_crit_doubles_dice_not_the_modifier():
    rng = ScriptedRng(3, 4, sides=(8,))
    result = rules.damage(srd, fighter(), "Longsword", rng, crit=True)
    assert result.total == 3 + 4 + 3
    assert rng.bounds == [(1, 8), (1, 8)]


def test_sneak_attack_adds_dice_and_doubles_on_crit():
    rng = ScriptedRng(4, 5, sides=(8, 6))
    assert rules.damage(srd, rogue(), "Rapier", rng, sneak=True).total == 4 + 5 + 3
    rng = ScriptedRng(4, 1, 2, 3, sides=(8, 6))
    result = rules.damage(srd, rogue(), "Rapier", rng, crit=True, sneak=True)
    assert result.total == 4 + 1 + 2 + 3 + 3
    rng = ScriptedRng(4, 1, 2, 3, 4, 5, sides=(8, 6))
    assert (
        rules.damage(srd, rogue(level=3), "Rapier", rng, crit=True, sneak=True).total
        == 4 + 1 + 2 + 3 + 4 + 5 + 3
    )
    with pytest.raises(rules.RulesError, match="Sneak"):
        rules.damage(srd, fighter(), "Longsword", ScriptedRng(1), sneak=True)


def test_damage_is_never_negative():
    weak = fighter(abilities={**fighter().abilities, "str": 1})
    assert rules.damage(srd, weak, "Longsword", ScriptedRng(1, sides=(8,))).total == 0


def test_monster_attack_hit_miss_and_crit():
    miss = rules.monster_attack(
        srd, "Goblin", "Scimitar", fighter(ac=15), ScriptedRng(10)
    )
    assert not miss.attack.hit and miss.damage is None
    hit = rules.monster_attack(
        srd, "Goblin", "Scimitar", fighter(ac=14), ScriptedRng(10, 3, sides=(20, 6))
    )
    assert hit.attack.total == 14 and hit.damage.total == 5
    assert hit.damage.damage_type == "slashing"
    crit = rules.monster_attack(
        srd, "Goblin", "Scimitar", fighter(ac=30), ScriptedRng(20, 3, 4, sides=(20, 6))
    )
    assert crit.damage.total == 3 + 4 + 2
    with pytest.raises(rules.RulesError, match="Claw"):
        rules.monster_attack(srd, "Goblin", "Claw", fighter(), ScriptedRng(10))


def test_damage_that_leaves_hp_just_subtracts():
    assert rules.take_damage(fighter(), 5).hp == 7


def test_damage_to_zero_is_dying():
    down = rules.take_damage(fighter(), 12)
    assert (down.hp, down.status, down.death_failures) == (0, "dying", 0)
    assert rules.take_damage(fighter(), 20).status == "dying"


def test_massive_damage_is_dead():
    assert rules.take_damage(fighter(), 24).status == "dead"
    assert rules.take_damage(fighter(hp=0, status="dying"), 12).status == "dead"


def test_damage_while_dying_adds_failures():
    down = rules.take_damage(fighter(), 12)
    once = rules.take_damage(down, 1)
    assert (once.status, once.death_failures) == ("dying", 1)
    assert rules.take_damage(once, 1, crit=True).status == "dead"
    assert rules.take_damage(down, 1, crit=True).death_failures == 2


def test_damage_to_the_stable_restarts_dying():
    stable = fighter(hp=0, status="stable", death_successes=3)
    hit = rules.take_damage(stable, 1)
    assert (hit.status, hit.death_successes, hit.death_failures) == ("dying", 0, 1)


def test_the_dead_stay_dead_and_nothing_does_nothing():
    dead = fighter(hp=0, status="dead")
    assert rules.take_damage(dead, 5) is dead
    assert rules.take_damage(fighter(), 0) == fighter()


def test_death_saves():
    dying = fighter(hp=0, status="dying")
    rolled, result = rules.death_save(dying, ScriptedRng(10))
    assert (rolled.death_successes, result.successes) == (1, 1)
    failed, _ = rules.death_save(dying, ScriptedRng(9))
    assert failed.death_failures == 1
    worst, _ = rules.death_save(dying, ScriptedRng(1))
    assert worst.death_failures == 2


def test_three_successes_stabilise_and_three_failures_kill():
    state = fighter(hp=0, status="dying")
    for _ in range(3):
        state, _ = rules.death_save(state, ScriptedRng(15))
    assert (state.status, state.hp) == ("stable", 0)
    state = fighter(hp=0, status="dying")
    for _ in range(3):
        state, _ = rules.death_save(state, ScriptedRng(5))
    assert state.status == "dead"
    state, _ = rules.death_save(
        fighter(hp=0, status="dying", death_failures=1), ScriptedRng(1)
    )
    assert state.status == "dead"


def test_natural_20_revives_with_one_hp():
    dying = fighter(hp=0, status="dying", death_failures=2, death_successes=1)
    revived, _ = rules.death_save(dying, ScriptedRng(20))
    assert (revived.hp, revived.status, revived.death_failures) == (1, "alive", 0)


def test_death_save_needs_a_dying_character():
    with pytest.raises(rules.RulesError, match="not dying"):
        rules.death_save(fighter(), ScriptedRng(10))


def test_heal_from_zero_clears_the_death_saves():
    dying = fighter(hp=0, status="dying", death_failures=2, death_successes=1)
    up = rules.heal(dying, 3)
    assert (up.hp, up.status, up.death_failures, up.death_successes) == (
        3,
        "alive",
        0,
        0,
    )
    assert rules.heal(fighter(hp=5), 99).hp == 12
    dead = fighter(hp=0, status="dead")
    assert rules.heal(dead, 5) is dead


def test_cantrip_attack_costs_no_slot_and_scales():
    caster = wizard()
    after, result = rules.cast(
        srd, caster, "Fire Bolt", ScriptedRng(15, 6, sides=(20, 10)), ac=12
    )
    assert after.slots == [2]
    assert (result.effect, result.slot, result.total) == ("damage", 0, 6)
    assert result.attacks[0].bonus == 5
    rng = ScriptedRng(15, 6, 7, sides=(20, 10))
    _, scaled = rules.cast(srd, wizard(level=5), "Fire Bolt", rng, ac=12)
    assert scaled.total == 13


def test_spell_attack_miss_does_no_damage_and_crit_doubles():
    _, miss = rules.cast(
        srd, wizard(), "Fire Bolt", ScriptedRng(2, sides=(20, 10)), ac=12
    )
    assert miss.total == 0 and miss.rolls == ()
    rng = ScriptedRng(20, 6, 7, sides=(20, 10))
    _, crit = rules.cast(srd, wizard(), "Fire Bolt", rng, ac=30)
    assert crit.total == 13


def test_spell_attack_needs_a_target_ac():
    with pytest.raises(rules.RulesError, match="ac"):
        rules.cast(srd, wizard(), "Fire Bolt", ScriptedRng(10))


def test_cast_spends_the_slot_it_used():
    after, result = rules.cast(
        srd, wizard(), "Magic Missile", ScriptedRng(1, 2, 3, sides=(4,))
    )
    assert after.slots == [1]
    assert (result.rolls, result.total, result.slot) == ((1, 2, 3), 9, 1)
    leveled = wizard(level=3, slots=[4, 2], slots_max=[4, 2])
    after, result = rules.cast(
        srd, leveled, "Magic Missile", ScriptedRng(1, 1, 1, 1, sides=(4,)), slot=2
    )
    assert after.slots == [4, 1]
    assert result.total == 8


def test_cast_refuses_without_a_slot_or_knowledge():
    with pytest.raises(rules.RulesError, match="no level 1 slot"):
        rules.cast(srd, wizard(slots=[0]), "Magic Missile", ScriptedRng(1))
    with pytest.raises(rules.RulesError, match="does not know"):
        rules.cast(srd, wizard(), "Fireball", ScriptedRng(1))
    caster = wizard(level=5, spells=["Fireball"], slots=[4, 3, 2])
    with pytest.raises(rules.RulesError, match="cannot cast"):
        rules.cast(srd, caster, "Fireball", ScriptedRng(1), slot=2)
    with pytest.raises(rules.RulesError, match="cannot cast"):
        rules.cast(srd, wizard(), "Magic Missile", ScriptedRng(1), slot=3)


def test_save_spell_reports_the_dc_and_rolls_full_damage():
    caster = wizard(level=5, spells=["Fireball"], slots=[4, 3, 2])
    after, result = rules.cast(
        srd, caster, "Fireball", ScriptedRng(*[1] * 8, sides=(6,))
    )
    assert (result.dc, result.total, after.slots) == (8 + 3 + 3, 8, [4, 3, 1])
    _, flame = rules.cast(srd, cleric(), "Sacred Flame", ScriptedRng(5, sides=(8,)))
    assert (flame.dc, flame.total, flame.slot) == (8 + 2 + 3, 5, 0)


def test_healing_spell_adds_modifier_disciple_of_life_and_upcast_dice():
    _, first = rules.cast(srd, cleric(), "Cure Wounds", ScriptedRng(4, sides=(8,)))
    assert (first.effect, first.total) == ("heal", 4 + 3 + 2 + 1)
    leveled = cleric(level=3, slots=[4, 2], slots_max=[4, 2])
    after, second = rules.cast(
        srd, leveled, "Cure Wounds", ScriptedRng(4, 5, sides=(8,)), slot=2
    )
    assert second.total == 4 + 5 + 3 + 2 + 2
    assert after.slots == [4, 1]


def test_spell_without_a_number_is_just_spent():
    after, result = rules.cast(srd, cleric(), "Bless", ScriptedRng())
    assert (result.effect, result.total, after.slots) == (None, 0, [1])


def test_scorching_ray_rolls_each_ray():
    caster = wizard(level=3, slots=[4, 2], slots_max=[4, 2], spells=["Scorching Ray"])
    rng = ScriptedRng(15, 3, 3, 2, 12, 5, 4, sides=(20, 6))
    _, result = rules.cast(srd, caster, "Scorching Ray", rng, ac=12)
    assert [a.hit for a in result.attacks] == [True, False, True]
    assert result.total == 3 + 3 + 5 + 4


def test_short_rest_spends_hit_dice_and_restores_short_uses():
    tired = fighter(hp=4, uses={"Second Wind": 0})
    rested, result = rules.short_rest(srd, tired, ScriptedRng(3, sides=(10,)), spend=1)
    assert (rested.hp, rested.hit_dice, result.healed, result.spent) == (9, 0, 5, 1)
    assert rested.uses == {"Second Wind": 1}
    again, nothing = rules.short_rest(srd, rested, ScriptedRng(), spend=2)
    assert (again.hp, nothing.spent) == (9, 0)


def test_short_rest_heal_is_capped_at_max_hp():
    rested, result = rules.short_rest(
        srd, fighter(hp=11), ScriptedRng(10, sides=(10,)), spend=1
    )
    assert (rested.hp, result.healed) == (12, 1)


def test_arcane_recovery_returns_slots_once():
    spent = wizard(level=3, slots=[0, 0], slots_max=[4, 2], uses={"Arcane Recovery": 1})
    rested, _ = rules.short_rest(srd, spent, ScriptedRng())
    assert (rested.slots, rested.uses) == ([0, 1], {"Arcane Recovery": 0})
    again, _ = rules.short_rest(srd, rested, ScriptedRng())
    assert again.slots == [0, 1]
    low = wizard(slots=[0], slots_max=[2], uses={"Arcane Recovery": 1})
    assert rules.short_rest(srd, low, ScriptedRng())[0].slots == [1]


def test_short_rest_leaves_long_uses_and_slots_alone():
    full = wizard(slots=[0], uses={"Arcane Recovery": 0})
    assert rules.short_rest(srd, full, ScriptedRng())[0].slots == [0]


def test_long_rest_restores_everything_and_half_the_hit_dice():
    worn = fighter(
        level=4, hp=3, hit_dice=0, uses={"Second Wind": 0, "Action Surge": 0}
    )
    rested = rules.long_rest(srd, worn)
    assert (rested.hp, rested.hit_dice) == (rested.hp_max, 2)
    assert rested.uses == {"Second Wind": 1, "Action Surge": 1}
    assert rules.long_rest(srd, fighter(hit_dice=0)).hit_dice == 1
    assert rules.long_rest(srd, fighter(level=4, hit_dice=3)).hit_dice == 4
    slots = rules.long_rest(srd, wizard(slots=[0]))
    assert slots.slots == [2]


def test_rest_is_refused_while_dying_or_dead():
    for status in ("dying", "dead"):
        with pytest.raises(rules.RulesError, match=status):
            rules.long_rest(srd, fighter(hp=0, status=status))
        with pytest.raises(rules.RulesError, match=status):
            rules.short_rest(srd, fighter(hp=0, status=status), ScriptedRng())
    assert rules.long_rest(srd, fighter(hp=0, status="stable")).status == "alive"


@pytest.mark.parametrize(
    ("xp", "level"),
    [(0, 1), (299, 1), (300, 2), (899, 2), (900, 3), (2700, 4), (6500, 5), (10**6, 5)],
)
def test_xp_thresholds_set_the_level(xp, level):
    assert rules.gain_xp(srd, fighter(), xp).level == level


def test_xp_accumulates():
    sheet = rules.gain_xp(srd, rules.gain_xp(srd, fighter(), 200), 100)
    assert (sheet.xp, sheet.level) == (300, 2)


def test_level_up_gains_average_hp_hit_dice_and_features():
    sheet = rules.gain_xp(srd, fighter(), 900)
    assert (sheet.level, sheet.hp, sheet.hp_max, sheet.hit_dice) == (3, 28, 28, 3)
    assert sheet.uses == {"Second Wind": 1, "Action Surge": 1}
    dwarf = rules.gain_xp(srd, build(srd, "Ed", "Hill Dwarf", "Fighter"), 300)
    assert dwarf.hp_max == (10 + 3 + 1) + (6 + 3 + 1)


def test_level_up_keeps_spent_uses():
    sheet = rules.gain_xp(srd, fighter(uses={"Second Wind": 0}), 300)
    assert sheet.uses == {"Second Wind": 0, "Action Surge": 1}


def test_level_up_grows_slots_and_spells():
    sheet = rules.gain_xp(srd, cleric(slots=[1]), 300)
    assert (sheet.slots, sheet.slots_max) == ([2], [3])
    assert "Shield of Faith" in sheet.spells
    sheet = rules.gain_xp(srd, build(srd, "Fi", "High Elf", "Wizard"), 2700)
    assert sheet.spells.count("Shocking Grasp") == 1
    assert sheet.slots == sheet.slots_max == [4, 3]


def test_level_four_asi_goes_to_the_first_priority_and_overflows():
    assert rules.gain_xp(srd, fighter(), 2700).abilities["str"] == 18
    near = fighter(abilities={**fighter().abilities, "str": 19})
    sheet = rules.gain_xp(srd, near, 2700)
    assert (sheet.abilities["str"], sheet.abilities["con"]) == (20, 16)
    assert rules.gain_xp(srd, fighter(), 900).abilities["str"] == 16


def test_asi_to_con_raises_hp_for_every_earlier_level():
    base = wizard(
        abilities={**wizard().abilities, "int": 20}, level=3, xp=900, hp_max=20, hp=20
    )
    sheet = rules.gain_xp(srd, base, 2700)
    assert sheet.abilities["con"] == 17
    assert sheet.hp_max == 20 + max(1, 3 + 1 + 3) + 3 * 1


def test_asi_raises_armor_class_through_dex():
    sheet = rules.gain_xp(srd, rogue(), 2700)
    assert (sheet.abilities["dex"], sheet.ac) == (18, 11 + 4)


def test_lucky_rerolls_a_natural_one_on_checks_saves_and_attacks():
    halfling = fighter("Lightfoot Halfling")
    assert rules.check(srd, halfling, "Athletics", ScriptedRng(1, 15)).kept == 15
    assert rules.save(srd, halfling, "con", ScriptedRng(1, 15)).kept == 15
    swing = rules.attack(srd, halfling, "Longsword", ScriptedRng(1, 20), 30)
    assert swing.crit and swing.rolls == (20,)
    assert (
        rules.check(srd, halfling, "Athletics", ScriptedRng(1, 1, 12), "advantage").kept
        == 12
    )
    assert (
        rules.check(
            srd, halfling, "Athletics", ScriptedRng(1, 9, 1), "disadvantage"
        ).kept
        == 1
    )


def test_lucky_only_fires_on_a_one_and_only_for_halflings():
    halfling = fighter("Lightfoot Halfling")
    rng = ScriptedRng(5)
    assert rules.check(srd, halfling, "Athletics", rng).kept == 5
    human = rules.check(srd, fighter(), "Athletics", ScriptedRng(1))
    assert human.kept == 1


def test_results_are_plain_json_data():
    sheet = fighter()
    result = rules.attack(srd, sheet, "Longsword", ScriptedRng(10), 15)
    json.dumps(asdict(result))
    json.dumps(asdict(rules.check(srd, sheet, "Athletics", ScriptedRng(10))))
    json.dumps(sheet.item())


def test_short_rest_refuses_negative_spend():
    with pytest.raises(rules.RulesError):
        rules.short_rest(srd, fighter(), ScriptedRng(), spend=-1)


def test_short_rest_heal_revives_a_stable_character():
    stable = fighter(hp=0, status="stable", death_successes=3)
    rested, result = rules.short_rest(srd, stable, ScriptedRng(5, sides=(10,)), spend=1)
    assert result.healed > 0
    assert (rested.status, rested.death_successes, rested.death_failures) == (
        "alive",
        0,
        0,
    )


def test_short_rest_without_healing_keeps_a_stable_character_stable():
    stable = fighter(hp=0, status="stable", death_successes=3)
    rested, _ = rules.short_rest(srd, stable, ScriptedRng())
    assert (rested.hp, rested.status) == (0, "stable")


def test_attack_spell_that_misses_adds_no_modifier():
    caster = cleric(
        level=3, spells=["Spiritual Weapon"], slots=[2, 2], slots_max=[2, 2]
    )
    _, miss = rules.cast(
        srd, caster, "Spiritual Weapon", ScriptedRng(2, sides=(20,)), ac=30
    )
    assert (miss.rolls, miss.total) == ((), 0)


def test_cantrip_ignores_the_slot_argument():
    rng = ScriptedRng(15, 6, sides=(20, 10))
    _, result = rules.cast(srd, wizard(), "Fire Bolt", rng, ac=12, slot=3)
    assert (result.slot, result.total) == (0, 6)


def leveled(make, level):
    base = make(level=level)
    return replace(base, uses=uses_max(srd, base.class_, level))


def test_second_wind_heals_a_die_plus_level_and_spends_the_use():
    hurt = replace(leveled(fighter, 2), hp=3)
    user, target, used = rules.use_feature(srd, hurt, "Second Wind", ScriptedRng(6))
    assert (user.hp, target, used.healed, used.rolls) == (11, None, 8, (6,))
    assert user.uses["Second Wind"] == 0
    with pytest.raises(rules.RulesError, match="no Second Wind use left"):
        rules.use_feature(srd, user, "Second Wind", ScriptedRng(6))


def test_second_wind_heals_only_what_is_missing():
    nearly = replace(leveled(fighter, 2), hp=leveled(fighter, 2).hp_max - 1)
    user, _, used = rules.use_feature(srd, nearly, "Second Wind", ScriptedRng(10))
    assert (user.hp, used.healed) == (nearly.hp_max, 1)


def test_action_surge_spends_its_use_and_heals_nothing():
    user, target, used = rules.use_feature(
        srd, leveled(fighter, 2), "Action Surge", ScriptedRng()
    )
    assert user.uses["Action Surge"] == 0
    assert (target, used.healed, used.rolls) == (None, 0, ())


def test_a_feature_needs_the_level_and_must_be_usable():
    with pytest.raises(rules.RulesError, match="no usable feature"):
        rules.use_feature(srd, leveled(fighter, 1), "Action Surge", ScriptedRng())
    with pytest.raises(rules.RulesError, match="no usable feature"):
        rules.use_feature(srd, leveled(cleric, 2), "Channel Divinity", ScriptedRng())
    with pytest.raises(rules.RulesError, match="no usable feature"):
        rules.use_feature(srd, leveled(wizard, 2), "Second Wind", ScriptedRng())


def test_preserve_life_heals_another_up_to_half_and_spends_channel_divinity():
    priest = leveled(cleric, 2)
    ally = replace(fighter(), hp=2, hp_max=20)
    user, healed, used = rules.use_feature(
        srd, priest, "Preserve Life", ScriptedRng(), ally
    )
    assert (healed.hp, used.healed) == (10, 8)
    assert user.uses["Channel Divinity"] == 0
    assert user.hp == priest.hp


def test_preserve_life_heals_at_most_five_a_level():
    priest = leveled(cleric, 2)
    ally = replace(fighter(), hp=0, hp_max=60, status="dying")
    _, healed, used = rules.use_feature(
        srd, priest, "Preserve Life", ScriptedRng(), ally
    )
    assert (healed.hp, used.healed, healed.status) == (10, 10, "alive")


def test_preserve_life_defaults_to_the_user_and_refuses_above_half():
    priest = replace(leveled(cleric, 2), hp=1)
    user, healed, _ = rules.use_feature(srd, priest, "Preserve Life", ScriptedRng())
    assert healed is None
    assert user.hp > 1
    with pytest.raises(rules.RulesError, match="above half"):
        rules.use_feature(srd, leveled(cleric, 2), "Preserve Life", ScriptedRng())


def test_preserve_life_refuses_the_dead():
    dead = replace(fighter(), hp=0, status="dead")
    with pytest.raises(rules.RulesError, match="dead"):
        rules.use_feature(srd, leveled(cleric, 2), "Preserve Life", ScriptedRng(), dead)


def test_monster_save_adds_the_monsters_modifier_and_compares_to_the_dc():
    kobold_dex = rules.modifier(srd.monsters["Kobold"]["abilities"]["dex"])
    check = rules.monster_save(srd, "Kobold", "dex", 12, ScriptedRng(10))
    assert (check.bonus, check.total) == (kobold_dex, 10 + kobold_dex)
    assert check.success is (10 + kobold_dex >= 12)
    assert rules.monster_save(srd, "Kobold", "dex", 5, ScriptedRng(20)).success


def test_monster_save_rejects_unknown_names():
    with pytest.raises(rules.RulesError, match="unknown ability"):
        rules.monster_save(srd, "Kobold", "luck", 10, ScriptedRng())
    with pytest.raises(rules.RulesError, match="unknown monster"):
        rules.monster_save(srd, "Dragon", "dex", 10, ScriptedRng())
