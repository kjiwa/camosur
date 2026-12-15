from dataclasses import replace
from random import Random

import pytest

from camosur.brain.tests.west_marches_support import (
    CAMPAIGN,
    SRD,
    away_in,
    memory_repository,
)
from camosur.brain.west_marches import campaigns, expedition, table
from camosur.brain.west_marches.characters import Character, build
from camosur.brain.west_marches.commands import TEXT

HOUR = 3600.0
NOW = 1_800_000_000.0


@pytest.fixture
def repo():
    return memory_repository()


def loaded(repo, **kwargs):
    exp = away_in(repo, NOW - HOUR, **kwargs)
    return table.load(
        repo,
        CAMPAIGN,
        exp,
        Random(1),
        NOW,
        frozenset({"ada"}),
        policy=TEXT,
    )


def test_load_reads_the_campaign_party_and_hexes(repo):
    repo.put_hex(CAMPAIGN, 1, 0, {"terrain": "F", "notes": []})
    t = loaded(repo)
    assert (t.campaign, t.seed, t.expedition.status) == (CAMPAIGN, 7, "active")
    assert sorted(t.pcs) == ["ada", "bob"]
    assert t.hexes == {(1, 0): {"terrain": "F", "notes": []}}
    assert t.actors == frozenset({"ada"})
    assert not t.ending


def test_stamp_marks_the_turn_and_clears_a_pause(repo):
    t = loaded(repo)
    paused = replace(t, expedition=expedition.pause(t.expedition))
    assert paused.expedition.paused
    stamped = table.stamp(paused).expedition
    assert (stamped.last_turn, stamped.paused) == (NOW, False)


def test_load_leaves_out_pcs_that_are_not_in_the_party(repo):
    exp = away_in(repo, NOW, party=("ada",))
    repo.create_pc(CAMPAIGN, "cy", build(SRD, "cy", "Human", "Fighter").item())
    t = table.load(repo, CAMPAIGN, exp, Random(1), NOW, frozenset(), policy=TEXT)
    assert list(t.pcs) == ["ada"]


def test_save_writes_pcs_expedition_and_touched_hexes_together(repo):
    t = loaded(repo)
    hurt = replace(t.pcs["ada"], hp=1)
    log = expedition.add_log(replace(t.expedition, hex=(1, 0)), "moved")
    t = replace(
        t,
        pcs={**t.pcs, "ada": hurt},
        expedition=log,
        hexes={(1, 0): {"terrain": "F", "notes": []}},
        touched=frozenset({(1, 0)}),
    )
    assert table.save(repo, t)
    assert Character.from_item(repo.pc(CAMPAIGN, "ada")).hp == 1
    assert repo.expeditions(CAMPAIGN)[t.expedition.id].log == ("moved",)
    assert repo.hexes(CAMPAIGN) == {(1, 0): {"terrain": "F", "notes": []}}


def test_save_writes_only_touched_hexes(repo):
    t = loaded(repo)
    t = replace(t, hexes={(2, 0): {"terrain": "M", "notes": []}})
    assert table.save(repo, t)
    assert repo.hexes(CAMPAIGN) == {}


def test_bring_home_ends_the_expedition_returns_the_party_and_writes_the_journal(repo):
    t = loaded(repo)
    table.bring_home(repo, CAMPAIGN, t.expedition, NOW, policy=TEXT)
    done = repo.expeditions(CAMPAIGN)[t.expedition.id]
    assert done.status == expedition.DONE
    assert Character.from_item(repo.pc(CAMPAIGN, "bob")).expedition is None
    (entry,) = repo.journal(CAMPAIGN, 5)
    assert entry["text"] == expedition.summary(SRD, done)
    assert entry["author"] == "GM"


def test_bring_home_uses_explicit_author(repo):
    t = loaded(repo)
    table.bring_home(
        repo,
        CAMPAIGN,
        t.expedition,
        NOW,
        author="Guest123",
        policy=TEXT,
    )
    (entry,) = repo.journal(CAMPAIGN, 5)
    assert entry["author"] == "Guest123"


def contracted(repo, done, **kwargs):
    t = loaded(repo, **kwargs)
    exp = replace(t.expedition, target=(1, 0), done=done, xp=100)
    assert campaigns.save_expedition(repo, CAMPAIGN, exp, {})
    return exp


def test_bring_home_pays_the_bounty_of_a_done_contract_to_the_living(repo):
    exp = contracted(repo, True, party=("ada", "bob", "cy"))
    dead = replace(Character.from_item(repo.pc(CAMPAIGN, "cy")), status="dead")
    repo.put_pc(CAMPAIGN, "cy", dead.item())
    before = {
        h: Character.from_item(repo.pc(CAMPAIGN, h)) for h in ("ada", "bob", "cy")
    }

    assert table.bring_home(repo, CAMPAIGN, exp, NOW, policy=TEXT)

    after = {h: Character.from_item(repo.pc(CAMPAIGN, h)) for h in before}
    assert after["ada"].xp - before["ada"].xp == (100 + 200) // 2
    assert after["bob"].xp - before["bob"].xp == (100 + 200) // 2
    assert after["cy"].xp == before["cy"].xp
    assert after["ada"].money - before["ada"].money == 350
    assert after["bob"].money - before["bob"].money == 350
    assert after["cy"].money == before["cy"].money
    saved = repo.expeditions(CAMPAIGN)[exp.id]
    assert saved.xp == 300
    (entry,) = repo.journal(CAMPAIGN, 5)
    assert entry["text"] == expedition.summary(SRD, saved)
    assert "Contract completed: the bounty paid 200 xp and 700 cp." in entry["text"]


def test_bring_home_pays_a_contract_that_was_not_done_nothing(repo):
    exp = contracted(repo, False)
    before = Character.from_item(repo.pc(CAMPAIGN, "ada"))

    assert table.bring_home(repo, CAMPAIGN, exp, NOW, policy=TEXT)

    after = Character.from_item(repo.pc(CAMPAIGN, "ada"))
    assert after.xp - before.xp == 100 // 2
    assert after.money == before.money
    saved = repo.expeditions(CAMPAIGN)[exp.id]
    assert saved.xp == 100
    (entry,) = repo.journal(CAMPAIGN, 5)
    assert "ontract" not in entry["text"]
    assert "bounty" not in entry["text"]


def test_a_done_contract_pays_nothing_when_nobody_comes_home_alive(repo):
    exp = contracted(repo, True, party=("ada", "bob"))
    for handle in exp.party:
        dead = replace(Character.from_item(repo.pc(CAMPAIGN, handle)), status="dead")
        repo.put_pc(CAMPAIGN, handle, dead.item())

    assert table.bring_home(repo, CAMPAIGN, exp, NOW, policy=TEXT)

    saved = repo.expeditions(CAMPAIGN)[exp.id]
    assert saved.xp == 100
    (entry,) = repo.journal(CAMPAIGN, 5)
    assert "bounty" not in entry["text"]
    assert not saved.done
