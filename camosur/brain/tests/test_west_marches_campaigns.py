from dataclasses import replace

import pytest

from camosur.brain.tests.west_marches_support import CAMPAIGN, SRD, memory_repository
from camosur.brain.west_marches import campaigns, expedition
from camosur.brain.west_marches.characters import Character, build
from camosur.brain.west_marches.commands import TEXT


@pytest.fixture
def repo():
    return memory_repository()


def sheet(name="Ada"):
    return build(SRD, name, "Human", "Fighter")


def proposed(repo, *party, target=None):
    exp = expedition.propose("", party[0], "find the tower", [], target, policy=TEXT)
    for handle in party[1:]:
        exp = expedition.join(exp, handle, [])
    return campaigns.create_expedition(repo, CAMPAIGN, exp)


def started(repo, *party, now=1000.0):
    exp = proposed(repo, *party)
    return expedition.start(exp, {h: sheet(h) for h in party}, now)


def test_create_expedition_numbers_them_per_campaign(repo):
    first = proposed(repo, "ada")
    second = proposed(repo, "bob")
    other = campaigns.create_expedition(
        repo, "other", expedition.propose("", "cy", "x", [], policy=TEXT)
    )
    assert (first.id, second.id, other.id) == ("0001", "0002", "0001")
    assert repo.expeditions(CAMPAIGN) == {"0001": first, "0002": second}


def test_save_expedition_writes_the_expedition_and_its_pcs(repo):
    exp, away = started(repo, "ada", "bob")
    assert campaigns.save_expedition(repo, CAMPAIGN, exp, away)
    assert repo.expeditions(CAMPAIGN)[exp.id] == exp
    assert Character.from_item(repo.pc(CAMPAIGN, "bob")).expedition == exp.id


def test_save_expedition_refuses_a_second_active_and_writes_nothing(repo):
    first, away = started(repo, "ada")
    assert campaigns.save_expedition(repo, CAMPAIGN, first, away)
    second, away = started(repo, "bob")
    assert not campaigns.save_expedition(repo, CAMPAIGN, second, away)
    assert repo.expeditions(CAMPAIGN)[second.id].status == expedition.PROPOSED
    assert repo.pc(CAMPAIGN, "bob") == {}


def test_save_expedition_refuses_a_handle_in_two_open_expeditions(repo):
    proposed(repo, "ada")
    other = proposed(repo, "ada")
    assert not campaigns.save_expedition(repo, CAMPAIGN, other, {})
    assert repo.expeditions(CAMPAIGN)[other.id] == other


def test_save_expedition_saves_a_done_expedition_beside_an_active_one(repo):
    first, away = started(repo, "ada")
    campaigns.save_expedition(repo, CAMPAIGN, first, away)
    done = expedition.end(first, 2000.0)
    assert campaigns.save_expedition(repo, CAMPAIGN, done, away)
    assert repo.expeditions(CAMPAIGN)[first.id].status == expedition.DONE


def test_an_expedition_target_survives_a_round_trip(repo):
    exp = expedition.propose("0001", "ada", "find the tower", [], policy=TEXT)
    made = campaigns.create_expedition(
        repo, CAMPAIGN, replace(exp, target=(2, -1), done=True)
    )
    assert (made.target, made.done) == ((2, -1), True)
    assert repo.expeditions(CAMPAIGN)[made.id] == made


def test_open_targets_are_those_of_proposed_and_active_expeditions(repo):
    proposed(repo, "ada", target=(1, 0))
    active, away = started(repo, "bob")
    campaigns.save_expedition(repo, CAMPAIGN, replace(active, target=(2, 0)), away)
    done = replace(proposed(repo, "cy", target=(3, 0)), status=expedition.DONE)
    campaigns.save_expedition(repo, CAMPAIGN, done, {})
    assert campaigns.open_targets(repo, CAMPAIGN) == {(1, 0), (2, 0)}


def test_open_expedition_is_the_handles_unfinished_one(repo):
    assert campaigns.open_expedition(repo, CAMPAIGN, "ada") is None
    done = replace(proposed(repo, "ada"), status=expedition.DONE)
    campaigns.save_expedition(repo, CAMPAIGN, done, {})
    assert campaigns.open_expedition(repo, CAMPAIGN, "ada") is None
    mine = proposed(repo, "ada", "bob")
    assert campaigns.open_expedition(repo, CAMPAIGN, "bob") == mine
