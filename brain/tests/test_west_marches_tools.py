import json
from dataclasses import replace
from fractions import Fraction

from brain.tests.west_marches_support import SRD, ScriptedRng
from brain.west_marches import expedition, hexmap, table, tools
from brain.west_marches.characters import build, modifier, uses_max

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
    exp = expedition.propose("0001", "ada", "find the tower", [])
    for handle in list(party)[1:]:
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
    )


def run(t, name, **args):
    return tools.run(t, name, args)


def with_foes(t, *foes):
    return replace(t, expedition=replace(t.expedition, foes=foes))


def test_every_spec_is_json_and_has_an_executor():
    names = [spec.name for spec in tools.SPECS]
    assert len(names) == len(set(names)) == 14
    assert set(names) == set(tools.EXECUTORS)
    for spec in tools.SPECS:
        assert spec.description
        assert json.loads(json.dumps(spec.schema)) == spec.schema
        assert spec.schema["type"] == "object"
        assert set(spec.schema["required"]) <= set(spec.schema["properties"])


def test_a_result_is_logged_on_the_expedition():
    t, line, ok = run(make(ScriptedRng(4, 3)), "roll", dice="2d6+1", reason="trap")
    assert ok
    assert line == "roll 2d6+1 (trap): 4+3+1 = 8"
    assert t.expedition.log == (line,)


def test_a_long_or_non_ascii_result_is_cut_to_ascii_and_160_chars():
    reason = "café " + "x" * 300
    _, line, ok = run(make(ScriptedRng(4)), "roll", dice="1d4", reason=reason)
    assert ok and len(line) <= tools.MAX_RESULT
    assert line.isascii()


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
        after, line, ok = tools.run(t, name, args)
        assert not ok, name
        assert "did not speak" in line
        assert after is t


def test_the_dead_the_dying_and_the_stable_do_not_act():
    for status in ("dead", "dying", "stable"):
        t = make(pcs={"ada": pc(status=status, hp=0), "bob": pc(name="bob")})
        _, line, ok = run(t, "check", pc="ada", test="Stealth", dc=10)
        assert not ok and status in line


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
        f"{damage} slashing; ogre-1 59>{59 - damage}"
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
    assert ok and line.endswith("kobold-1 1>0 down +25xp")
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


def test_moving_home_says_so_and_writes_no_hex():
    t = make(here=(1, 0))
    after, line, ok = run(t, "move", direction="w")
    assert ok and line == "moved w to town"
    assert after.hexes == {} and after.touched == frozenset()


def test_an_encounter_fits_the_tier_and_is_refused_in_town_or_while_foes_stand():
    far = make(ScriptedRng(1, 2, sides=ANY_DIE), here=(1, 0))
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
    far = make(ScriptedRng(1, 2, sides=ANY_DIE), here=(1, 0))
    after, _, _ = run(far, "encounter")
    cleared = replace(after, expedition=replace(after.expedition, foes=()))
    again, line, ok = run(cleared, "encounter")
    assert not ok and "already" in line
    moved, _, _ = run(cleared, "move", direction="e")
    assert moved.expedition.spent == ()
    back, _, _ = run(
        replace(moved, rng=ScriptedRng(1, 2, sides=ANY_DIE)), "move", direction="w"
    )
    assert run(replace(back, rng=ScriptedRng(1, 2, sides=ANY_DIE)), "encounter")[2]


def test_an_encounter_in_town_says_so():
    _, line, ok = run(make(ScriptedRng(1, 2, sides=ANY_DIE)), "encounter")
    assert not ok and "town" in line


def test_a_deeper_hex_can_roll_a_tougher_monster():
    pick = sorted(SRD.monsters).index("Owlbear") + 1
    deep = make(ScriptedRng(pick, sides=ANY_DIE), here=(5, 0))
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
    from brain.west_marches import rules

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
    from brain.west_marches import rules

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
