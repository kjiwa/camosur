import dataclasses

import pytest

from camosur.brain import biography
from camosur.brain.biography import ABOUT, LATELY, LIVED, SAID, Fact, Proposal

TODAY = "2026-11-20"
OWN = ["my cousin keeps bees out back", "Spent all SATURDAY repotting basil"]
NICKS = {"ada", "grace[m]"}
ROOM, OTHER = "efnet##room", "efnet##other"


def said(text="has a cousin", evidence="my cousin keeps bees out back"):
    return Proposal(ABOUT, text, SAID, evidence)


def about(id_, text):
    return Fact(id_, ABOUT, text, "2026-11-01", (ROOM,), SAID)


def lately(id_, day, text=None):
    return Fact(id_, LATELY, text or f"thing {id_}", day, (), LIVED)


def screen(proposal):
    return biography.screen(proposal, OWN, NICKS)


@pytest.mark.parametrize(
    "evidence", ["", "my niec", "i have a nephew", "around that age and more"]
)
def test_a_said_proposal_without_matching_evidence_is_dropped(evidence):
    assert screen(said(evidence=evidence)) == "evidence"


@pytest.mark.parametrize(
    "evidence", ["my cousin keeps bees out back", "  spent all saturday  "]
)
def test_evidence_is_a_casefolded_part_of_an_own_line(evidence):
    assert screen(said(evidence=evidence)) is None


def test_a_lived_proposal_needs_no_evidence():
    assert screen(Proposal(LATELY, "repotted the basil", LIVED)) is None


@pytest.mark.parametrize("source", [SAID, LIVED])
def test_a_proposal_with_an_identifier_is_dropped(source):
    proposal = Proposal(ABOUT, "mail me at me@example.net", source, OWN[0])

    assert screen(proposal) == "identifier"


@pytest.mark.parametrize(
    "text", ["plays chess with ADA", "owes grace{m} a coffee", "Ada's neighbour"]
)
def test_a_proposal_naming_a_room_nick_is_dropped(text):
    assert screen(said(text)) == "nick"


def test_a_nick_inside_a_word_is_not_a_name():
    assert screen(said("drinks lemonada")) is None


@pytest.mark.parametrize("text", ["", "   ", "x" * 121])
def test_a_proposal_outside_the_note_length_is_dropped(text):
    assert screen(said(text)) == "length"


@pytest.mark.parametrize(
    "proposal",
    [Proposal("forever", "has a cousin", SAID, OWN[0]), Proposal(ABOUT, "a", "dreamt")],
)
def test_an_unknown_kind_or_source_is_dropped(proposal):
    assert screen(proposal) == "kind"


def admit(facts, *kept, channel=""):
    return biography.admit(facts, kept, TODAY, channel)


def told(proposal, *channels):
    return dataclasses.replace(proposal, told=channels or (ROOM,))


def test_an_about_fact_under_the_cap_is_added():
    admission = admit([], said())

    assert admission == biography.Admission((said(),), (), 0)


def test_at_the_cap_an_about_fact_is_refused_and_counted():
    stored = [about(1, "x" * 1995)]

    assert admit(stored, said("six ch")) == biography.Admission((), (), 1)
    assert admit(stored, said("five!")).add == (said("five!"),)


def test_the_cap_counts_the_facts_added_in_the_same_batch():
    stored = [about(1, "x" * 1990)]

    admission = admit(stored, said("123456"), said("abcdef"))

    assert admission == biography.Admission((said("123456"),), (), 1)


def test_lately_facts_do_not_count_toward_the_character_cap():
    stored = [about(1, "x" * 1995), lately(2, TODAY, "y" * 100)]

    assert admit(stored, said("five!")).full == 0


def test_a_lately_fact_at_the_cap_displaces_the_oldest_lately():
    stored = [
        about(1, "has a cousin"),
        lately(2, "2026-11-18"),
        lately(3, "2026-11-10"),
        lately(4, "2026-11-19"),
        lately(5, "2026-11-12"),
        lately(6, "2026-11-20"),
    ]
    new = Proposal(LATELY, "fixed a bike tyre", LIVED)

    assert admit(stored, new) == biography.Admission((new,), (3,), 0)
    assert admit(stored[:-1], new) == biography.Admission((new,), (), 0)


def test_two_lately_facts_at_the_cap_displace_the_two_oldest():
    stored = [lately(i, f"2026-11-{10 + i}") for i in range(1, 6)]
    new = [Proposal(LATELY, t, LIVED) for t in ("one", "two")]

    assert admit(stored, *new) == biography.Admission(tuple(new), (1, 2), 0)


def test_one_batch_never_adds_more_lately_facts_than_the_cap():
    new = [Proposal(LATELY, f"day {i}", LIVED) for i in range(6)]

    assert admit([], *new).add == tuple(new[1:])


def test_an_expired_lately_fact_does_not_count_toward_the_cap():
    stored = [lately(i, "2026-11-19") for i in range(1, 5)]
    stored.append(lately(5, "2026-10-01"))
    new = Proposal(LATELY, "fixed a bike tyre", LIVED)

    assert admit(stored, new).remove == ()


def test_replaces_removes_exactly_that_id():
    stored = [about(3, "has a nephew"), about(4, "no siblings"), about(5, "a cook")]
    fix = Proposal(ABOUT, "has a sister", SAID, OWN[0], replaces=4)

    assert admit(stored, fix) == biography.Admission((told(fix),), (4,), 0)


def test_replaces_of_an_unknown_id_is_a_plain_addition():
    fix = Proposal(ABOUT, "has a sister", SAID, OWN[0], replaces=9)

    assert admit([about(3, "a cook")], fix) == biography.Admission((fix,), (), 0)


def test_a_replaced_facts_characters_are_freed_before_the_cap():
    stored = [about(1, "x" * 1990), about(2, "y" * 10)]
    fix = Proposal(ABOUT, "z" * 10, SAID, OWN[0], replaces=2)

    assert admit(stored, fix) == biography.Admission((told(fix),), (2,), 0)


def test_a_refused_proposal_does_not_remove_its_target():
    stored = [about(1, "x" * 1990), about(2, "y" * 10)]
    fix = Proposal(ABOUT, "z" * 11, SAID, OWN[0], replaces=2)

    assert admit(stored, fix) == biography.Admission((), (), 1)


def test_a_text_already_stored_for_the_kind_is_not_added_and_removes_nothing():
    stored = [about(1, "has a cousin"), about(2, "a cook")]
    again = Proposal(ABOUT, "Has A Cousin", SAID, OWN[0], replaces=2)

    assert admit(stored, again, channel=ROOM) == biography.Admission((), (), 0)


def test_the_same_text_twice_in_a_batch_is_added_once():
    assert admit([], said("a cook"), said("A cook")).add == (said("a cook"),)


def test_the_same_text_under_the_other_kind_is_added():
    new = Proposal(LATELY, "has a cousin", LIVED)

    assert admit([about(1, "has a cousin")], new).add == (new,)


def test_usable_splits_by_kind_and_leaves_out_a_lately_older_than_14_days():
    core = about(1, "has a cousin")
    edge = lately(2, "2026-11-06")
    stale = lately(3, "2026-11-05")

    assert biography.usable([core, edge, stale], TODAY) == ([core], [edge])


def said_lately(id_, day, text=None):
    return Fact(id_, LATELY, text or f"thing {id_}", day, (ROOM,), SAID)


@pytest.mark.parametrize("kind", [ABOUT, LATELY])
def test_saying_a_fact_in_another_room_keeps_both_rooms(kind):
    stored = Fact(4, kind, "painted the shed", "2026-11-10", (ROOM,), SAID)
    again = Proposal(kind, "Painted the shed", SAID, OWN[0])

    assert admit([stored], again, channel=OTHER) == biography.Admission(
        (told(again, ROOM, OTHER),), (4,), 0
    )


def test_an_about_fact_said_again_where_it_was_told_is_left_alone():
    stored = about(4, "has a cousin")

    assert admit([stored], said(), channel=ROOM) == biography.Admission((), (), 0)


def test_a_correction_keeps_the_rooms_the_fact_was_told_in():
    fix = Proposal(ABOUT, "has two cousins", SAID, OWN[0], replaces=4)

    assert admit([about(4, "has a cousin")], fix, channel=OTHER).add == (
        told(fix, ROOM, OTHER),
    )


@pytest.mark.parametrize(
    ("stored", "kind"),
    [(about(4, "no siblings"), LATELY), (said_lately(4, TODAY), ABOUT)],
)
def test_replaces_of_a_fact_of_the_other_kind_is_a_plain_addition(stored, kind):
    fix = Proposal(kind, "painted the shed", SAID, OWN[0], replaces=4)

    assert admit([stored], fix) == biography.Admission((fix,), (), 0)


@pytest.mark.parametrize("target", [about(4, "a cook"), said_lately(4, TODAY)])
def test_a_lived_proposal_does_not_replace_a_said_fact(target):
    fix = Proposal(target.kind, "painted the shed", LIVED, replaces=4)

    assert admit([target], fix) == biography.Admission((fix,), (), 0)


def full_of_said(count=5):
    return [said_lately(i, f"2026-11-1{i}") for i in range(1, count + 1)]


def full_of_lived(first=11):
    return [lately(i, f"2026-11-{i:02}") for i in range(first, first + 5)]


def test_said_facts_filling_their_cap_leave_room_for_a_lived_one():
    new = Proposal(LATELY, "fixed a bike tyre", LIVED)

    assert admit(full_of_said(), new) == biography.Admission((new,), (), 0)


def test_a_lived_proposal_displaces_only_the_oldest_lived_fact():
    stored = [*full_of_said(), *full_of_lived()]
    new = Proposal(LATELY, "fixed a bike tyre", LIVED)

    assert admit(stored, new) == biography.Admission((new,), (11,), 0)


def test_a_said_proposal_displaces_only_the_oldest_said_fact():
    stored = [*full_of_lived(6), *full_of_said()]
    new = Proposal(LATELY, "painted the shed", SAID, OWN[0])

    assert admit(stored, new, channel=ROOM) == biography.Admission(
        (told(new),), (1,), 0
    )


def test_a_batch_fills_each_source_apart():
    spoken = Proposal(LATELY, "painted the shed", SAID, OWN[0])
    lived = Proposal(LATELY, "fixed a bike tyre", LIVED)

    assert admit(full_of_said(4), spoken, lived, channel=ROOM) == biography.Admission(
        (told(spoken), lived), (), 0
    )


def test_saying_a_stored_lately_fact_again_refreshes_it():
    stored = said_lately(4, "2026-11-10", "painted the shed")
    again = Proposal(LATELY, "Painted the shed", SAID, OWN[0])

    assert admit([stored], again) == biography.Admission((told(again),), (4,), 0)


@pytest.mark.parametrize(
    "stored",
    [
        said_lately(4, "2026-11-10", "painted the shed"),
        lately(4, "2026-11-10", "painted the shed"),
    ],
)
def test_imagining_a_stored_lately_fact_again_does_not_refresh_it(stored):
    again = Proposal(LATELY, "painted the shed", LIVED)

    assert admit([stored], again) == biography.Admission((), (), 0)


def test_a_refresh_at_the_cap_displaces_nothing_else():
    stored = [said_lately(i, f"2026-11-1{i}") for i in range(1, 6)]
    again = Proposal(LATELY, "thing 3", SAID, OWN[0])

    assert admit(stored, again) == biography.Admission((told(again),), (3,), 0)


@pytest.mark.parametrize(
    "line",
    [
        "if i won the raffle i'd buy a barge",
        "If I had the time I would keep goats",
        "honestly if i ever retire i'm getting a kiln",
    ],
)
def test_a_hypothetical_line_is_no_evidence(line):
    proposal = Proposal(LATELY, "owns a barge", SAID, line)
    from camosur.brain import biography

    assert biography.screen(proposal, [line], ()) == "hypothetical"


def test_telling_an_imagined_fact_makes_it_said():
    stored = [lately(1, TODAY, text="repainted the shed door")]
    spoken = Proposal(LATELY, "repainted the shed door", SAID, OWN[0])
    assert admit(stored, spoken, channel=ROOM) == biography.Admission(
        (told(spoken),), (1,), 0
    )


def test_a_told_lived_fact_counts_against_the_said_cap():
    stored = [*full_of_said(), lately(9, TODAY, "repainted the shed door")]
    spoken = Proposal(LATELY, "repainted the shed door", SAID, OWN[0], replaces=9)

    assert admit(stored, spoken, channel=ROOM) == biography.Admission(
        (told(spoken),), (1, 9), 0
    )
