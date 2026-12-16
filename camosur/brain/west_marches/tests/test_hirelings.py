from dataclasses import replace
from random import Random

import pytest
from margrave import (
    actions,
    characters,
    expedition,
    roster,
    table,
    town,
)
from margrave.characters import Character, CharacterError, build

from camosur.brain.west_marches.commands import TEXT
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.tests.support import (
    CAMPAIGN,
    away,
    hire,
    make,
    memory_repository,
    open_campaign,
    pc,
    proposal,
    propose_in,
    put,
)

NOW = 1_800_000_000.0
RICH = 5 * town.HIRELING_CP


def hirer(**changes):
    return replace(build("Ada", "Human", "Fighter"), **changes)


def seated(*handles, **changes):
    """A repository whose campaign seats a human fighter, with money to hire, for each handle."""
    repo = memory_repository()
    for handle in handles:
        sheet = pc(name=handle.title(), **{"money": RICH, **changes})
        assert repo.create_pc(CAMPAIGN, handle, sheet.item())
    return repo


def proposed(repo, *party):
    return propose_in(repo, party[0], *party[1:])


def hire_into(repo, exp, handle="ada", name="Bram", class_="Fighter"):
    """The hireling `handle` hires, and the expedition as stored after it."""
    hired = roster.hire(repo, CAMPAIGN, exp, handle, name, class_)
    assert hired is not None
    return hired.hireling, repo.expeditions(CAMPAIGN)[exp.id]


def test_hire_charges_the_wage_and_builds_a_human_at_the_hirers_level():
    assert town.HIRELING_CP == 200
    repo = seated("ada", level=3, money=500)
    exp = proposed(repo, "ada")
    hired = roster.hire(repo, CAMPAIGN, exp, "ada", "Bram", "Wizard")
    assert hired.paid.money == 300
    sheet = hired.hireling
    assert (sheet.name, sheet.race, sheet.class_) == ("Bram", "Human", "Wizard")
    assert (sheet.level, sheet.xp, sheet.money, sheet.hirer) == (3, 0, 0, "ada")
    assert Character.from_item(repo.pc(CAMPAIGN, "ada")).money == 300


def test_players_carry_no_hirer():
    assert hirer().hirer is None


def test_hire_refuses_the_poor_the_dead_and_the_away():
    for changes, match in (
        ({"money": town.HIRELING_CP - 1}, "afford"),
        ({"status": characters.DEAD}, "dead"),
        ({"expedition": "0001"}, "expedition"),
    ):
        repo = seated("ada")
        exp = proposed(repo, "ada")
        sheet = Character.from_item(repo.pc(CAMPAIGN, "ada"))
        repo.put_pc(CAMPAIGN, "ada", replace(sheet, **changes).item())
        with pytest.raises(town.TownError, match=match):
            roster.hire(repo, CAMPAIGN, exp, "ada", "Bram", "Fighter")


def test_hire_refuses_an_unknown_class():
    repo = seated("ada")
    with pytest.raises(CharacterError, match="unknown class"):
        roster.hire(repo, CAMPAIGN, proposed(repo, "ada"), "ada", "Bram", "Jester")


def test_refund_returns_the_wage_per_hireling():
    repo = seated("ada", money=5 + 2 * town.HIRELING_CP)
    exp = proposed(repo, "ada")
    for name in ("Bram", "Cora"):
        _, exp = hire_into(repo, exp, name=name)
    assert Character.from_item(repo.pc(CAMPAIGN, "ada")).money == 5
    assert roster.leave(repo, CAMPAIGN, exp, "ada", now=1.0)
    refunded = 5 + 2 * town.HIRELING_CP
    assert Character.from_item(repo.pc(CAMPAIGN, "ada")).money == refunded
    exp = proposed(repo, "ada")
    assert roster.leave(repo, CAMPAIGN, exp, "ada", now=2.0)
    assert Character.from_item(repo.pc(CAMPAIGN, "ada")).money == refunded


def test_hire_adds_numbered_hirelings_to_a_proposed_expedition():
    repo = seated("ada", "bob")
    exp = proposed(repo, "ada")
    bram, exp = hire_into(repo, exp, name="Bram")
    _, exp = hire_into(repo, exp, name="Cora")
    assert expedition.MAX_HIRELINGS == 2
    assert list(exp.hirelings) == ["hire:1", "hire:2"]
    assert exp.hirelings["hire:1"] == bram.item()
    assert exp.party == ("ada",)
    assert [c.name for c in expedition.hired_by(exp, "ada")] == ["Bram", "Cora"]
    assert expedition.hired_by(exp, "bob") == []


def test_hire_refuses_a_non_proposed_expedition():
    repo = seated("ada")
    active = replace(proposal(), status=expedition.ACTIVE, started=1.0)
    with pytest.raises(expedition.ExpeditionError, match="proposed"):
        roster.hire(repo, CAMPAIGN, active, "ada", "Bram", "Fighter")


def test_hire_refuses_a_third_hireling_for_one_hirer_but_not_a_second_hirer():
    repo = seated("ada", "bob")
    exp = proposed(repo, "ada", "bob")
    for name in ("Bram", "Cora"):
        _, exp = hire_into(repo, exp, name=name)
    with pytest.raises(expedition.ExpeditionError, match="2"):
        roster.hire(repo, CAMPAIGN, exp, "ada", "Dane", "Fighter")
    _, exp = hire_into(repo, exp, "bob", "Dane")
    assert [c.name for c in expedition.hired_by(exp, "bob")] == ["Dane"]


def test_hire_refuses_a_taken_name_ignoring_case():
    repo = seated("ada")
    exp = proposed(repo, "ada")
    _, exp = hire_into(repo, exp, name="Bram")
    with pytest.raises(expedition.ExpeditionError, match="bRAM"):
        roster.hire(repo, CAMPAIGN, exp, "ada", "bRAM", "Fighter")


def test_hireling_keys_are_never_reused():
    repo = seated("ada")
    exp = proposed(repo, "ada")
    for name in ("Bram", "Cora"):
        _, exp = hire_into(repo, exp, name=name)
    assert roster.dismiss(repo, CAMPAIGN, exp, "ada", "Bram")
    exp = repo.expeditions(CAMPAIGN)[exp.id]
    _, exp = hire_into(repo, exp, name="Dane")
    assert list(exp.hirelings) == ["hire:2", "hire:3"]


def test_dismiss_removes_the_named_hireling_ignoring_case():
    repo = seated("ada")
    _, exp = hire_into(repo, proposed(repo, "ada"))
    assert roster.dismiss(repo, CAMPAIGN, exp, "ada", "bram")
    assert repo.expeditions(CAMPAIGN)[exp.id].hirelings == {}


def test_dismiss_refuses_unknown_names_other_hirers_and_started_expeditions():
    repo = seated("ada", "bob")
    _, exp = hire_into(repo, proposed(repo, "ada", "bob"))
    with pytest.raises(expedition.ExpeditionError, match="Zed"):
        roster.dismiss(repo, CAMPAIGN, exp, "ada", "Zed")
    with pytest.raises(expedition.ExpeditionError, match="Bram"):
        roster.dismiss(repo, CAMPAIGN, exp, "bob", "Bram")
    active = replace(exp, status=expedition.ACTIVE, started=1.0)
    with pytest.raises(expedition.ExpeditionError, match="proposed"):
        roster.dismiss(repo, CAMPAIGN, active, "ada", "Bram")


def test_leave_drops_only_the_leavers_hirelings():
    repo = seated("ada", "bob")
    _, exp = hire_into(repo, proposed(repo, "ada", "bob"))
    _, exp = hire_into(repo, exp, "bob", "Dane")
    assert roster.leave(repo, CAMPAIGN, exp, "ada", now=5.0)
    left = repo.expeditions(CAMPAIGN)[exp.id]
    assert [c.name for c in expedition.hired_by(left, "bob")] == ["Dane"]
    assert expedition.hired_by(left, "ada") == []
    assert len(left.hirelings) == 1


def test_item_round_trips_hirelings():
    repo = seated("ada")
    _, exp = hire_into(repo, proposed(repo, "ada"))
    again = expedition.Expedition.from_item(exp.item())
    assert again == exp
    assert again.hirelings["hire:1"]["hirer"] == "ada"


def test_items_without_hirelings_or_hirer_still_load():
    item = proposal().item()
    del item["hirelings"]
    assert expedition.Expedition.from_item(item).hirelings == {}
    sheet = build("Ada", "Human", "Fighter").item()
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
        rng=Random(1),
        now=NOW,
        actors=frozenset(speakers),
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
    put(gs, CAMPAIGN, exp)
    before = Character.from_item(gs.pc(CAMPAIGN, "ada"))

    assert table.bring_home(campaign_store(store), CAMPAIGN, exp, now=NOW, policy=TEXT)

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
    put(gs, CAMPAIGN, exp)
    kill(store, "ada")

    assert table.bring_home(campaign_store(store), CAMPAIGN, exp, now=NOW, policy=TEXT)

    saved = gs.expedition(CAMPAIGN, exp.id)
    assert (saved.done, saved.xp) == (False, 100)
    assert stored_hireling(store, exp).money == 0


def test_encounters_are_budgeted_for_living_hirelings_too(store):
    def met(board):
        after, _ = actions.call(board, "encounter", {})
        return [foe["id"] for foe in after.expedition.foes]

    def players(*handles):
        return make(Random(1), {h: pc(name=h.title()) for h in handles}, here=(1, 0))

    exp = replace(hired_away(store), hex=(1, 0))
    assert met(at_table(store, exp, "ada")) == met(players("ada", "bob"))
    assert met(players("ada", "bob")) != met(players("ada"))


def test_hireling_keys_are_not_reused_after_every_hireling_is_gone():
    repo = seated("ada")
    _, exp = hire_into(repo, proposed(repo, "ada"))
    assert roster.dismiss(repo, CAMPAIGN, exp, "ada", "Bram")
    exp = repo.expeditions(CAMPAIGN)[exp.id]
    _, exp = hire_into(repo, exp, name="Cora")
    assert list(exp.hirelings) == ["hire:2"]
    assert [v["name"] for v in exp.departed.values()] == ["Bram"]


def test_items_without_departed_hirelings_still_load():
    item = proposal().item()
    del item["departed"]
    assert expedition.Expedition.from_item(item).departed == {}


def test_the_outcome_counts_hirelings_in_the_party():
    repo = seated("ada")
    _, exp = hire_into(repo, proposed(repo, "ada"))
    assert expedition.outcome(exp).startswith("2 in the party,")
