import pytest
from margrave import campaigns, expedition
from margrave.characters import build
from margrave.tests.support import SRD, TEXT

from camosur.brain.testing import add_person, ask
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.tests.support import away, open_campaign


def _pc_world(store):
    gs = campaign_store(store)
    item = build(SRD, "Ada", "Human", "Fighter").item()
    store.put_channel("efnet", "#west", {"joined": True})
    gs.create_campaign("open", "efnet##west", "2026-11-20", 1, "Oakby")
    for campaign in ("open", "shut"):
        for handle in ("bob", "carol"):
            gs.create_pc(campaign, handle, item)
    exp = expedition.propose("", "bob", "x", [], policy=TEXT)
    exp = expedition.join(exp, "carol", [])
    return campaigns.create_expedition(gs, "open", exp)


def test_person_rm_removes_characters_pointers_and_expedition_seats(store):
    gs = campaign_store(store)
    add_person(store)
    exp = _pc_world(store)
    ask(store, "person rm bob")
    assert gs.pc_campaigns("bob") == []
    assert gs.pc("open", "bob") == {} and gs.pc("shut", "bob") == {}
    assert gs.pc("open", "carol") != {} and gs.pc("shut", "carol") != {}
    assert gs.expedition("open", exp.id).party == ("carol",)


def test_person_forget_clears_characters_and_keeps_masks(store):
    gs = campaign_store(store)
    add_person(store)
    _pc_world(store)
    ask(store, "person forget bob")
    assert gs.pc_campaigns("bob") == []
    assert gs.pc("open", "carol") != {}
    assert store.all_masks() == {"bob": ["*!~bob@198.51.100.7"]}


def test_person_rm_is_one_transaction(store, monkeypatch):
    gs = campaign_store(store)
    add_person(store)
    _pc_world(store)
    real = store.delete_items

    def fails(keys):
        real(keys[:1])
        raise RuntimeError("boom")

    monkeypatch.setattr(store, "delete_items", fails)
    with pytest.raises(RuntimeError):
        ask(store, "person rm bob")
    assert gs.pc_campaigns("bob") == ["open", "shut"]
    assert store.all_masks()["bob"]


def test_person_forget_reports_the_characters_and_expeditions_it_removed(store):
    add_person(store, "ada", "*!~ada@198.51.100.9")
    open_campaign(store)
    away(store, 1.0, party=("ada",))
    assert ask(store, "person forget ada") == [
        "cleared notes, follow-ups, stats and characters for ada",
        "ended expedition 0001 in west: nobody else was in it",
        "deleted character ada in west",
    ]
    assert ask(store, "person forget ada") == [
        "cleared notes, follow-ups, stats and characters for ada"
    ]


def test_forgetting_one_of_two_ends_nothing_and_names_only_the_character(store):
    add_person(store, "ada", "*!~ada@198.51.100.9")
    open_campaign(store)
    away(store, 1.0)
    assert ask(store, "person forget ada") == [
        "cleared notes, follow-ups, stats and characters for ada",
        "deleted character ada in west",
    ]


def test_person_rm_reports_what_it_removed_and_names_no_one_else(store):
    add_person(store)
    _pc_world(store)
    assert ask(store, "person rm bob") == [
        "removed bob and everything stored about them",
        "deleted character Ada in open",
        "deleted character Ada in shut",
    ]
