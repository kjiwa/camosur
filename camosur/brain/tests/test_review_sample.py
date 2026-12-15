import random

from camosur.brain.review.sample import pick
from camosur.brain.tests.review_support import ADA, say, turn


def spoken_turns(count):
    return [turn(i * 10, say(i * 10, ADA, "x")) for i in range(count)]


def test_pick_draws_only_turns_that_spoke_and_only_as_many_as_asked():
    silent = turn(500, say(500, ADA, "x"), "pass", None)
    turns = [*spoken_turns(6), silent]

    picked = pick(turns, 3, random.Random(7))

    assert len(picked) == 3
    assert silent not in picked
    assert all(t["said"] for t in picked)


def test_pick_is_repeatable_for_one_seed_and_returns_what_there_is():
    turns = spoken_turns(5)

    assert pick(turns, 2, random.Random(1)) == pick(turns, 2, random.Random(1))
    assert pick(turns[:1], 3, random.Random(1)) == turns[:1]
