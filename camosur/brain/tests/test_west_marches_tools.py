import json
from dataclasses import replace
from fractions import Fraction

import pytest

from camosur.brain.tests.west_marches_support import SRD, ScriptedRng
from camosur.brain.west_marches import (
    encounters,
    expedition,
    hexmap,
    sites,
    table,
    tools,
)
from camosur.brain.west_marches.characters import build, modifier, uses_max
from camosur.brain.west_marches.commands import TEXT

NOW = 1_800_000_000.0
KOBOLD = {"id": "kobold-1", "name": "Kobold", "hp": 5, "hp_max": 5}
GOBLIN = {"id": "goblin-1", "name": "Goblin", "hp": 30, "hp_max": 30}
OGRE = {"id": "ogre-1", "name": "Ogre", "hp": 59, "hp_max": 59}
FIGHTER_HIT = 5  # strength +3 and proficiency +2
ANY_DIE = (2, 4, 6, 8, 10, 12, 18, 20, 100)


def pc(cls="Fighter", name="ada", **changes):
    return replace(build(SRD, name, "Human", cls), **changes)


def make(rng=None, pcs=None, actors=("ada",), foes=(), here=(0, 0), **changes):
    party = pcs or {"ada": pc(), "bob": pc(name="bob")}
    exp = expedition.propose("0001", "ada", "find the tower", [], policy=TEXT)
    for handle in list(party)[1:]:
        if not handle.startswith(expedition.HIRE_PREFIX):
            exp = expedition.join(exp, handle, [])
    exp = replace(exp, status="active", started=NOW, hex=here, foes=tuple(foes))
    return table.Table(
        campaign="west",
        seed=7,
        rng=rng or ScriptedRng(),
        now=NOW,
        expedition=replace(exp, **changes),
        pcs=party,
        hexes={},
        actors=frozenset(actors),
        policy=TEXT,
    )


def run(t, name, **args):
    return tools.run(t, name, args)[:3]


def with_foes(t, *foes):
    return replace(t, expedition=replace(t.expedition, foes=foes))


def test_every_spec_is_json_and_has_an_executor():
    names = [spec.name for spec in tools.SPECS]
    assert len(names) == len(set(names)) == 16
    assert set(names) == set(tools.EXECUTORS)
    for spec in tools.SPECS:
        assert spec.description
        assert json.loads(json.dumps(spec.schema)) == spec.schema
        assert spec.schema["type"] == "object"
        assert set(spec.schema["required"]) <= set(spec.schema["properties"])


def test_a_result_is_logged_on_the_expedition():
    t, line, ok, public = tools.run(
        make(ScriptedRng(4, 3)), "roll", {"dice": "2d6+1", "reason": "trap"}
    )
    assert ok
    assert line == "roll 2d6+1: 4+3+1 = 8 (trap)"
    assert public == "roll 2d6+1: 4+3+1 = 8"
    assert t.expedition.log == (public,)


def test_a_long_or_non_ascii_result_is_cut_to_ascii_and_the_result_cap():
    _, line, ok = run(
        make(ScriptedRng(*[12] * 100)),
        "roll",
        dice="100d12",
        reason="x" * tools.MAX_RESULT,
    )
    assert ok and len(line) == tools.MAX_RESULT and line.endswith("...")
    _, line, ok = run(make(ScriptedRng(4)), "roll", dice="\uff11d4")
    assert ok and line.isascii() and line.startswith("roll ?d4")


def test_an_error_changes_nothing_and_is_not_logged():
    t = make()
    after, line, ok = run(t, "roll", dice="1d7")
    assert not ok and line.startswith("error: ")
    assert after is t


def test_a_missing_or_wrong_argument_or_tool_is_an_error_not_a_crash():
    t = make()
    assert not run(t, "roll")[2]
    assert not run(t, "check", pc=5, test="Stealth", dc=10)[2]
    assert not run(t, "check", pc="ada", test="Stealth", dc="hard")[2]
    assert not run(t, "check", pc="ada", test="Stealth", dc=99)[2]
    assert not run(t, "nope")[2]
    assert not tools.run(t, "roll", "1d20")[2]


def test_check_rolls_the_speakers_skill_against_the_dc():
    t = make(ScriptedRng(12))
    _, line, ok = run(t, "check", pc="ada", test="athletics", dc=13)
    assert ok
    assert line == "ada Athletics: d20 12+5=17 vs DC 13: success"


def test_check_accepts_a_number_given_as_text_and_advantage():
    _, line, _ = run(
        make(ScriptedRng(3, 9)),
        "check",
        pc="ada",
        test="Stealth",
        dc="10",
        mode="advantage",
    )
    assert "d20 3/9>9" in line and "vs DC 10" in line


def test_a_player_cannot_act_for_another():
    t = with_foes(make(actors=("bob",)), KOBOLD)
    for name, args in (
        ("check", {"pc": "ada", "test": "Stealth", "dc": 10}),
        ("attack", {"pc": "ada", "weapon": "Longsword", "foe": "kobold-1"}),
        ("rest", {"pc": "ada"}),
        ("use", {"pc": "ada", "what": "Second Wind"}),
        ("cast", {"pc": "ada", "spell": "Fire Bolt", "foes": ["kobold-1"]}),
        ("death_save", {"pc": "ada"}),
    ):
        after, line, ok, _ = tools.run(t, name, args)
        assert not ok, name
        assert "not the speaker's" in line
        assert after is t


def test_the_dead_the_dying_and_the_stable_do_not_act():
    for status in ("dead", "dying", "stable"):
        t = make(pcs={"ada": pc(status=status, hp=0), "bob": pc(name="bob")})
        _, line, ok = run(t, "check", pc="ada", test="Stealth", dc=10)
        assert not ok and status in line


def test_a_dying_characters_line_carries_the_death_save_tally():
    dying = pc(status="dying", hp=0)
    hurt, line, ok = run(
        make(ScriptedRng(3), pcs={"ada": dying}), "damage", pc="ada", dice="1d4"
    )
    assert ok and hurt.pcs["ada"].death_failures == 1
    assert line.endswith("ada hp 0/12 dying, saves 0, fails 1")


def test_a_roster_groups_foes_alike_in_name_hit_points_and_armor_class():
    hurt = {**tools.spawn("Kobold", 2), "hp": 1}
    foes = (tools.spawn("Kobold", 1), hurt, tools.spawn("Kobold", 3), GOBLIN)
    assert tools._roster(foes) == (
        "kobold-1, kobold-3 hp 5/5 AC 12; kobold-2 hp 1/5 AC 12; goblin-1 hp 30/30 AC 15"
    )


def test_an_encounter_lists_each_foe_like_a_wounded_one():
    after, line, ok = run(make(Rolls(1), here=(1, 0)), "encounter")
    assert ok
    for foe in after.expedition.foes:
        assert foe["id"] in line and f"hp {foe['hp']}/{foe['hp_max']} AC" in line


def test_a_save_may_be_rolled_for_any_living_party_member():
    t = make(ScriptedRng(15), actors=())
    _, line, ok = run(t, "check", pc="bob", test="dex save", dc=12)
    assert ok and line.startswith("bob dex save")
    dead = make(pcs={"ada": pc(), "bob": pc(name="bob", status="dead", hp=0)})
    assert not run(dead, "check", pc="bob", test="dex save", dc=12)[2]


def test_an_unknown_test_or_player_is_an_error():
    t = make()
    assert not run(t, "check", pc="ada", test="Juggling", dc=10)[2]
    assert not run(t, "check", pc="zed", test="Stealth", dc=10)[2]
    assert not run(t, "check", pc="ada", test="luck save", dc=10)[2]


def test_attack_hit_wounds_the_foe():
    t = make(ScriptedRng(15, 4), foes=(OGRE,))
    after, line, ok = run(t, "attack", pc="ada", weapon="longsword", foe="ogre-1")
    damage = 4 + modifier(t.pcs["ada"].abilities["str"])
    assert ok
    assert line == (
        f"ada Longsword vs ogre-1 AC 11: d20 15+{FIGHTER_HIT}={15 + FIGHTER_HIT} hit, "
        f"{damage} slashing; ogre-1 hp {59 - damage}/59"
    )
    assert after.expedition.foes[0]["hp"] == 59 - damage
    assert after.expedition.xp == 0


def test_a_critical_hit_doubles_the_damage_dice():
    t = make(ScriptedRng(20, 4, 3), foes=(OGRE,))
    after, line, _ = run(t, "attack", pc="ada", weapon="Longsword", foe="ogre-1")
    assert "hit crit, 10 slashing" in line
    assert after.expedition.foes[0]["hp"] == 49


def test_a_killing_blow_removes_the_foe_counts_xp_and_earns_a_search():
    t = make(ScriptedRng(15, 8), foes=({**KOBOLD, "hp": 1},))
    after, line, ok = run(t, "attack", pc="ada", weapon="Longsword", foe="kobold-1")
    assert ok and line.endswith("kobold-1 hp 0/5 down, +25 xp")
    assert after.expedition.foes == ()
    assert after.expedition.xp == SRD.monsters["Kobold"]["xp"]
    assert after.expedition.loots == 1


def test_only_the_last_foe_down_earns_a_search():
    t = make(ScriptedRng(15, 8), foes=({**KOBOLD, "hp": 1}, GOBLIN))
    after, _, _ = run(t, "attack", pc="ada", weapon="Longsword", foe="kobold-1")
    assert after.expedition.foes == (GOBLIN,)
    assert after.expedition.loots == 0


def test_a_miss_changes_nothing_but_the_log():
    t = make(ScriptedRng(2), foes=(KOBOLD,))
    after, line, ok = run(t, "attack", pc="ada", weapon="Longsword", foe="kobold-1")
    assert ok and line.endswith("2+5=7 miss")
    assert after.expedition.foes == (KOBOLD,)


def test_attack_rejects_an_unknown_foe_weapon_or_a_sneak_attack_from_a_fighter():
    t = make(foes=(KOBOLD,))
    assert "no foe" in run(t, "attack", pc="ada", weapon="Longsword", foe="orc-1")[1]
    assert not run(t, "attack", pc="ada", weapon="Vorpal Blade", foe="kobold-1")[2]
    assert not run(t, "attack", pc="ada", weapon="Dagger", foe="kobold-1")[2]
    sneaky = make(ScriptedRng(20, 4, 4), foes=(KOBOLD,))
    assert not run(
        sneaky, "attack", pc="ada", weapon="Longsword", foe="kobold-1", sneak=True
    )[2]


def test_a_rogue_sneak_attack_adds_dice():
    rogue = pc("Rogue")
    t = make(ScriptedRng(15, 4, 3), pcs={"ada": rogue}, foes=(OGRE,))
    after, line, ok = run(
        t, "attack", pc="ada", weapon="Rapier", foe="ogre-1", sneak=True
    )
    assert ok
    assert after.expedition.foes[0]["hp"] == 59 - (4 + 3 + modifier(16))


def test_a_cantrip_attack_wounds_a_foe_and_spends_no_slot():
    wiz = pc("Wizard")
    t = make(ScriptedRng(15, 6), pcs={"ada": wiz}, foes=({**GOBLIN, "hp": 7},))
    after, line, ok = run(t, "cast", pc="ada", spell="fire bolt", foes=["goblin-1"])
    assert ok and line.startswith("ada casts Fire Bolt: ")
    assert after.pcs["ada"].slots == wiz.slots
    assert after.expedition.foes[0]["hp"] == 1


def test_a_save_spell_rolls_a_save_per_foe_and_halves_on_success():
    wiz = pc("Wizard")
    foes = ({**KOBOLD, "hp": 30, "hp_max": 30}, GOBLIN)
    rng = ScriptedRng(6, 6, 6, 1, 20)
    t = make(rng, pcs={"ada": wiz}, foes=foes)
    after, line, ok = run(
        t,
        "cast",
        pc="ada",
        spell="Burning Hands",
        foes=["kobold-1", "goblin-1"],
        slot=1,
    )
    assert ok
    assert {f["id"]: f["hp"] for f in after.expedition.foes} == {
        "kobold-1": 12,
        "goblin-1": 21,
    }
    assert after.pcs["ada"].slots == [1]
    assert len(line) <= tools.MAX_RESULT


def test_a_cast_without_the_foes_it_needs_or_a_known_spell_is_an_error():
    wiz = pc("Wizard")
    t = make(pcs={"ada": wiz}, foes=(KOBOLD,))
    assert "needs foes" in run(t, "cast", pc="ada", spell="Fire Bolt")[1]
    assert not run(t, "cast", pc="ada", spell="Fireball", foes=["kobold-1"])[2]
    assert "no table rules" in run(t, "cast", pc="ada", spell="Sleep")[1]


def test_a_healing_spell_heals_the_named_player():
    t = make(ScriptedRng(8), pcs={"ada": pc("Cleric"), "bob": pc(name="bob", hp=1)})
    after, line, ok = run(t, "cast", pc="ada", spell="Cure Wounds", target="bob")
    assert ok and after.pcs["bob"].hp > 1
    assert after.pcs["ada"].slots == [1]
    assert "heals bob" in line


def test_a_potion_heals_and_is_used_up():
    hurt = pc(hp=1, gear={**pc().gear, tools.POTION: 1})
    t = make(ScriptedRng(2, 2), pcs={"ada": hurt})
    after, line, ok = run(t, "use", pc="ada", what="potion of healing")
    assert ok and after.pcs["ada"].hp == 7
    assert tools.POTION not in after.pcs["ada"].gear
    assert not run(after, "use", pc="ada", what=tools.POTION)[2]


def test_a_potion_may_go_to_a_dying_friend():
    drinker = pc(gear={**pc().gear, tools.POTION: 1})
    dying = pc(name="bob", hp=0, status="dying")
    t = make(ScriptedRng(2, 2), pcs={"ada": drinker, "bob": dying})
    after, _, ok = run(t, "use", pc="ada", what=tools.POTION, target="bob")
    assert ok
    assert (after.pcs["bob"].hp, after.pcs["bob"].status) == (6, "alive")
    assert tools.POTION not in after.pcs["ada"].gear


def test_a_feature_runs_through_the_rules():
    fighter = pc(level=2, hp=1, hp_max=30, uses=uses_max(SRD, "Fighter", 2))
    t = make(ScriptedRng(5), pcs={"ada": fighter})
    after, line, ok = run(t, "use", pc="ada", what="Second Wind")
    assert ok and after.pcs["ada"].hp == 8
    assert after.pcs["ada"].uses["Second Wind"] == 0
    assert not run(after, "use", pc="ada", what="Second Wind")[2]
    assert not run(t, "use", pc="ada", what="Rage")[2]


def test_preserve_life_heals_a_named_friend():
    priest = pc("Cleric", level=2, uses=uses_max(SRD, "Cleric", 2))
    friend = pc(name="bob", hp=2, hp_max=20)
    t = make(pcs={"ada": priest, "bob": friend})
    after, line, ok = run(t, "use", pc="ada", what="preserve life", target="bob")
    assert ok and after.pcs["bob"].hp == 10
    assert after.pcs["ada"].uses["Channel Divinity"] == 0
    assert "heals bob 8" in line


def test_a_foe_attacks_whoever_it_names_whoever_spoke():
    t = make(ScriptedRng(20, 3, 3), actors=(), foes=(KOBOLD,))
    after, line, ok = run(t, "foe_attack", foe="kobold-1", attack="dagger", pc="bob")
    assert ok and line.startswith("kobold-1 Dagger vs bob AC 19")
    assert after.pcs["bob"].hp < t.pcs["bob"].hp
    assert after.pcs["ada"] == t.pcs["ada"]


def test_a_foe_attack_that_misses_leaves_the_party_alone():
    t = make(ScriptedRng(2), foes=(KOBOLD,))
    after, line, ok = run(t, "foe_attack", foe="kobold-1", attack="Dagger", pc="ada")
    assert ok and line.endswith("miss")
    assert after.pcs == t.pcs


def test_a_foe_attack_names_a_known_foe_attack_and_player():
    t = make(foes=(KOBOLD,))
    assert not run(t, "foe_attack", foe="kobold-1", attack="Bite", pc="ada")[2]
    assert not run(t, "foe_attack", foe="ogre-1", attack="Dagger", pc="ada")[2]
    assert not run(t, "foe_attack", foe="kobold-1", attack="Dagger", pc="zed")[2]


def test_hazard_damage_drops_a_pc_and_a_death_save_follows_only_for_a_speaker():
    t = make(ScriptedRng(6, 6, 6), actors=("bob",))
    hurt, line, ok = run(
        t, "damage", pc="bob", dice="3d6", damage_type="bludgeoning", reason="rockfall"
    )
    assert ok and line.startswith("bob takes 18 bludgeoning; bob hp 0/12")
    assert hurt.pcs["bob"].status == "dying"
    saved, line, ok = run(replace(hurt, rng=ScriptedRng(15)), "death_save", pc="bob")
    assert ok and saved.pcs["bob"].death_successes == 1
    assert not run(replace(hurt, actors=frozenset({"ada"})), "death_save", pc="bob")[2]
    assert not run(t, "death_save", pc="bob")[2]


def test_move_enters_a_new_hex_once_and_leaves_foes_behind():
    t = make(foes=(KOBOLD,))
    after, line, ok = run(t, "move", direction="e")
    terrain = hexmap.terrain(7, 1, 0)
    assert ok and after.expedition.hex == (1, 0)
    assert after.expedition.foes == ()
    assert after.touched == {(1, 0)}
    assert after.hexes[(1, 0)]["terrain"] == terrain
    assert f"moved e to 1,0: {hexmap.TERRAIN_NAMES[terrain]}" in line
    back = replace(
        after,
        expedition=replace(after.expedition, hex=(0, 0)),
        touched=frozenset(),
        moved=False,
    )
    again, _, ok = run(back, "move", direction="e")
    assert ok and again.hexes == after.hexes and again.touched == frozenset()
    assert not run(t, "move", direction="up")[2]


def test_a_move_says_which_way_town_lies():
    _, line, _ = run(make(here=(0, 1)), "move", direction="sw")
    assert "moved sw to -1,2:" in line and line.endswith("; town 2 hexes ne")


def test_moving_home_says_so_and_writes_no_hex():
    t = make(here=(1, 0))
    after, line, ok = run(t, "move", direction="w")
    assert ok and line == "moved w to town; the expedition ends"
    assert after.ending
    assert after.hexes == {} and after.touched == frozenset()


def test_an_encounter_fits_the_tier_and_is_refused_in_town_or_while_foes_stand():
    far = make(Rolls(1), here=(1, 0))
    after, line, ok = run(far, "encounter")
    assert ok and after.expedition.foes
    ids = [f["id"] for f in after.expedition.foes]
    assert len(set(ids)) == len(ids)
    for foe in after.expedition.foes:
        monster = SRD.monsters[foe["name"]]
        assert foe["hp"] == foe["hp_max"] == monster["hp"]
        assert Fraction(monster["cr"]) <= hexmap.max_cr(1)
    assert not run(make(), "encounter")[2]
    assert not run(after, "encounter")[2]


def test_one_encounter_a_hex_visit_and_another_after_a_move():
    far = make(Rolls(1), here=(1, 0))
    after, _, _ = run(far, "encounter")
    cleared = replace(after, expedition=replace(after.expedition, foes=()))
    again, line, ok = run(cleared, "encounter")
    assert not ok and "already" in line
    moved, _, _ = run(cleared, "move", direction="e")
    assert moved.expedition.spent == ()
    back, _, _ = run(replace(moved, rng=Rolls(1)), "move", direction="w")
    assert run(replace(back, rng=Rolls(1)), "encounter")[2]


def test_an_encounter_in_town_says_so():
    _, line, ok = run(make(Rolls(1)), "encounter")
    assert not ok and "town" in line


def test_a_deeper_hex_can_roll_a_tougher_monster_for_a_bigger_party():
    budget = SRD.encounters["budget"]["moderate"][hexmap.max_cr(5) - 1] * 4
    pool = sorted(
        n
        for n, m in SRD.monsters.items()
        if Fraction(m["cr"]) <= hexmap.max_cr(5) and m["xp"] <= budget
    )
    crew = {h: pc(name=h) for h in ("ada", "bob", "cy", "di")}
    deep = make(Rolls(pool.index("Owlbear") + 1), pcs=crew, here=(5, 0))
    after, _, _ = run(deep, "encounter")
    (foe,) = after.expedition.foes
    assert foe["name"] == "Owlbear"


def test_loot_pays_the_living_once_per_cleared_encounter():
    dead = pc(name="cy", hp=0, status="dead")
    t = make(
        ScriptedRng(3, 3, sides=ANY_DIE),
        pcs={"ada": pc(), "bob": pc(name="bob"), "cy": dead},
        loots=1,
        here=(1, 0),
    )
    after, line, ok = run(t, "loot")
    assert ok and line == "loot 600 cp, 300 cp each to 2"
    assert [after.pcs[h].money for h in ("ada", "bob", "cy")] == [1300, 1300, 1000]
    assert after.expedition.loots == 0
    assert not run(after, "loot")[2]
    assert not run(with_foes(t, KOBOLD), "loot")[2]


def test_loot_gives_the_odd_coins_to_the_first_living_player():
    party = {h: pc(name=h) for h in ("ada", "bob", "cy")}
    t = make(ScriptedRng(2, 2, sides=ANY_DIE), pcs=party, loots=1, here=(1, 0))
    after, _, _ = run(t, "loot")
    assert [after.pcs[h].money for h in party] == [1000 + 134, 1000 + 133, 1000 + 133]


def test_loot_names_the_half_share_a_hireling_takes():
    party = {"ada": pc(), "bob": pc(name="bob"), "hire:1": pc(name="Bram", hirer="ada")}
    t = make(ScriptedRng(2, 3, sides=ANY_DIE), pcs=party, loots=1, here=(1, 0))
    after, line, ok = run(t, "loot")
    assert ok and line == "loot 500 cp, 200 cp each to 2, 100 cp each to 1 hired"
    assert [after.pcs[h].money for h in party] == [1200, 1200, 1100]


def test_loot_with_only_hirelings_alive_names_no_player_share():
    party = {"ada": pc(status="dead", hp=0), "hire:1": pc(name="Bram", hirer="ada")}
    t = make(ScriptedRng(2, 3, sides=ANY_DIE), pcs=party, loots=1, here=(1, 0))
    _, line, ok = run(t, "loot")
    assert ok and line == "loot 500 cp, 500 cp each to 1 hired"


def test_a_short_rest_spends_hit_dice_and_is_refused_while_foes_stand():
    hurt = pc(hp=1)
    t = make(ScriptedRng(5), pcs={"ada": hurt})
    after, line, ok = run(t, "rest", pc="ada", hit_dice=1)
    assert ok and after.pcs["ada"].hp > 1
    assert "spent 1 dice" in line
    assert not run(with_foes(t, KOBOLD), "rest", pc="ada")[2]


def test_one_short_rest_a_character_a_hex_visit_and_another_after_a_move():
    hurt = {"ada": pc(hp=1), "bob": pc(name="bob", hp=1)}
    t = make(ScriptedRng(5, 5, sides=ANY_DIE), pcs=hurt, actors=("ada", "bob"))
    t, _, ok = run(t, "rest", pc="ada", hit_dice=1)
    assert ok
    _, line, ok = run(t, "rest", pc="ada", hit_dice=1)
    assert not ok and "already" in line
    t, _, ok = run(t, "rest", pc="bob", hit_dice=1)
    assert ok
    moved, _, _ = run(t, "move", direction="e")
    assert moved.expedition.spent == ()
    assert run(replace(moved, rng=ScriptedRng(5, sides=ANY_DIE)), "rest", pc="ada")[2]


def test_a_note_is_short_clean_and_at_most_five_a_hex():
    t, _, _ = run(make(), "move", direction="e")
    for n in range(5):
        t, line, ok = run(t, "note_hex", text=f"a cold spring {n}")
        assert ok
    assert len(t.hexes[(1, 0)]["notes"]) == 5
    assert not run(t, "note_hex", text="one more")[2]
    fresh, _, _ = run(make(), "move", direction="e")
    assert not run(fresh, "note_hex", text="x" * 121)[2]
    assert not run(fresh, "note_hex", text="café")[2]
    assert not run(fresh, "note_hex", text="call 555-123-4567")[2]
    assert not run(make(), "note_hex", text="in town")[2]


def test_a_noted_hex_shows_its_notes_when_entered_again():
    t, _, _ = run(make(), "move", direction="e")
    t, _, _ = run(t, "note_hex", text="a cold spring")
    back = replace(t, expedition=replace(t.expedition, hex=(0, 0)), moved=False)
    _, line, _ = run(back, "move", direction="e")
    assert "note: a cold spring." in line


def test_end_expedition_marks_the_table_ending():
    after, line, ok = run(make(), "end_expedition")
    assert ok and after.ending
    assert after.expedition.status == "active"


def test_nothing_alive_to_loot_is_an_error_not_a_crash():
    dead = {h: pc(name=h, hp=0, status="dead") for h in ("ada", "bob")}
    t = make(ScriptedRng(3, 3, sides=ANY_DIE), pcs=dead, loots=1, here=(1, 0))
    after, line, ok = run(t, "loot")
    assert not ok and "no one" in line and after is t


def test_a_tool_that_breaks_is_an_error_result_and_the_turn_goes_on(
    monkeypatch, caplog
):
    def broken(table, args):
        raise KeyError("surprise")

    monkeypatch.setitem(tools.EXECUTORS, "roll", broken)
    t = make()
    after, line, ok = run(t, "roll", dice="1d4")
    assert (ok, after) == (False, t)
    assert line == "error: the tool failed"
    assert "west_marches tool failed" in caplog.text


def test_a_spell_aimed_twice_at_one_foe_hits_it_once():
    wiz = pc("Wizard")
    t = make(ScriptedRng(6, 6, 6, 1), pcs={"ada": wiz}, foes=({**KOBOLD, "hp": 5},))
    after, line, ok = run(
        t,
        "cast",
        pc="ada",
        spell="Burning Hands",
        foes=["kobold-1", "kobold-1"],
        slot=1,
    )
    assert ok
    assert after.expedition.foes == ()
    assert after.expedition.xp == SRD.monsters["Kobold"]["xp"]
    assert after.expedition.loots == 1


def test_a_self_only_feature_refuses_another_target():
    fighter = pc(level=2, hp=1, hp_max=30, uses=uses_max(SRD, "Fighter", 2))
    t = make(ScriptedRng(5), pcs={"ada": fighter, "bob": pc(name="bob")})
    after, line, ok = run(t, "use", pc="ada", what="Second Wind", target="bob")
    assert not ok and "only for" in line and after is t
    assert run(t, "use", pc="ada", what="Second Wind", target="ada")[2]


def test_moving_on_forfeits_an_unclaimed_search():
    t = make(loots=1, here=(1, 0))
    after, _, ok = run(t, "move", direction="e")
    assert ok and after.expedition.loots == 0


def test_move_requires_living_speaker_and_once_per_turn():
    from camosur.brain.west_marches import rules

    dying = pc(status=rules.DYING, hp=0)
    board = make(rng=ScriptedRng(12), pcs={"ada": dying}, actors=("ada",))
    _, line, ok = run(board, "move", direction="e")
    assert not ok
    assert "living" in line or "dying" in line

    alive_board = make(actors=("ada",))
    moved_board, _, ok1 = run(alive_board, "move", direction="e")
    assert ok1
    _, line2, ok2 = run(moved_board, "move", direction="e")
    assert not ok2
    assert "already moved" in line2


def test_death_save_refuses_second_roll_same_turn():
    from camosur.brain.west_marches import rules

    dying = pc(status=rules.DYING, hp=0)
    board = make(rng=ScriptedRng(12), pcs={"ada": dying}, actors=("ada",))
    after, _, ok1 = run(board, "death_save", pc="ada")
    assert ok1
    _, line2, ok2 = run(after, "death_save", pc="ada")
    assert not ok2
    assert "already" in line2


def test_tools_use_character_name_instead_of_handle():
    hero = pc(name="GraceVale")
    board = make(rng=ScriptedRng(15), pcs={"erin": hero}, actors=("erin",))
    _, line, ok = run(board, "check", pc="GraceVale", test="Athletics", dc=10)
    assert ok
    assert "GraceVale Athletics" in line
    assert "erin" not in line


def test_a_wounded_foe_shows_hp_left_over_its_maximum_like_a_character():
    t = make(ScriptedRng(15, 4), foes=(OGRE,))
    _, line, _ = run(t, "attack", pc="ada", weapon="Longsword", foe="ogre-1")
    assert line.endswith(f"ogre-1 hp {59 - 4 - 3}/59")
    assert tools._hp(t.pcs["ada"]) == "ada hp 12/12"


def test_a_save_spell_wound_shows_the_same_foe_hp_shape():
    wiz = pc("Wizard")
    t = make(ScriptedRng(6, 6, 6, 1), pcs={"ada": wiz}, foes=(GOBLIN,))
    _, line, ok = run(
        t, "cast", pc="ada", spell="Burning Hands", foes=["goblin-1"], slot=1
    )
    assert ok and "goblin-1 hp 12/30" in line


def one(t, name, **args):
    after, line, ok = run(t, name, **args)
    assert ok, line
    return after


def refused(t, name, **args):
    after, line, ok = run(t, name, **args)
    assert not ok, line
    assert after is t
    return line


SWING = {"pc": "ada", "weapon": "Longsword", "foe": "ogre-1"}


def test_a_character_has_one_action_a_turn():
    t = make(ScriptedRng(15, 4), foes=(OGRE,))
    after = one(t, "attack", **SWING)
    assert refused(after, "attack", **SWING) == (
        "error: ada has no action left this turn"
    )


def test_an_attack_call_follows_attacks_per_action():
    fighter = pc(level=5)
    assert tools.rules.attacks_per_action(SRD, fighter) == 2
    t = make(ScriptedRng(15, 4, 15, 4), pcs={"ada": fighter}, foes=(OGRE,))
    after = one(one(t, "attack", **SWING), "attack", **SWING)
    assert "no action left" in refused(after, "attack", **SWING)


def test_an_attack_potion_or_spell_each_use_the_one_action():
    drinker = pc(gear={**pc().gear, tools.POTION: 1})
    t = make(ScriptedRng(15, 4, 2, 2), pcs={"ada": drinker}, foes=(OGRE,))
    after = one(t, "attack", **SWING)
    assert "no action left" in refused(after, "use", pc="ada", what=tools.POTION)
    potion = one(t, "use", pc="ada", what=tools.POTION)
    assert "no action left" in refused(potion, "attack", **SWING)
    wiz = make(ScriptedRng(15, 6, 15, 6), pcs={"ada": pc("Wizard")}, foes=(OGRE,))
    bolt = one(wiz, "cast", pc="ada", spell="Fire Bolt", foes=["ogre-1"])
    assert "no action left" in refused(
        bolt, "cast", pc="ada", spell="Fire Bolt", foes=["ogre-1"]
    )


def test_preserve_life_takes_the_action():
    priest = pc("Cleric", level=2, uses=uses_max(SRD, "Cleric", 2))
    t = make(
        ScriptedRng(15, 4),
        pcs={"ada": priest, "bob": pc(name="bob", hp=2, hp_max=20)},
        foes=(OGRE,),
    )
    after = one(t, "use", pc="ada", what="Preserve Life", target="bob")
    assert "no action left" in refused(
        after, "attack", pc="ada", weapon="Mace", foe="ogre-1"
    )


def test_a_bonus_action_spell_leaves_the_action_and_is_used_once():
    cleric = pc("Cleric", hp=1)
    t = make(ScriptedRng(2, 2, 2, 4), pcs={"ada": cleric, "bob": pc(name="bob")})
    word = one(t, "cast", pc="ada", spell="Healing Word", target="ada")
    assert "no bonus action left" in refused(
        word, "cast", pc="ada", spell="Healing Word", target="ada"
    )
    one(word, "cast", pc="ada", spell="Cure Wounds", target="ada")


def test_second_wind_is_the_bonus_action_and_leaves_the_action():
    fighter = pc(level=2, hp=1, hp_max=30, uses=uses_max(SRD, "Fighter", 2))
    t = make(ScriptedRng(5, 15, 4), pcs={"ada": fighter}, foes=(OGRE,))
    wind = one(t, "use", pc="ada", what="Second Wind")
    assert wind.acted
    one(wind, "attack", **SWING)


def test_a_reaction_spell_costs_neither_action():
    wiz = make(ScriptedRng(15, 6), pcs={"ada": pc("Wizard")}, foes=(OGRE,))
    shield = one(wiz, "cast", pc="ada", spell="Shield")
    one(shield, "cast", pc="ada", spell="Fire Bolt", foes=["ogre-1"])


def test_action_surge_grants_one_more_action_and_costs_none():
    fighter = pc(level=2, uses=uses_max(SRD, "Fighter", 2))
    t = make(ScriptedRng(15, 4, 15, 4), pcs={"ada": fighter}, foes=(OGRE,))
    swung = one(t, "attack", **SWING)
    surged = one(swung, "use", pc="ada", what="Action Surge")
    again = one(surged, "attack", **SWING)
    assert "no action left" in refused(again, "attack", **SWING)
    assert "no Action Surge use left" in refused(
        surged, "use", pc="ada", what="Action Surge"
    )


def test_action_surge_before_the_attacks_also_grants_the_action():
    fighter = pc(level=2, uses=uses_max(SRD, "Fighter", 2))
    t = make(ScriptedRng(15, 4, 15, 4), pcs={"ada": fighter}, foes=(OGRE,))
    surged = one(t, "use", pc="ada", what="Action Surge")
    one(one(surged, "attack", **SWING), "attack", **SWING)


def test_each_speaker_has_their_own_action():
    t = make(ScriptedRng(15, 4, 15, 4), actors=("ada", "bob"), foes=(OGRE,))
    after = one(t, "attack", **SWING)
    one(after, "attack", **{**SWING, "pc": "bob"})


def test_a_refused_call_does_not_spend_the_action():
    t = make(ScriptedRng(15, 4), foes=(OGRE,))
    refused(t, "attack", pc="ada", weapon="Vorpal Blade", foe="ogre-1")
    one(t, "attack", **SWING)


def test_a_foe_attacks_once_a_turn_and_each_foe_has_its_own():
    other = {**KOBOLD, "id": "kobold-2"}
    t = make(ScriptedRng(20, 3, 3, 20, 3, 3), actors=(), foes=(KOBOLD, other))
    bite = {"attack": "Dagger", "pc": "bob"}
    after = one(t, "foe_attack", foe="kobold-1", **bite)
    assert refused(after, "foe_attack", foe="kobold-1", **bite) == (
        "error: kobold-1 has no attacks left this turn"
    )
    one(after, "foe_attack", foe="kobold-2", **bite)


class Steady:
    """Hits without crits and rolls low damage, however many dice are asked for."""

    def randint(self, low, high):
        return 15 if high == 20 else 2


def test_a_multiattack_foe_uses_each_listed_attack_once():
    owlbear = tools.spawn("Owlbear", 1)
    assert SRD.monsters["Owlbear"]["multiattack"] == ["Beak", "Claws"]
    t = make(Steady(), actors=(), foes=(owlbear,))
    first = one(t, "foe_attack", foe="owlbear-1", attack="Beak", pc="bob")
    assert "no attacks left" in refused(
        first, "foe_attack", foe="owlbear-1", attack="Beak", pc="bob"
    )
    second = one(first, "foe_attack", foe="owlbear-1", attack="Claws", pc="bob")
    assert "no attacks left" in refused(
        second, "foe_attack", foe="owlbear-1", attack="Claws", pc="bob"
    )


def test_a_multiattack_naming_an_attack_twice_allows_it_twice(monkeypatch):
    monkeypatch.setitem(tools.srd().monsters["Owlbear"], "multiattack", ["Claws"] * 2)
    owlbear = tools.spawn("Owlbear", 1)
    t = make(Steady(), actors=(), foes=(owlbear,))
    claws = {"foe": "owlbear-1", "attack": "Claws", "pc": "bob"}
    twice = one(one(t, "foe_attack", **claws), "foe_attack", **claws)
    assert "no attacks left" in refused(twice, "foe_attack", **claws)
    assert "no attacks left" in refused(
        twice, "foe_attack", foe="owlbear-1", attack="Beak", pc="bob"
    )


def test_a_foe_without_multiattack_gets_one_attack_of_any_kind():
    kobold = tools.spawn("Kobold", 1)
    assert "multiattack" not in SRD.monsters["Kobold"]
    t = make(Steady(), actors=(), foes=(kobold,))
    after = one(t, "foe_attack", foe="kobold-1", attack="Dagger", pc="bob")
    assert "no attacks left" in refused(
        after, "foe_attack", foe="kobold-1", attack="Sling", pc="bob"
    )


def test_a_roll_reason_reaches_the_model_and_not_the_channel():
    _, line, ok, public = tools.run(
        make(ScriptedRng(4, 5)), "roll", {"dice": "2d6+3", "reason": "a trap"}
    )
    assert ok and line == "roll 2d6+3: 4+5+3 = 12 (a trap)"
    assert public == "roll 2d6+3: 4+5+3 = 12"
    assert tools.ASIDE not in line and tools.ASIDE not in public


def test_an_executor_line_splits_at_the_aside_into_public_and_model_parts(monkeypatch):
    monkeypatch.setitem(
        tools.EXECUTORS, "end_expedition", lambda t, a: (t, f"open{tools.ASIDE} secret")
    )
    _, line, ok, public = tools.run(make(), "end_expedition", {})
    assert ok and line == "open secret" and public == "open"


def test_a_failed_call_has_no_public_line():
    t = make()
    after, line, ok, public = tools.run(t, "roll", {"dice": "1d7"})
    assert not ok and after is t and line.startswith("error: ") and public == ""


@pytest.mark.parametrize("kind", ["chaos", "a@b.co", "caf\u00e9", "x" * 50, 5])
def test_a_damage_type_must_be_an_srd_damage_type(kind):
    refused(make(ScriptedRng(3)), "damage", pc="ada", dice="1d4", damage_type=kind)


def test_every_srd_damage_type_is_accepted_and_printed_in_its_srd_spelling():
    for kind in tools.DAMAGE_TYPES:
        t = make(ScriptedRng(3))
        _, line, ok = run(
            t, "damage", pc="ada", dice="1d4", damage_type=kind.upper(), reason="x"
        )
        assert ok and f"takes 3 {kind};" in line


def largest_crowds():
    most = {}
    for ring in range(1, 7):
        for party in range(1, 6):
            for index in range(1, len(SRD.monsters) + 1):
                name, count = encounters.foes(SRD, ring, party, Pick(index))
                most[name] = max(most.get(name, 0), count)
    return most


def test_the_longest_cast_result_fits_the_result_cap():
    class Lowest:
        def randint(self, low, high):
            return low

    wiz = pc("Wizard", name="w" * 24)
    spells = [n for n, s in SRD.spells.items() if "save" in s and "damage" in s]
    crowd = largest_crowds()
    longest = 0
    for spell in spells:
        for name, count in crowd.items():
            foes = tuple({**tools.spawn(name, n), "hp": 1} for n in range(1, count + 1))
            t = make(
                Lowest(),
                pcs={"ada": replace(wiz, spells=[spell], slots=[9] * 9)},
                foes=foes,
            )
            _, line = tools.EXECUTORS["cast"](
                t,
                {"pc": "ada", "spell": spell, "foes": [f["id"] for f in foes]},
            )
            longest = max(longest, len(line))
    assert 0 < longest <= tools.MAX_RESULT


SETBACK, DANGEROUS, DEADLY = (-1, 1), (-2, -1), (5, -2)


def at_site(spot=SETBACK, rng=None, stage=0, **changes):
    t = make(rng, here=spot, **changes)
    item = {**hexmap.hex_item(7, *spot, "2026-11-23", "0001"), "stage": stage}
    return replace(t, hexes={spot: item})


def stage_of(t):
    return t.hexes[t.expedition.hex]["stage"]


def explore(t, **args):
    return tools.run(t, "explore", {"pc": "ada", **args})


def test_the_test_sites_are_the_tiers_they_say():
    tiers = [hexmap.max_cr(hexmap.distance(s)) for s in (SETBACK, DANGEROUS, DEADLY)]
    assert tiers == [1, 2, 3]
    assert all(hexmap.feature(7, *s) for s in (SETBACK, DANGEROUS, DEADLY))


def test_a_passed_approach_check_costs_nothing_and_advances_the_site():
    after, line, ok, public = explore(at_site(rng=ScriptedRng(20, sides=ANY_DIE)))
    name = sites.site(7, *SETBACK).name
    assert ok and stage_of(after) == 1 and SETBACK in after.touched
    assert public.startswith(f"{name} 1/3 approach: ada Perception: d20 20+")
    assert "vs DC 10: success" in public and "takes" not in public
    assert after.pcs["ada"].hp == after.pcs["ada"].hp_max
    assert line.startswith(public) and sites.site(7, *SETBACK).stages[0] in line
    assert sites.site(7, *SETBACK).stages[0] not in public


@pytest.mark.parametrize(
    ("spot", "dc", "dice", "rolls"),
    [
        (SETBACK, 10, "1d10", (1, 4)),
        (DANGEROUS, 15, "2d10", (1, 4, 5)),
        (DEADLY, 20, "4d10", (1, 1, 1, 1, 1)),
    ],
)
def test_a_failed_approach_check_hurts_by_the_srd_trap_table_and_still_advances(
    spot, dc, dice, rolls
):
    after, _, ok, public = explore(at_site(spot, ScriptedRng(*rolls, sides=ANY_DIE)))
    hurt = sum(rolls[1:])
    assert ok and stage_of(after) == 1
    assert f"vs DC {dc}: fail; takes {hurt}; ada hp " in public
    assert after.pcs["ada"].hp == max(0, after.pcs["ada"].hp_max - hurt)
    assert sites.hazard(1, hexmap.max_cr(hexmap.distance(spot))) == dice


def test_hazard_damage_follows_the_acting_characters_level():
    t = at_site(
        rng=ScriptedRng(1, *([1] * 2), sides=ANY_DIE),
        pcs={"ada": pc(level=5, hp=50, hp_max=50)},
    )
    after, _, ok, public = explore(t)
    assert ok and "takes 2;" in public


def met_guardians(t):
    return replace(t, expedition=replace(t.expedition, spent=(tools.GUARDIANS,)))


def test_the_guardians_are_fitted_to_the_tier_like_an_encounter():
    t = at_site(rng=Rolls(1), stage=1)
    after, line, ok, public = explore(t)
    assert ok and stage_of(after) == 2 and after.expedition.foes
    assert public.startswith(f"{sites.site(7, *SETBACK).name} 2/3 challenge: ")
    foe = after.expedition.foes[0]
    ids = ", ".join(f["id"] for f in after.expedition.foes)
    assert public.endswith(
        f"{ids} hp {foe['hp']}/{foe['hp_max']} AC {tools._foe_ac(foe)}"
    )
    for foe in after.expedition.foes:
        assert Fraction(SRD.monsters[foe["name"]]["cr"]) <= hexmap.max_cr(1)


@pytest.mark.parametrize(("stage", "rolls"), [(0, (20,)), (1, (1,)), (2, (3, 4))])
def test_no_stage_is_refused_because_the_visit_had_its_encounter(stage, rolls):
    t = met_guardians(at_site(rng=Rolls(*rolls), stage=stage))
    spent = (*t.expedition.spent, tools.ENCOUNTER)
    after, _, ok, _ = explore(replace(t, expedition=replace(t.expedition, spent=spent)))
    assert ok and stage_of(after) == stage + 1


def test_the_guardians_leave_the_visits_encounter_unspent():
    after, _, _, _ = explore(at_site(rng=Rolls(1), stage=1))
    assert tools.ENCOUNTER not in after.expedition.spent
    assert tools.GUARDIANS in after.expedition.spent


def test_the_sanctum_opens_only_to_a_party_that_met_the_guardians_this_visit():
    t = at_site(rng=Rolls(1), stage=2)
    after, _, ok, public = explore(t)
    assert ok and stage_of(after) == 2 and after.expedition.foes
    assert f"{sites.site(7, *SETBACK).name} 2/3 challenge: " in public
    assert after.pcs["ada"].money == t.pcs["ada"].money


def test_the_sanctum_pays_the_loot_roll_and_clears_the_site():
    t = met_guardians(at_site(rng=ScriptedRng(3, 4, sides=ANY_DIE), stage=2))
    after, _, ok, public = explore(t)
    assert ok and stage_of(after) == 3
    assert public.endswith("loot 700 cp, 350 cp each to 2; site cleared")
    assert after.pcs["ada"].money == t.pcs["ada"].money + 350
    assert after.expedition.loots == 0 and not after.expedition.done


def test_a_cleared_target_site_marks_the_expedition_done():
    t = at_site(rng=ScriptedRng(3, 4, sides=ANY_DIE), stage=2, target=SETBACK)
    assert explore(met_guardians(t))[0].expedition.done
    other = at_site(rng=ScriptedRng(3, 4, sides=ANY_DIE), stage=2, target=(1, 1))
    assert not explore(met_guardians(other))[0].expedition.done


def test_the_sanctum_is_refused_while_guardians_stand():
    t = with_foes(
        met_guardians(at_site(rng=ScriptedRng(3, 4, sides=ANY_DIE), stage=2)), KOBOLD
    )
    assert not explore(t)[2]


def test_explore_is_refused_with_foes_without_a_site_and_on_a_cleared_site():
    assert not explore(with_foes(at_site(), KOBOLD))[2]
    assert not explore(make(here=(0, 0)))[2]
    bare = make(here=(1, 0))
    bare = replace(
        bare, hexes={(1, 0): {**hexmap.hex_item(7, 1, 0, "d", "0001"), "feature": None}}
    )
    assert not explore(bare)[2]
    _, line, ok, _ = explore(at_site(stage=3))
    assert not ok and "cleared" in line


def test_explore_takes_the_speakers_action():
    t = at_site(rng=ScriptedRng(20, 20, sides=ANY_DIE))
    after, _, ok, _ = explore(t)
    again = explore(after)
    assert ok and not again[2] and "no action" in again[1]
    assert not explore(at_site(actors=("bob",)))[2]


class Rolls:
    """Plays `first` in order, each cut to its die, then always rolls the top face."""

    def __init__(self, *first):
        self.first = list(first)

    def randint(self, low, high):
        return min(self.first.pop(0), high) if self.first else high


def longest_explore(spot, stage, *first, guardian=None, party=1):
    worst = pc(name="w" * 24, level=5, hp=1, hp_max=999)
    crew = {f"p{n}": pc(name=f"p{n}") for n in range(party - 1)}
    t = at_site(spot, Rolls(*first), stage=stage, pcs={"ada": worst, **crew})
    if guardian:
        item = {**t.hexes[spot], "guardian": guardian}
        t = replace(t, hexes={spot: item})
    return len(
        tools.EXECUTORS["explore"](t, {"pc": "ada"})[1].partition(tools.ASIDE)[0]
    )


def test_the_longest_explore_result_fits_the_result_cap():
    lengths = []
    for spot in (SETBACK, DANGEROUS, DEADLY):
        lengths.append(longest_explore(spot, 0, 1))
        lengths.append(longest_explore(spot, 2))
        for name in SRD.monsters:
            for party in range(1, 6):
                lengths.append(longest_explore(spot, 1, guardian=name, party=party))
    assert 0 < max(lengths) <= tools.MAX_RESULT


RING_SITES = {1: (-1, 1), 2: (-2, 0), 3: (-3, 0), 4: (-4, 2), 5: (-5, 5), 6: (-5, -1)}


class Pick:
    def __init__(self, index):
        self.index = index

    def randint(self, low, high):
        return min(self.index, high)


def budget_draws():
    """Every (ring, party, draw index, monster) the budget can field, the draw index being
    the roll that picks the monster from the ring's pool."""
    draws = set()
    for ring in RING_SITES:
        for party in range(1, 6):
            for index in range(1, len(SRD.monsters) + 1):
                name, _ = encounters.foes(SRD, ring, party, Pick(index))
                draws.add((ring, party, index, name))
    return sorted(draws)


def crew_of(party):
    crew = {f"p{n}": pc(name=f"p{n}") for n in range(party - 1)}
    return {"ada": pc(name="w" * 24, level=5, hp=1, hp_max=999), **crew}


def assert_whole(foes, public, line):
    assert not public.endswith("...") and len(public) <= tools.MAX_RESULT
    assert all(f["id"] in public for f in foes)
    assert not line.endswith("...") and len(line) <= tools.MAX_RESULT


def test_every_foe_the_budget_can_field_is_named_whole_in_an_explore_result():
    for ring, party, _, name in budget_draws():
        spot = RING_SITES[ring]
        t = at_site(spot, Rolls(), stage=1, pcs=crew_of(party))
        item = {**t.hexes[spot], "guardian": name}
        after, line, ok, public = explore(replace(t, hexes={spot: item}))
        assert ok, (ring, party, name)
        assert_whole(after.expedition.foes, public, line)
        assert f"scene: {sites.site(7, *spot).stages[1]}" in line


def test_every_foe_the_budget_can_field_is_named_whole_in_an_encounter_result():
    for ring, party, index, _ in budget_draws():
        t = make(Pick(index), here=RING_SITES[ring], pcs=crew_of(party))
        after, line, ok, public = tools.run(t, "encounter", {})
        assert ok, (ring, party, index)
        assert_whole(after.expedition.foes, public, line)


MARKER = "ZZMARKER"
VALID = {
    "roll": {"dice": "1d6"},
    "check": {"pc": "ada", "test": "Stealth", "dc": 10},
    "attack": {"pc": "ada", "weapon": "Longsword", "foe": "kobold-1"},
    "cast": {"pc": "ada", "spell": "Fire Bolt", "foes": ["kobold-1"]},
    "use": {"pc": "ada", "what": "Second Wind"},
    "foe_attack": {"foe": "kobold-1", "attack": "Dagger", "pc": "ada"},
    "damage": {"pc": "ada", "dice": "1d4", "damage_type": "fire"},
    "death_save": {"pc": "ada"},
    "move": {"direction": "e"},
    "encounter": {},
    "explore": {"pc": "ada"},
    "loot": {},
    "rest": {"pc": "ada"},
    "long_rest": {"pc": "ada"},
    "note_hex": {"text": "a cold spring"},
    "end_expedition": {},
}


def free_text(spec):
    return [
        key
        for key, prop in spec.schema["properties"].items()
        if prop["type"] == "string" and "enum" not in prop
    ]


def test_every_tool_has_a_valid_call_for_the_class_test():
    assert set(VALID) == {spec.name for spec in tools.SPECS}


@pytest.mark.parametrize("spec", tools.SPECS, ids=lambda spec: spec.name)
def test_free_text_a_model_writes_never_reaches_the_public_line(spec):
    base, _, _ = run(make(Steady()), "move", direction="e")
    here = replace(
        base,
        moved=False,
        expedition=replace(base.expedition, hex=(1, 0), foes=(KOBOLD,)),
    )
    for key in free_text(spec):
        args = {**VALID[spec.name], key: MARKER}
        _, _, _, public = tools.run(here, spec.name, args)
        assert MARKER not in public, (spec.name, key)


@pytest.mark.parametrize(("name", "key"), [("roll", "reason"), ("note_hex", "text")])
def test_the_model_reads_the_free_text_it_wrote(name, key):
    base, _, _ = run(make(Steady()), "move", direction="e")
    _, line, ok, public = tools.run(base, name, {**VALID[name], key: MARKER})
    assert ok and MARKER in line and MARKER not in public


def test_a_hexs_stored_notes_reach_the_model_and_not_the_channel():
    t, _, _ = run(make(), "move", direction="e")
    t, _, _ = run(t, "note_hex", text=MARKER)
    back = replace(t, expedition=replace(t.expedition, hex=(0, 0)), moved=False)
    after, line, ok, public = tools.run(back, "move", {"direction": "e"})
    assert ok and f"note: {MARKER}." in line
    assert MARKER not in public and public.endswith(
        f"ring {hexmap.distance((1, 0))}; town 1 hex w"
    )
    assert after.expedition.log[-1] == public


def led(ada="alive", bob=None, actors=("ada", "hire:1"), **changes):
    """ada, her hireling Bram and, when given, bob in that state."""
    party = {"ada": pc(status=ada, hp=0 if ada != "alive" else 10)}
    if bob:
        party["bob"] = pc(name="bob", status=bob, hp=0 if bob != "alive" else 10)
    party["hire:1"] = pc(name="Bram", hirer="ada")
    return make(pcs=party, actors=actors, **changes)


@pytest.mark.parametrize(
    "ada,bob,actors,allowed",
    [
        ("alive", None, ("ada", "hire:1"), True),
        ("dead", "alive", ("ada", "hire:1"), False),
        ("dying", "alive", ("ada", "hire:1"), False),
        ("dead", "alive", ("bob",), True),
        ("dying", None, ("ada", "hire:1"), True),
        ("dead", "dying", ("ada", "hire:1"), True),
    ],
)
def test_a_hireling_moves_the_party_only_when_no_player_stands(
    ada, bob, actors, allowed
):
    assert run(led(ada, bob, actors), "move", direction="e")[2] is allowed


def test_explore_is_refused_when_every_player_is_dead():
    t = at_site(rng=ScriptedRng(20, sides=ANY_DIE))
    party = {"ada": pc(status="dead", hp=0), "hire:1": pc(name="Bram", hirer="ada")}
    t = replace(t, pcs=party, actors=frozenset(("ada", "hire:1")))

    after, line, ok = run(t, "explore", pc="Bram")

    assert not ok and "player" in line
    assert after == t


def test_every_speaker_bound_tool_includes_the_hireling():
    # `attack` needs a foe, and a hireling's attack in a fight is code's.
    bound = {"check", "cast", "use", "death_save", "explore"}
    bound |= {"rest", "long_rest"}
    phrase = "speaker's character or hireling"
    assert {s.name for s in tools.SPECS if phrase in s.description} == bound
    refused = run(led(bob="alive"), "rest", pc="bob")[1]
    assert phrase in refused
