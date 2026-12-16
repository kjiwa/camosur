"""What every repository does the same, run on the in-memory one and on the SQLite one."""

from random import Random

import pytest
from margrave import roster, table
from margrave.characters import Character, build
from margrave.journal import entry

from camosur.brain.store import Store
from camosur.brain.west_marches.commands import TEXT
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.tests.support import (
    CAMPAIGN,
    memory_repository,
    open_campaign,
    proposal,
)


@pytest.fixture(params=["memory", "sqlite"])
def repo(request, db, clock):
    if request.param == "memory":
        repo = memory_repository()
        assert repo.create_campaign("other", 8)
        return repo
    store = Store(db, clock)
    open_campaign(store)
    return campaign_store(store)


def test_the_campaign_is_read_by_name(repo):
    meta = repo.campaign(CAMPAIGN)
    assert meta["seed"] == 7
    assert repo.campaign("nowhere") == {}


def test_a_pc_of_nobody_is_empty(repo):
    assert repo.pc(CAMPAIGN, "ada") == {}


def test_create_pc_refuses_a_second_and_keeps_the_first(repo):
    assert repo.create_pc(CAMPAIGN, "ada", {"name": "Ada"})
    assert not repo.create_pc(CAMPAIGN, "ada", {"name": "Other"})
    assert repo.pc(CAMPAIGN, "ada") == {"name": "Ada"}


def test_put_pc_replaces_and_campaign_pcs_lists_by_handle(repo):
    repo.create_pc(CAMPAIGN, "ada", {"hp": 5})
    repo.put_pc(CAMPAIGN, "ada", {"hp": 2})
    repo.put_pc(CAMPAIGN, "bob", {"hp": 7})
    repo.put_pc("other", "cy", {"hp": 1})
    assert repo.campaign_pcs(CAMPAIGN) == {"ada": {"hp": 2}, "bob": {"hp": 7}}


def test_a_built_character_round_trips(repo):
    sheet = build("Ada", "Human", "Fighter")
    repo.put_pc(CAMPAIGN, "ada", sheet.item())
    assert Character.from_item(repo.pc(CAMPAIGN, "ada")) == sheet


def test_an_expedition_round_trips_by_id(repo):
    exp = proposal(id_="0007")
    repo.put_expedition(CAMPAIGN, exp)
    assert repo.expeditions(CAMPAIGN) == {"0007": exp}
    assert repo.expeditions("other") == {}


def test_hexes_are_keyed_by_position_and_put_hex_replaces(repo):
    repo.put_hex(CAMPAIGN, 1, -2, {"terrain": "F", "notes": []})
    repo.put_hex(CAMPAIGN, 0, 3, {"terrain": "P"})
    repo.put_hex(CAMPAIGN, 1, -2, {"terrain": "F", "notes": ["a cold spring"]})
    assert repo.hexes(CAMPAIGN) == {
        (1, -2): {"terrain": "F", "notes": ["a cold spring"]},
        (0, 3): {"terrain": "P"},
    }
    assert repo.hexes("other") == {}


def test_journal_lists_newest_first_up_to_a_limit(repo):
    for at, text in ((100.0, "one"), (300.0, "three"), (200.0, "two")):
        repo.add_journal(CAMPAIGN, at, entry("ada", text, None, policy=TEXT))
    repo.add_journal("other", 400.0, entry("cy", "elsewhere", None, policy=TEXT))
    assert [e["text"] for e in repo.journal(CAMPAIGN, 10)] == ["three", "two", "one"]
    assert [e["text"] for e in repo.journal(CAMPAIGN, 2)] == ["three", "two"]
    assert repo.journal(CAMPAIGN, 1)[0]["at"] == 300.0


def test_a_raised_transaction_writes_nothing(repo):
    with pytest.raises(RuntimeError):
        with repo.transaction():
            repo.put_pc(CAMPAIGN, "ada", {"hp": 1})
            repo.put_hex(CAMPAIGN, 1, 1, {"terrain": "F"})
            raise RuntimeError
    assert repo.campaign_pcs(CAMPAIGN) == {}
    assert repo.hexes(CAMPAIGN) == {}


def test_a_transaction_inside_another_joins_it(repo):
    with pytest.raises(RuntimeError):
        with repo.transaction():
            with repo.transaction():
                repo.put_pc(CAMPAIGN, "ada", {"hp": 1})
            raise RuntimeError
    assert repo.campaign_pcs(CAMPAIGN) == {}
    with repo.transaction():
        with repo.transaction():
            repo.put_pc(CAMPAIGN, "ada", {"hp": 1})
    assert repo.pc(CAMPAIGN, "ada") == {"hp": 1}


def test_a_finished_expedition_is_not_saved_over(repo):
    sheet = build("Ada", "Human", "Fighter")
    repo.put_pc(CAMPAIGN, "ada", sheet.item())
    exp = roster.propose(repo, CAMPAIGN, "ada", "find the tower", policy=TEXT)
    active = roster.start(repo, CAMPAIGN, exp, now=100.0, policy=TEXT)
    assert table.bring_home(repo, CAMPAIGN, active, now=200.0, policy=TEXT)
    home = repo.pc(CAMPAIGN, "ada")

    stale = table.load(repo, CAMPAIGN, active, rng=Random(1), now=300.0)
    assert not table.save(repo, stale)
    assert not table.bring_home(repo, CAMPAIGN, active, now=300.0, policy=TEXT)
    assert repo.pc(CAMPAIGN, "ada") == home
    assert len(repo.journal(CAMPAIGN, 10)) == 1
