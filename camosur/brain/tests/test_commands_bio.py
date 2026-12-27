import dataclasses

import pytest

from camosur.brain import biography
from camosur.brain.testing import ask


def admit(store, *proposals, today="2026-11-20"):
    rooms = ("efnet##tavern",)
    told = tuple(
        dataclasses.replace(p, told=rooms) if p.source == "said" else p
        for p in proposals
    )
    store.admit_facts(biography.Admission(told, (), 0), today)


@pytest.fixture
def stored(store):
    admit(
        store,
        biography.Proposal("about", "one younger brother", "said"),
        biography.Proposal("lately", "replaced the back gate latch", "lived"),
    )
    return store


@pytest.mark.parametrize("text", ["bio", "bio list"])
def test_bio_lists_the_facts_under_a_header(stored, text):
    assert ask(stored, text) == [
        "2 facts, about 19 of 2000 characters, lately 0 of 5 said and 1 of 5 lived",
        "1 about 11-20 (#tavern): one younger brother",
        "2 lately 11-20 (lived): replaced the back gate latch",
    ]


def test_bio_without_facts_says_so(store):
    assert ask(store, "bio") == ["no facts kept"]


def test_bio_header_is_singular_for_one_fact(store):
    admit(store, biography.Proposal("about", "a cook", "said"))
    assert ask(store, "bio")[0] == (
        "1 fact, about 6 of 2000 characters, lately 0 of 5 said and 0 of 5 lived"
    )


def test_bio_header_counts_the_usable_lately_facts_of_each_source(store):
    admit(
        store,
        biography.Proposal("lately", "sold the canoe", "said"),
        today="2026-11-01",
    )
    admit(
        store,
        biography.Proposal("lately", "painting the hall", "said"),
        biography.Proposal("lately", "has a head cold", "said"),
        biography.Proposal("lately", "replaced the back gate latch", "lived"),
    )

    assert ask(store, "bio")[0] == (
        "4 facts, about 0 of 2000 characters, lately 2 of 5 said and 1 of 5 lived"
    )


def test_bio_rm_removes_one_fact(stored):
    assert ask(stored, "bio rm 1") == ["removed fact 1"]
    assert [f.id for f in stored.facts()] == [2]
    assert ask(stored, "bio rm 1") == ['no fact 1; "bio list" shows them']


def test_bio_clear_removes_every_fact(stored):
    assert ask(stored, "bio clear") == ["removed 2 facts"]
    assert stored.facts() == []
    assert ask(stored, "bio clear") == ["no facts kept"]


def test_owner_help_shows_bio_as_it_shows_flag(store):
    lines = ask(store, "help")
    chat = lines[lines.index("Chat:") : lines.index("Activities:")]
    assert "  bio: what the bot remembers about its own life" in chat
    assert ask(store, "help bio") == [
        "bio list: facts kept, with their source",
        "bio rm <n>: remove one fact",
        "bio clear: remove every fact",
    ]
