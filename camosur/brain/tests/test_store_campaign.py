from dataclasses import replace

import pytest

from camosur.brain.tests.west_marches_support import discover_hex
from camosur.brain.west_marches import expedition, hexmap, journal
from camosur.brain.west_marches.characters import Character, build
from camosur.brain.west_marches.srd import SRD_DIR, Srd
from camosur.brain.west_marches.store import CampaignStore
from camosur.shared.keys import campaign_pk, person_pk

SRD = Srd.load(SRD_DIR)


@pytest.fixture
def store(db, clock):
    return CampaignStore(db, clock)


def test_create_pc_writes_the_pc_and_its_pointer(store, db):
    assert store.create_pc("camp", "ada", {"name": "Ada"})
    assert db.get(campaign_pk("camp"), "PC#ada")["name"] == "Ada"
    assert db.get(person_pk("ada"), "PC#camp") is not None
    assert store.pc("camp", "ada") == {"name": "Ada"}


def test_pc_of_nobody_is_empty(store):
    assert store.pc("camp", "ada") == {}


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


def test_put_pc_updates(store):
    store.create_pc("camp", "ada", {"hp": 5})
    store.put_pc("camp", "ada", {"hp": 2})
    assert store.pc("camp", "ada") == {"hp": 2}


def test_campaign_pcs_lists_by_handle(store):
    store.create_pc("camp", "ada", {"name": "Ada"})
    store.create_pc("camp", "bob", {"name": "Bob"})
    store.create_pc("other", "cy", {"name": "Cy"})
    assert store.campaign_pcs("camp") == {
        "ada": {"name": "Ada"},
        "bob": {"name": "Bob"},
    }


def test_pc_campaigns_lists_the_campaigns_of_a_player(store):
    store.create_pc("camp", "ada", {})
    store.create_pc("other", "ada", {})
    store.create_pc("camp", "bob", {})
    assert store.pc_campaigns("ada") == ["camp", "other"]
    assert store.pc_campaigns("nobody") == []


def test_a_built_character_round_trips(store):
    srd = Srd.load(SRD_DIR)
    sheet = build(srd, "Ada", next(iter(srd.races)), next(iter(srd.classes)))
    store.create_pc("camp", "ada", sheet.item())
    assert Character.from_item(store.pc("camp", "ada")) == sheet
    store.put_pc("camp", "ada", sheet.item())
    assert Character.from_item(store.campaign_pcs("camp")["ada"]) == sheet


CAMP = "camp"
HOUR = 3600.0


def sheet(name="Ada"):
    return build(SRD, name, "Human", "Fighter")


def proposed(store, *party):
    exp = expedition.propose("", party[0], "find the tower", [])
    for handle in party[1:]:
        exp = expedition.join(exp, handle, [])
    return store.create_expedition(CAMP, exp)


def started(store, *party, now=1000.0):
    exp = proposed(store, *party)
    pcs = {h: sheet(h) for h in party}
    return expedition.start(exp, pcs, now)


def test_create_expedition_numbers_them_per_campaign(store):
    first = proposed(store, "ada")
    second = proposed(store, "bob")
    other = store.create_expedition("other", expedition.propose("", "cy", "x", []))
    assert (first.id, second.id, other.id) == ("0001", "0002", "0001")
    assert store.expedition(CAMP, "0002") == second
    assert store.expedition(CAMP, "0009") is None
    assert store.expeditions(CAMP) == {"0001": first, "0002": second}


def test_save_expedition_writes_the_expedition_and_its_pcs(store):
    exp, away = started(store, "ada", "bob")
    assert store.save_expedition(CAMP, exp, away)
    assert store.expedition(CAMP, exp.id) == exp
    assert Character.from_item(store.pc(CAMP, "bob")).expedition == exp.id


def test_save_expedition_refuses_a_second_active_and_writes_nothing(store):
    first, away = started(store, "ada")
    assert store.save_expedition(CAMP, first, away)
    second, away = started(store, "bob")
    assert not store.save_expedition(CAMP, second, away)
    assert store.expedition(CAMP, second.id).status == expedition.PROPOSED
    assert store.pc(CAMP, "bob") == {}


def test_save_expedition_refuses_a_handle_in_two_open_expeditions(store):
    proposed(store, "ada")
    other = proposed(store, "ada")
    assert not store.save_expedition(CAMP, other, {})
    assert store.expedition(CAMP, other.id) == other


def test_save_expedition_saves_a_done_expedition_beside_an_active_one(store):
    first, away = started(store, "ada")
    store.save_expedition(CAMP, first, away)
    done = expedition.end(first, 2000.0)
    assert store.save_expedition(CAMP, done, away)
    assert store.expedition(CAMP, first.id).status == expedition.DONE


def test_discover_hex_writes_once(store):
    assert discover_hex(store, CAMP, 1, -2, {"terrain": "F"})
    assert not discover_hex(store, CAMP, 1, -2, {"terrain": "M"})
    discover_hex(store, CAMP, 0, 3, {"terrain": "P"})
    assert store.hexes(CAMP) == {(1, -2): {"terrain": "F"}, (0, 3): {"terrain": "P"}}
    assert store.hexes("other") == {}


def test_a_hex_stage_survives_a_round_trip(store):
    item = hexmap.hex_item(7, 1, -2, "2026-11-23", "0001")
    discover_hex(store, CAMP, 1, -2, item)
    assert store.hexes(CAMP)[(1, -2)]["stage"] == 0
    store.put_hex(CAMP, 1, -2, {**item, "stage": 2})
    assert store.hexes(CAMP)[(1, -2)]["stage"] == 2


def test_an_expedition_target_survives_a_round_trip(store):
    exp = expedition.propose("0001", "ada", "find the tower", [])
    made = store.create_expedition(CAMP, replace(exp, target=(2, -1), done=True))
    assert (made.target, made.done) == ((2, -1), True)
    assert store.expedition(CAMP, made.id) == made


def test_a_hex_keeps_its_guardian(store):
    store.put_hex(CAMP, 1, -2, {"stage": 2, "guardian": "Giant Spider"})
    assert store.hexes(CAMP)[(1, -2)] == {"stage": 2, "guardian": "Giant Spider"}


def test_put_hex_overwrites(store):
    discover_hex(store, CAMP, 1, -2, {"terrain": "F", "notes": []})
    store.put_hex(CAMP, 1, -2, {"terrain": "F", "notes": ["a cold spring"]})
    assert store.hexes(CAMP) == {(1, -2): {"terrain": "F", "notes": ["a cold spring"]}}


def test_journal_lists_newest_first_up_to_a_limit(store):
    for at, text in ((100.0, "one"), (300.0, "three"), (200.0, "two")):
        store.add_journal(CAMP, at, journal.entry("ada", text, None))
    store.add_journal("other", 400.0, journal.entry("cy", "elsewhere", None))
    assert [e["text"] for e in store.journal(CAMP, 10)] == ["three", "two", "one"]
    assert [e["text"] for e in store.journal(CAMP, 2)] == ["three", "two"]
    assert store.journal(CAMP, 1)[0]["at"] == 300.0


def test_forget_player_deletes_pcs_pointers_and_leaves_open_expeditions(store, db):
    store.create_pc(CAMP, "ada", sheet().item())
    store.create_pc("shut", "ada", sheet().item())
    store.create_pc(CAMP, "bob", sheet("Bob").item())
    exp = proposed(store, "ada", "bob")
    solo = store.create_expedition("shut", expedition.propose("", "ada", "x", []))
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
    store.save_expedition(CAMP, exp, {})
    store.add_journal(CAMP, 1.0, journal.entry("ada", "mine", None))
    store.add_journal(CAMP, 2.0, journal.entry("bob", "adagio is not ada", None))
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
    store.save_expedition(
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
    store.save_expedition(CAMP, exp, {})
    store.add_journal(
        CAMP,
        1.0,
        journal.entry("GraceVale", "found tracks", None, author_handle="erin"),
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
    store.save_expedition(CAMP, exp, {})
    store.add_journal(CAMP, 1.0, journal.entry("Bob", "Bram found tracks", None))
    store.add_journal(CAMP, 2.0, journal.entry("Bob", "Dane found a well", None))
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
    store.save_expedition(CAMP, first, {})
    second = store.create_expedition("shut", expedition.propose("", "ada", "x", []))
    second = expedition.hire(second, replace(sheet("Cora"), hirer="ada"), set())
    store.save_expedition("shut", second, {})
    store.forget_player("ada")
    assert store.expedition(CAMP, first.id).hirelings == {}
    assert store.expedition("shut", second.id).hirelings == {}
