from dataclasses import replace

import pytest

from camosur.brain.west_marches import characters, expedition, journal
from camosur.brain.west_marches.characters import build
from camosur.brain.west_marches.commands import TEXT
from camosur.brain.west_marches.srd import SRD_DIR, Srd

srd = Srd.load(SRD_DIR)
NOW = 1_800_000_000.0
HOUR = 3600.0


def pc(name, **changes):
    return replace(build(srd, name, "Human", "Fighter"), **changes)


def proposed(*party, id_="0001"):
    exp = expedition.propose(id_, party[0], "find the tower", [], policy=TEXT)
    for handle in party[1:]:
        exp = expedition.join(exp, handle, [])
    return exp


def active(*party, now=NOW):
    exp = proposed(*party)
    pcs = {h: pc(h) for h in party}
    return expedition.start(exp, pcs, now)


def test_propose_makes_a_proposal_led_by_the_proposer():
    exp = expedition.propose("0001", "ada", "find the tower", [], policy=TEXT)
    assert (exp.leader, exp.party, exp.status) == ("ada", ("ada",), "proposed")
    assert exp.hex == (0, 0)
    assert exp.log == ()


def test_item_round_trip():
    exp = expedition.add_log(proposed("ada", "bo"), "found a door")
    assert expedition.Expedition.from_item(exp.item()) == exp


def test_one_pc_per_open_expedition():
    other = proposed("ada")
    with pytest.raises(expedition.ExpeditionError, match="already"):
        expedition.propose("0002", "ada", "again", [other], policy=TEXT)
    with pytest.raises(expedition.ExpeditionError, match="already"):
        expedition.join(proposed("bo", id_="0002"), "ada", [other])
    done = expedition.leave(other, "ada", NOW)
    assert expedition.propose("0002", "ada", "again", [done], policy=TEXT).party == (
        "ada",
    )


def test_join_only_a_proposal_and_not_twice():
    exp = proposed("ada")
    with pytest.raises(expedition.ExpeditionError, match="already"):
        expedition.join(exp, "ada", [])
    with pytest.raises(expedition.ExpeditionError, match="proposed"):
        expedition.join(active("ada")[0], "bo", [])


def test_leave_passes_leadership_and_closes_an_empty_proposal():
    exp = proposed("ada", "bo", "cy")
    after = expedition.leave(exp, "ada", NOW)
    assert (after.leader, after.party, after.status) == ("bo", ("bo", "cy"), "proposed")
    assert expedition.leave(after, "cy", NOW).leader == "bo"
    empty = expedition.leave(expedition.leave(after, "bo", NOW), "cy", NOW)
    assert (empty.status, empty.ended, empty.party) == ("done", NOW, ())


def test_leave_requires_membership():
    with pytest.raises(expedition.ExpeditionError, match="not in"):
        expedition.leave(proposed("ada"), "bo", NOW)


def test_start_only_from_proposed():
    exp = proposed("ada", "bo")
    pcs = {"ada": pc("Ada"), "bo": pc("Bo")}
    started, out = expedition.start(exp, pcs, NOW)
    assert (started.status, started.started) == ("active", NOW)
    assert all(c.expedition == "0001" for c in out.values())
    with pytest.raises(expedition.ExpeditionError, match="proposed"):
        expedition.start(started, out, NOW)


def test_start_needs_every_pc_alive_and_in_town():
    exp = proposed("ada", "bo")
    with pytest.raises(expedition.ExpeditionError, match="bo"):
        expedition.start(
            exp, {"ada": pc("Ada"), "bo": pc("Bo", status=characters.DEAD)}, NOW
        )
    with pytest.raises(expedition.ExpeditionError, match="bo"):
        expedition.start(
            exp, {"ada": pc("Ada"), "bo": pc("Bo", expedition="0009")}, NOW
        )
    with pytest.raises(expedition.ExpeditionError, match="bo"):
        expedition.start(exp, {"ada": pc("Ada")}, NOW)


def test_end_only_an_active_expedition():
    exp, _ = active("ada")
    ended = expedition.end(exp, NOW + 5)
    assert (ended.status, ended.ended) == ("done", NOW + 5)
    with pytest.raises(expedition.ExpeditionError, match="active"):
        expedition.end(ended, NOW + 6)
    with pytest.raises(expedition.ExpeditionError, match="active"):
        expedition.end(proposed("ada"), NOW)


def test_an_expedition_ends_after_the_idle_limit_without_a_turn():
    exp, _ = active("ada")
    idle = expedition.DEFAULT_IDLE_S
    assert idle == 3 * HOUR
    assert not expedition.timed_out(exp, NOW + idle - 1, idle)
    assert expedition.timed_out(exp, NOW + idle, idle)
    assert not expedition.timed_out(proposed("ada"), NOW + 99 * HOUR, idle)
    assert not expedition.timed_out(expedition.end(exp, NOW), NOW + 99 * HOUR, idle)


def test_a_party_turn_resets_the_idle_clock():
    exp, _ = active("ada", now=NOW - 5 * HOUR)
    exp = replace(exp, last_turn=NOW - HOUR)
    assert not expedition.timed_out(exp, NOW, 3 * HOUR)
    assert expedition.timed_out(exp, NOW + 2 * HOUR, 3 * HOUR)


def test_an_expedition_stored_by_0_14_loads():
    exp, _ = active("ada")
    item = exp.item()
    del item["last_turn"]
    loaded = expedition.Expedition.from_item(item)
    assert loaded.last_turn is None
    assert expedition.idle_since(loaded) == NOW


def test_an_expedition_stored_before_pausing_loads_as_not_paused():
    exp, _ = active("ada")
    item = exp.item()
    del item["paused"]
    assert not expedition.Expedition.from_item(item).paused


def test_pause_marks_only_an_active_expedition_and_round_trips():
    exp, _ = active("ada")
    paused = expedition.pause(exp)
    assert paused.paused
    assert expedition.Expedition.from_item(paused.item()) == paused
    assert expedition.pause(proposed("ada")) == proposed("ada")
    done = expedition.end(exp, NOW)
    assert expedition.pause(done) == done


def test_a_paused_expedition_never_times_out():
    exp, _ = active("ada")
    paused = expedition.pause(exp)
    idle = expedition.DEFAULT_IDLE_S
    assert expedition.timed_out(exp, NOW + idle, idle)
    assert not expedition.timed_out(paused, NOW + 99 * HOUR, idle)


def test_log_is_capped_at_sixty_keeping_the_newest():
    exp = proposed("ada")
    for n in range(65):
        exp = expedition.add_log(exp, f"line {n}")
    assert len(exp.log) == 60
    assert exp.log[0] == "line 5"
    assert exp.log[-1] == "line 64"


def test_returned_clears_expedition_and_splits_xp():
    exp, pcs = active("ada", "bo")
    exp = expedition.end(replace(exp, xp=600), NOW)
    back = expedition.returned(srd, exp, pcs)
    assert all(c.expedition is None for c in back.values())
    assert back["ada"].xp == back["bo"].xp == 300
    assert back["ada"].level == 2


def test_returned_gives_the_dead_no_xp_and_needs_a_finished_expedition():
    exp, pcs = active("ada", "bo")
    with pytest.raises(expedition.ExpeditionError, match="done"):
        expedition.returned(srd, exp, pcs)
    pcs["bo"] = replace(pcs["bo"], status=characters.DEAD)
    back = expedition.returned(srd, expedition.end(replace(exp, xp=100), NOW), pcs)
    assert back["bo"].xp == 0
    assert back["bo"].expedition is None
    assert back["ada"].xp == 100


def came_home(status, **changes):
    exp, pcs = active("ada")
    pcs["ada"] = replace(pcs["ada"], status=status, **changes)
    return expedition.returned(srd, expedition.end(exp, NOW), pcs)["ada"]


def test_a_dying_character_brought_home_wakes_with_1_hp():
    back = came_home(characters.DYING, hp=0, death_successes=1, death_failures=2)
    assert (back.status, back.hp) == (characters.ALIVE, 1)
    assert (back.death_successes, back.death_failures) == (0, 0)


def test_a_stable_character_brought_home_wakes_with_1_hp():
    back = came_home(characters.STABLE, hp=0, death_successes=3)
    assert (back.status, back.hp) == (characters.ALIVE, 1)
    assert back.death_successes == 0


def test_the_dead_stay_dead_at_home():
    back = came_home(characters.DEAD, hp=0)
    assert (back.status, back.hp) == (characters.DEAD, 0)


def test_returned_weighs_a_hireling_as_half_a_share_and_gives_it_no_xp():
    exp, pcs = active("ada", "bo")
    pcs["hire:1"] = pc("Bram", hirer="ada")
    back = expedition.returned(srd, expedition.end(replace(exp, xp=500), NOW), pcs)
    assert back["ada"].xp == back["bo"].xp == 200
    assert (back["hire:1"].xp, back["hire:1"].level) == (0, 1)


def test_returned_leaves_a_lone_player_every_odd_point():
    exp, pcs = active("ada")
    back = expedition.returned(srd, expedition.end(replace(exp, xp=101), NOW), pcs)
    assert back["ada"].xp == 101


def test_hirelings_of_names_the_keys_of_the_given_hirers():
    exp = proposed("ada", "bo")
    exp = replace(
        exp, hirelings={"hire:1": {"hirer": "ada"}, "hire:2": {"hirer": "bo"}}
    )
    assert expedition.hirelings_of(exp, frozenset({"bo"})) == {"hire:2"}
    assert expedition.hirelings_of(exp, frozenset()) == frozenset()


def test_with_sheets_writes_back_only_the_hirelings():
    exp = replace(proposed("ada"), hirelings={"hire:1": pc("Bram", hirer="ada").item()})
    pcs = {"ada": pc("ada", hp=1), "hire:1": pc("Bram", hirer="ada", hp=2)}
    written = expedition.with_sheets(exp, pcs)
    assert list(written.hirelings) == ["hire:1"]
    assert written.hirelings["hire:1"]["hp"] == 2
    assert written.party == ("ada",)


def test_summary_is_ascii_code_only_text():
    exp, _ = active("ada", "bo")
    exp = expedition.add_log(replace(exp, xp=40), "found a door")
    text = expedition.summary(srd, expedition.end(exp, NOW))
    assert text.isascii()
    assert "find the tower" in text
    assert "2 in the party" in text
    assert "40" in text


def test_summary_of_a_large_party_still_fits_a_journal_entry():
    party = tuple(f"player{n}" for n in range(60))
    exp = replace(proposed("ada"), party=party, goal="x" * expedition.GOAL_MAX)
    journal.entry("camosur", expedition.summary(srd, exp), exp.id, policy=TEXT)


def test_summary_of_a_large_party_with_a_paid_contract_still_fits_a_journal_entry():
    party = tuple(f"player{n}" for n in range(60))
    exp = replace(
        proposed("ada"),
        party=party,
        goal="x" * expedition.GOAL_MAX,
        target=(9, 9),
        done=True,
        xp=99999,
    )
    journal.entry("camosur", expedition.summary(srd, exp), exp.id, policy=TEXT)


def test_a_goal_with_an_identifier_is_refused():
    with pytest.raises(expedition.ExpeditionError, match="identifier"):
        expedition.propose(
            "0001", "ada", "mail ada@example.com the map", [], policy=TEXT
        )


def test_foes_round_trip_and_default_to_none():
    foe = {"id": "kobold-1", "name": "Kobold", "hp": 5, "hp_max": 5}
    exp = replace(proposed("ada"), foes=(foe,))
    assert expedition.Expedition.from_item(exp.item()) == exp
    assert exp.item()["foes"] == [foe]
    old = proposed("ada").item()
    del old["foes"], old["loots"]
    assert expedition.Expedition.from_item(old).foes == ()
    assert expedition.Expedition.from_item(old).loots == 0


def test_target_and_done_round_trip_and_default_to_no_target():
    plain = proposed("ada")
    assert (plain.target, plain.done) == (None, False)
    assert expedition.Expedition.from_item(plain.item()) == plain
    aimed = replace(plain, target=(2, -1), done=True)
    assert aimed.item()["target"] == [2, -1]
    assert expedition.Expedition.from_item(aimed.item()) == aimed


def test_propose_keeps_the_target_it_is_given():
    aimed = expedition.propose(
        "0001", "ada", "clear the cave", [], target=(2, -1), policy=TEXT
    )
    assert aimed.target == (2, -1)
    assert expedition.propose("0001", "ada", "wander", [], policy=TEXT).target is None


def test_add_xp_adds_to_the_expedition_pool():
    exp = replace(proposed("ada"), xp=40)
    assert expedition.add_xp(exp, 200).xp == 240


def test_summary_names_the_bounty_of_a_completed_contract_only():
    exp, _ = active("ada", "bo")
    exp = replace(exp, xp=250, target=(1, 0))
    open_ = expedition.summary(srd, expedition.end(exp, NOW))
    assert "ontract" not in open_
    done = expedition.summary(srd, expedition.end(replace(exp, done=True), NOW))
    assert done.startswith(open_)
    assert done.endswith("Contract completed: the bounty paid 200 xp and 700 cp.")
