from dataclasses import replace

import pytest

from camosur.brain.tests.west_marches_support import discover_hex
from camosur.brain.west_marches import campaigns, expedition, journal
from camosur.brain.west_marches.characters import build
from camosur.brain.west_marches.commands import TEXT
from camosur.brain.west_marches.srd import SRD_DIR, Srd
from camosur.brain.west_marches.store import CampaignStore, campaign_pk
from camosur.shared.keys import person_pk

SRD = Srd.load(SRD_DIR)


@pytest.fixture
def store(db, clock):
    return CampaignStore(db, clock)


def test_create_pc_writes_the_pc_and_its_pointer(store, db):
    assert store.create_pc("camp", "ada", {"name": "Ada"})
    assert db.get(campaign_pk("camp"), "PC#ada")["name"] == "Ada"
    assert db.get(person_pk("ada"), "PC#camp") is not None
    assert store.pc("camp", "ada") == {"name": "Ada"}


def test_second_create_is_false_and_writes_nothing(store, db):
    store.create_pc("camp", "ada", {"name": "Ada"})
    assert not store.create_pc("camp", "ada", {"name": "Other"})
    assert store.pc("camp", "ada") == {"name": "Ada"}
    assert len(db.between(person_pk("ada"))) == 1


def test_failed_transaction_leaves_neither_item(store, db, monkeypatch):
    real = db.put_new

    def second_fails(pk, sk, fields):
        if pk == person_pk("ada"):
            raise RuntimeError("boom")
        return real(pk, sk, fields)

    monkeypatch.setattr(db, "put_new", second_fails)
    with pytest.raises(RuntimeError):
        store.create_pc("camp", "ada", {"name": "Ada"})
    assert db.get(campaign_pk("camp"), "PC#ada") is None
    assert db.get(person_pk("ada"), "PC#camp") is None


def test_pc_campaigns_lists_the_campaigns_of_a_player(store):
    store.create_pc("camp", "ada", {})
    store.create_pc("other", "ada", {})
    store.create_pc("camp", "bob", {})
    assert store.pc_campaigns("ada") == ["camp", "other"]
    assert store.pc_campaigns("nobody") == []


CAMP = "camp"
HOUR = 3600.0


def sheet(name="Ada"):
    return build(SRD, name, "Human", "Fighter")


def proposed(store, *party):
    exp = expedition.propose("", party[0], "find the tower", [], policy=TEXT)
    for handle in party[1:]:
        exp = expedition.join(exp, handle, [])
    return campaigns.create_expedition(store, CAMP, exp)


def started(store, *party, now=1000.0):
    exp = proposed(store, *party)
    pcs = {h: sheet(h) for h in party}
    return expedition.start(exp, pcs, now)


def test_discover_hex_writes_once(store):
    assert discover_hex(store, CAMP, 1, -2, {"terrain": "F"})
    assert not discover_hex(store, CAMP, 1, -2, {"terrain": "M"})
    discover_hex(store, CAMP, 0, 3, {"terrain": "P"})
    assert store.hexes(CAMP) == {(1, -2): {"terrain": "F"}, (0, 3): {"terrain": "P"}}
    assert store.hexes("other") == {}


def test_forget_player_deletes_pcs_pointers_and_leaves_open_expeditions(store, db):
    store.create_pc(CAMP, "ada", sheet().item())
    store.create_pc("shut", "ada", sheet().item())
    store.create_pc(CAMP, "bob", sheet("Bob").item())
    exp = proposed(store, "ada", "bob")
    solo = campaigns.create_expedition(
        store, "shut", expedition.propose("", "ada", "x", [], policy=TEXT)
    )
    store.forget_player("ada")
    assert store.pc(CAMP, "ada") == {}
    assert store.pc("shut", "ada") == {}
    assert store.pc(CAMP, "bob") != {}
    assert db.between(person_pk("ada")) == []
    assert store.expedition(CAMP, exp.id).party == ("bob",)
    assert store.expedition(CAMP, exp.id).leader == "bob"
    assert store.expedition("shut", solo.id).status == expedition.DONE


def test_forget_player_with_no_characters_is_quiet(store):
    store.forget_player("nobody")


def test_forget_player_scrubs_the_handle_from_logs_journal_and_hexes(store, db):
    store.create_pc(CAMP, "ada", sheet().item())
    store.create_pc(CAMP, "bob", sheet("Bob").item())
    exp = expedition.add_log(proposed(store, "ada", "bob"), "ada hp 3/12")
    exp = expedition.add_log(exp, "the party rests")
    campaigns.save_expedition(store, CAMP, exp, {})
    store.add_journal(CAMP, 1.0, journal.entry("ada", "mine", None, policy=TEXT))
    store.add_journal(
        CAMP, 2.0, journal.entry("bob", "adagio is not ada", None, policy=TEXT)
    )
    discover_hex(
        store, CAMP, 1, 0, {"terrain": "F", "notes": ["Ada saw a well", "dry"]}
    )
    store.forget_player("ada")
    assert store.expedition(CAMP, exp.id).log == ("the party rests",)
    assert [e["text"] for e in store.journal(CAMP, 9)] == ["adagio is not ada"]
    assert store.hexes(CAMP)[(1, 0)]["notes"] == ["dry"]


def test_forget_player_scrubs_a_done_expedition_too(store):
    store.create_pc(CAMP, "ada", sheet().item())
    exp = proposed(store, "ada")
    campaigns.save_expedition(
        store,
        CAMP,
        expedition.end(
            expedition.Expedition(**{**exp.__dict__, "status": expedition.ACTIVE}), 5.0
        ),
        {},
    )
    store.forget_player("ada")
    done = store.expedition(CAMP, exp.id)
    assert (done.status, done.party, done.leader) == (expedition.DONE, (), "")


def test_forget_player_scrubs_character_name_too(store):
    store.create_pc(CAMP, "erin", sheet("GraceVale").item())
    store.create_pc(CAMP, "bob", sheet("Bob").item())
    exp = expedition.add_log(proposed(store, "erin", "bob"), "GraceVale hp 5/12")
    exp = expedition.add_log(exp, "Bob keeps watch")
    campaigns.save_expedition(store, CAMP, exp, {})
    store.add_journal(
        CAMP,
        1.0,
        journal.entry(
            "GraceVale", "found tracks", None, author_handle="erin", policy=TEXT
        ),
    )
    discover_hex(
        store,
        CAMP,
        1,
        0,
        {"terrain": "F", "notes": ["GraceVale marked the tree", "dry"]},
    )
    store.forget_player("erin")
    assert store.expedition(CAMP, exp.id).log == ("Bob keeps watch",)
    assert store.journal(CAMP, 9) == []
    assert store.hexes(CAMP)[(1, 0)]["notes"] == ["dry"]


def test_forget_player_removes_their_hirelings_and_scrubs_the_names(store):
    store.create_pc(CAMP, "ada", sheet().item())
    store.create_pc(CAMP, "bob", sheet("Bob").item())
    exp = proposed(store, "ada", "bob")
    exp = expedition.hire(exp, replace(sheet("Bram"), hirer="ada"), set())
    exp = expedition.hire(exp, replace(sheet("Dane"), hirer="bob"), set())
    exp = expedition.add_log(exp, "Bram keeps watch")
    exp = expedition.add_log(exp, "Dane keeps watch")
    campaigns.save_expedition(store, CAMP, exp, {})
    store.add_journal(
        CAMP, 1.0, journal.entry("Bob", "Bram found tracks", None, policy=TEXT)
    )
    store.add_journal(
        CAMP, 2.0, journal.entry("Bob", "Dane found a well", None, policy=TEXT)
    )
    discover_hex(
        store, CAMP, 1, 0, {"terrain": "F", "notes": ["Bram marked it", "dry"]}
    )
    store.forget_player("ada")
    after = store.expedition(CAMP, exp.id)
    assert [c.name for c in expedition.hired_by(after, "ada")] == []
    assert [c.name for c in expedition.hired_by(after, "bob")] == ["Dane"]
    assert after.log == ("Dane keeps watch",)
    assert [e["text"] for e in store.journal(CAMP, 9)] == ["Dane found a well"]
    assert store.hexes(CAMP)[(1, 0)]["notes"] == ["dry"]


def test_forget_player_removes_their_hirelings_from_every_expedition(store):
    store.create_pc(CAMP, "ada", sheet().item())
    store.create_pc("shut", "ada", sheet().item())
    first = expedition.hire(
        proposed(store, "ada"), replace(sheet("Bram"), hirer="ada"), set()
    )
    campaigns.save_expedition(store, CAMP, first, {})
    second = campaigns.create_expedition(
        store, "shut", expedition.propose("", "ada", "x", [], policy=TEXT)
    )
    second = expedition.hire(second, replace(sheet("Cora"), hirer="ada"), set())
    campaigns.save_expedition(store, "shut", second, {})
    store.forget_player("ada")
    assert store.expedition(CAMP, first.id).hirelings == {}
    assert store.expedition("shut", second.id).hirelings == {}
