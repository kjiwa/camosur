from dataclasses import replace
from random import Random

from brain.tests.west_marches_support import CAMPAIGN, SRD, away, open_campaign
from brain.west_marches import expedition, table
from brain.west_marches.characters import Character, build
from brain.west_marches.store import campaign_store

HOUR = 3600.0
NOW = 1_800_000_000.0


def loaded(store, **kwargs):
    open_campaign(store)
    exp = away(store, NOW - HOUR, **kwargs)
    return table.load(store, CAMPAIGN, exp, Random(1), NOW, frozenset({"ada"}))


def test_load_reads_the_campaign_party_and_hexes(store):
    campaign_store(store).discover_hex(CAMPAIGN, 1, 0, {"terrain": "F", "notes": []})
    t = loaded(store)
    assert (t.campaign, t.seed, t.expedition.status) == (CAMPAIGN, 7, "active")
    assert sorted(t.pcs) == ["ada", "bob"]
    assert t.hexes == {(1, 0): {"terrain": "F", "notes": []}}
    assert t.actors == frozenset({"ada"})
    assert not t.ending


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
    assert entry["text"] == expedition.summary(done)
    assert entry["author"] == "GM"


def test_bring_home_uses_explicit_author(store):
    t = loaded(store)
    table.bring_home(store, CAMPAIGN, t.expedition, NOW, author="Guest123")
    (entry,) = campaign_store(store).journal(CAMPAIGN, 5)
    assert entry["author"] == "Guest123"
