from dataclasses import replace
from random import Random

import pytest

from camosur.brain.tests.west_marches_support import CAMPAIGN, away, hire, open_campaign
from camosur.brain.west_marches import (
    campaigns,
    characters,
    encounters,
    expedition,
    rules,
    table,
    tools,
    town,
)
from camosur.brain.west_marches.characters import Character, CharacterError, build
from camosur.brain.west_marches.commands import TEXT
from camosur.brain.west_marches.srd import SRD_DIR, Srd
from camosur.brain.west_marches.store import campaign_store

srd = Srd.load(SRD_DIR)
NOW = 1_800_000_000.0


def hirer(**changes):
    return replace(build(srd, "Ada", "Human", "Fighter"), **changes)


def hired(name="Bram", handle="ada", class_="Fighter"):
    return town.hire(srd, hirer(), handle, name, class_)[1]


def proposed(*party):
    exp = expedition.propose("0001", party[0], "find the tower", [], policy=TEXT)
    for handle in party[1:]:
        exp = expedition.join(exp, handle, [])
    return exp


def test_hire_charges_the_wage_and_builds_a_human_at_the_hirers_level():
    assert town.HIRELING_CP == 200
    level_3 = rules.gain_xp(srd, hirer(), srd.xp["thresholds"][2])
    assert level_3.level == 3
    paid, sheet = town.hire(srd, replace(level_3, money=500), "ada", "Bram", "Wizard")
    assert paid.money == 300
    assert (sheet.name, sheet.race, sheet.class_) == ("Bram", "Human", "Wizard")
    assert (sheet.level, sheet.xp, sheet.money, sheet.hirer) == (3, 0, 0, "ada")


def test_players_carry_no_hirer():
    assert hirer().hirer is None


def test_hire_refuses_the_poor_the_dead_and_the_away():
    with pytest.raises(town.TownError, match="afford"):
        town.hire(srd, hirer(money=town.HIRELING_CP - 1), "ada", "Bram", "Fighter")
    with pytest.raises(town.TownError, match="dead"):
        town.hire(srd, hirer(status=characters.DEAD), "ada", "Bram", "Fighter")
    with pytest.raises(town.TownError, match="expedition"):
        town.hire(srd, hirer(expedition="0001"), "ada", "Bram", "Fighter")


def test_hire_refuses_an_unknown_class():
    with pytest.raises(CharacterError, match="unknown class"):
        town.hire(srd, hirer(), "ada", "Bram", "Jester")


def test_refund_returns_the_wage_per_hireling():
    assert town.refund(hirer(money=5), 2).money == 5 + 2 * town.HIRELING_CP
    assert town.refund(hirer(money=5), 0).money == 5


def test_hire_adds_numbered_hirelings_to_a_proposed_expedition():
    exp = expedition.hire(proposed("ada"), hired("Bram"), set())
    exp = expedition.hire(exp, hired("Cora"), {"Bram"})
    assert expedition.MAX_HIRELINGS == 2
    assert list(exp.hirelings) == ["hire:1", "hire:2"]
    assert exp.hirelings["hire:1"] == hired("Bram").item()
    assert exp.party == ("ada",)
    assert [c.name for c in expedition.hired_by(exp, "ada")] == ["Bram", "Cora"]
    assert expedition.hired_by(exp, "bob") == []


def test_hire_refuses_a_non_proposed_expedition():
    active = replace(proposed("ada"), status=expedition.ACTIVE, started=1.0)
    with pytest.raises(expedition.ExpeditionError, match="proposed"):
        expedition.hire(active, hired(), set())


def test_hire_refuses_a_third_hireling_for_one_hirer_but_not_a_second_hirer():
    exp = expedition.hire(proposed("ada", "bob"), hired("Bram"), set())
    exp = expedition.hire(exp, hired("Cora"), set())
    with pytest.raises(expedition.ExpeditionError, match="2"):
        expedition.hire(exp, hired("Dane"), set())
    exp = expedition.hire(exp, hired("Dane", handle="bob"), set())
    assert [c.name for c in expedition.hired_by(exp, "bob")] == ["Dane"]


def test_hire_refuses_a_taken_name_ignoring_case():
    with pytest.raises(expedition.ExpeditionError, match="Bram"):
        expedition.hire(proposed("ada"), hired("Bram"), {"bRAM"})


def test_hireling_keys_are_never_reused():
    exp = expedition.hire(proposed("ada"), hired("Bram"), set())
    exp = expedition.hire(exp, hired("Cora"), set())
    exp = expedition.dismiss(exp, "ada", "Bram")
    exp = expedition.hire(exp, hired("Dane"), set())
    assert list(exp.hirelings) == ["hire:2", "hire:3"]


def test_dismiss_removes_the_named_hireling_ignoring_case():
    exp = expedition.hire(proposed("ada"), hired("Bram"), set())
    assert expedition.dismiss(exp, "ada", "bram").hirelings == {}


def test_dismiss_refuses_unknown_names_other_hirers_and_started_expeditions():
    exp = expedition.hire(proposed("ada", "bob"), hired("Bram"), set())
    with pytest.raises(expedition.ExpeditionError, match="Zed"):
        expedition.dismiss(exp, "ada", "Zed")
    with pytest.raises(expedition.ExpeditionError, match="Bram"):
        expedition.dismiss(exp, "bob", "Bram")
    active = replace(exp, status=expedition.ACTIVE, started=1.0)
    with pytest.raises(expedition.ExpeditionError, match="proposed"):
        expedition.dismiss(active, "ada", "Bram")


def test_leave_drops_only_the_leavers_hirelings():
    exp = expedition.hire(proposed("ada", "bob"), hired("Bram"), set())
    exp = expedition.hire(exp, hired("Dane", handle="bob"), set())
    left = expedition.leave(exp, "ada", 5.0)
    assert [c.name for c in expedition.hired_by(left, "bob")] == ["Dane"]
    assert expedition.hired_by(left, "ada") == []
    assert len(left.hirelings) == 1


def test_item_round_trips_hirelings():
    exp = expedition.hire(proposed("ada"), hired("Bram"), set())
    again = expedition.Expedition.from_item(exp.item())
    assert again == exp
    assert again.hirelings["hire:1"]["hirer"] == "ada"


def test_items_without_hirelings_or_hirer_still_load():
    item = proposed("ada").item()
    del item["hirelings"]
    assert expedition.Expedition.from_item(item).hirelings == {}
    sheet = build(srd, "Ada", "Human", "Fighter").item()
    del sheet["hirer"]
    assert characters.Character.from_item(sheet).hirer is None


def hired_away(store, party=("ada",), **changes):
    open_campaign(store)
    return hire(store, away(store, NOW, party=party, xp=300), **changes)


def at_table(store, exp, *speakers):
    return table.load(
        campaign_store(store),
        CAMPAIGN,
        exp,
        Random(1),
        NOW,
        frozenset(speakers),
        policy=TEXT,
    )


def stored_hireling(store, exp):
    saved = campaign_store(store).expedition(CAMPAIGN, exp.id)
    return Character.from_item(saved.hirelings["hire:1"])


def kill(store, handle):
    gs = campaign_store(store)
    dead = replace(Character.from_item(gs.pc(CAMPAIGN, handle)), status="dead")
    gs.put_pc(CAMPAIGN, handle, dead.item())


def test_load_seats_the_hireling_after_the_players(store):
    exp = hired_away(store, party=("ada", "bob"))
    assert list(at_table(store, exp).pcs) == ["ada", "bob", "hire:1"]


def test_a_hireling_acts_only_when_its_hirer_speaks(store):
    exp = hired_away(store, party=("ada", "bob"))
    assert at_table(store, exp, "ada").actors == {"ada", "hire:1"}
    assert at_table(store, exp, "bob").actors == {"bob"}


def test_save_writes_the_hireling_into_the_expedition_and_not_as_a_pc(store):
    t = at_table(store, hired_away(store), "ada")
    hurt = replace(t.pcs["hire:1"], hp=1)
    assert table.save(campaign_store(store), replace(t, pcs={**t.pcs, "hire:1": hurt}))
    assert stored_hireling(store, t.expedition).hp == 1
    assert list(campaign_store(store).campaign_pcs(CAMPAIGN)) == ["ada"]
    assert campaign_store(store).expedition(CAMPAIGN, t.expedition.id).party == ("ada",)


def test_bring_home_pays_a_hireling_half_a_share_of_coin_and_no_xp(store):
    exp = hired_away(store)
    exp = replace(exp, target=(1, 0), done=True, xp=100)
    gs = campaign_store(store)
    assert campaigns.save_expedition(gs, CAMPAIGN, exp, {})
    before = Character.from_item(gs.pc(CAMPAIGN, "ada"))

    assert table.bring_home(campaign_store(store), CAMPAIGN, exp, NOW, policy=TEXT)

    after = Character.from_item(gs.pc(CAMPAIGN, "ada"))
    assert after.xp - before.xp == (100 + 200) * 2 // 3
    assert after.money - before.money == 700 * 2 // 3 + 1
    hireling = stored_hireling(store, exp)
    assert (hireling.money, hireling.xp, hireling.level) == (700 // 3, 0, 1)
    assert list(gs.campaign_pcs(CAMPAIGN)) == ["ada"]
    assert gs.expedition(CAMPAIGN, exp.id).party == ("ada",)


def test_a_hireling_alone_completes_no_contract(store):
    exp = replace(hired_away(store), target=(1, 0), done=True, xp=100)
    gs = campaign_store(store)
    assert campaigns.save_expedition(gs, CAMPAIGN, exp, {})
    kill(store, "ada")

    assert table.bring_home(campaign_store(store), CAMPAIGN, exp, NOW, policy=TEXT)

    saved = gs.expedition(CAMPAIGN, exp.id)
    assert (saved.done, saved.xp) == (False, 100)
    assert stored_hireling(store, exp).money == 0


def test_encounters_are_budgeted_for_living_hirelings_too(store, monkeypatch):
    sizes = []

    def fielded(srd_, ring, living, rng, kind=None):
        sizes.append(living)
        return "Goblin", 1

    monkeypatch.setattr(encounters, "foes", fielded)
    exp = replace(hired_away(store), hex=(1, 0))
    tools.run(at_table(store, exp, "ada"), "encounter", {})
    assert sizes == [2]


def test_hireling_keys_are_not_reused_after_every_hireling_is_gone():
    exp = expedition.hire(proposed("ada"), hired("Bram"), set())
    exp = expedition.dismiss(exp, "ada", "Bram")
    exp = expedition.hire(exp, hired("Cora"), set())
    assert list(exp.hirelings) == ["hire:2"]
    assert [v["name"] for v in exp.departed.values()] == ["Bram"]


def test_items_without_departed_hirelings_still_load():
    item = proposed("ada").item()
    del item["departed"]
    assert expedition.Expedition.from_item(item).departed == {}


def test_the_outcome_counts_hirelings_in_the_party():
    exp = expedition.hire(proposed("ada"), hired(), ())
    assert expedition.outcome(srd, exp).startswith("2 in the party,")
