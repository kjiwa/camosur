from dataclasses import replace
from random import Random

from camosur.brain.tests.west_marches_support import (
    CAMPAIGN,
    SRD,
    away,
    discover_hex,
    open_campaign,
)
from camosur.brain.west_marches import expedition, table
from camosur.brain.west_marches.characters import Character, build
from camosur.brain.west_marches.store import campaign_store

HOUR = 3600.0
NOW = 1_800_000_000.0


def loaded(store, **kwargs):
    open_campaign(store)
    exp = away(store, NOW - HOUR, **kwargs)
    return table.load(store, CAMPAIGN, exp, Random(1), NOW, frozenset({"ada"}))


def test_load_reads_the_campaign_party_and_hexes(store):
    discover_hex(campaign_store(store), CAMPAIGN, 1, 0, {"terrain": "F", "notes": []})
    t = loaded(store)
    assert (t.campaign, t.seed, t.expedition.status) == (CAMPAIGN, 7, "active")
    assert sorted(t.pcs) == ["ada", "bob"]
    assert t.hexes == {(1, 0): {"terrain": "F", "notes": []}}
    assert t.actors == frozenset({"ada"})
    assert not t.ending


def test_stamp_marks_the_turn_and_clears_a_pause(store):
    t = loaded(store)
    paused = replace(t, expedition=expedition.pause(t.expedition))
    assert paused.expedition.paused
    stamped = table.stamp(paused).expedition
    assert (stamped.last_turn, stamped.paused) == (NOW, False)


def test_load_leaves_out_pcs_that_are_not_in_the_party(store):
    open_campaign(store)
    exp = away(store, NOW, party=("ada",))
    campaign_store(store).create_pc(
        CAMPAIGN, "cy", build(SRD, "cy", "Human", "Fighter").item()
    )
    t = table.load(store, CAMPAIGN, exp, Random(1), NOW, frozenset())
    assert list(t.pcs) == ["ada"]


def test_save_writes_pcs_expedition_and_touched_hexes_together(store):
    t = loaded(store)
    hurt = replace(t.pcs["ada"], hp=1)
    log = expedition.add_log(replace(t.expedition, hex=(1, 0)), "moved")
    t = replace(
        t,
        pcs={**t.pcs, "ada": hurt},
        expedition=log,
        hexes={(1, 0): {"terrain": "F", "notes": []}},
        touched=frozenset({(1, 0)}),
    )
    assert table.save(store, t)
    gs = campaign_store(store)
    assert Character.from_item(gs.pc(CAMPAIGN, "ada")).hp == 1
    assert gs.expedition(CAMPAIGN, t.expedition.id).log == ("moved",)
    assert gs.hexes(CAMPAIGN) == {(1, 0): {"terrain": "F", "notes": []}}


def test_save_writes_only_touched_hexes(store):
    t = loaded(store)
    t = replace(t, hexes={(2, 0): {"terrain": "M", "notes": []}})
    assert table.save(store, t)
    assert campaign_store(store).hexes(CAMPAIGN) == {}


def test_bring_home_ends_the_expedition_returns_the_party_and_writes_the_journal(store):
    t = loaded(store)
    table.bring_home(store, CAMPAIGN, t.expedition, NOW)
    gs = campaign_store(store)
    done = gs.expedition(CAMPAIGN, t.expedition.id)
    assert done.status == expedition.DONE
    assert Character.from_item(gs.pc(CAMPAIGN, "bob")).expedition is None
    (entry,) = gs.journal(CAMPAIGN, 5)
    assert entry["text"] == expedition.summary(SRD, done)
    assert entry["author"] == "GM"


def test_bring_home_uses_explicit_author(store):
    t = loaded(store)
    table.bring_home(store, CAMPAIGN, t.expedition, NOW, author="Guest123")
    (entry,) = campaign_store(store).journal(CAMPAIGN, 5)
    assert entry["author"] == "Guest123"


def contracted(store, done, **kwargs):
    t = loaded(store, **kwargs)
    exp = replace(t.expedition, target=(1, 0), done=done, xp=100)
    assert campaign_store(store).save_expedition(CAMPAIGN, exp, {})
    return exp


def test_bring_home_pays_the_bounty_of_a_done_contract_to_the_living(store):
    exp = contracted(store, True, party=("ada", "bob", "cy"))
    gs = campaign_store(store)
    dead = replace(Character.from_item(gs.pc(CAMPAIGN, "cy")), status="dead")
    gs.put_pc(CAMPAIGN, "cy", dead.item())
    before = {h: Character.from_item(gs.pc(CAMPAIGN, h)) for h in ("ada", "bob", "cy")}

    assert table.bring_home(store, CAMPAIGN, exp, NOW)

    after = {h: Character.from_item(gs.pc(CAMPAIGN, h)) for h in before}
    assert after["ada"].xp - before["ada"].xp == (100 + 200) // 2
    assert after["bob"].xp - before["bob"].xp == (100 + 200) // 2
    assert after["cy"].xp == before["cy"].xp
    assert after["ada"].money - before["ada"].money == 350
    assert after["bob"].money - before["bob"].money == 350
    assert after["cy"].money == before["cy"].money
    saved = gs.expedition(CAMPAIGN, exp.id)
    assert saved.xp == 300
    (entry,) = gs.journal(CAMPAIGN, 5)
    assert entry["text"] == expedition.summary(SRD, saved)
    assert "Contract completed: the bounty paid 200 xp and 700 cp." in entry["text"]


def test_bring_home_pays_a_contract_that_was_not_done_nothing(store):
    exp = contracted(store, False)
    gs = campaign_store(store)
    before = Character.from_item(gs.pc(CAMPAIGN, "ada"))

    assert table.bring_home(store, CAMPAIGN, exp, NOW)

    after = Character.from_item(gs.pc(CAMPAIGN, "ada"))
    assert after.xp - before.xp == 100 // 2
    assert after.money == before.money
    saved = gs.expedition(CAMPAIGN, exp.id)
    assert saved.xp == 100
    (entry,) = gs.journal(CAMPAIGN, 5)
    assert "ontract" not in entry["text"]
    assert "bounty" not in entry["text"]


def test_a_done_contract_pays_nothing_when_nobody_comes_home_alive(store):
    exp = contracted(store, True, party=("ada", "bob"))
    gs = campaign_store(store)
    for handle in exp.party:
        dead = replace(Character.from_item(gs.pc(CAMPAIGN, handle)), status="dead")
        gs.put_pc(CAMPAIGN, handle, dead.item())

    assert table.bring_home(store, CAMPAIGN, exp, NOW)

    saved = gs.expedition(CAMPAIGN, exp.id)
    assert saved.xp == 100
    (entry,) = gs.journal(CAMPAIGN, 5)
    assert "bounty" not in entry["text"]
    assert not saved.done
