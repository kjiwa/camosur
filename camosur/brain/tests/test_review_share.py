import pytest

from camosur.brain.review.share import room_share
from camosur.brain.tests.review_support import ADA, BOB, GRACE, own, say


def lines(source, count, start):
    return [say(start + i, source, f"line {i}") for i in range(count)]


def test_camosurs_share_sits_against_the_spread_of_each_persons_share():
    events = [
        *lines(ADA, 4, 0),
        *lines(BOB, 4, 10),
        *lines(GRACE, 2, 20),
        *[own(30 + i, "hm") for i in range(2)],
    ]

    share = room_share(events)

    assert share.people == 3
    assert share.bot == pytest.approx(2 / 12)
    assert share.median == pytest.approx(4 / 12)
    assert (share.low, share.high) == pytest.approx((3 / 12, 4 / 12))


def test_a_person_without_a_line_does_not_count_and_nicks_fold():
    events = [say(0, "Ada!a@host", "hi"), say(1, "ada!a@other", "hey"), own(2, "yo")]

    share = room_share(events)

    assert share.people == 1
    assert share.median == pytest.approx(2 / 3)


def test_a_room_of_only_camosur_has_no_spread():
    share = room_share([own(0, "hello?")])

    assert (share.bot, share.median, share.low, share.high, share.people) == (
        1.0,
        0.0,
        0.0,
        0.0,
        0,
    )


def test_an_empty_room_has_no_share():
    assert room_share([]).bot == 0.0


def test_joins_and_ignored_commands_are_not_room_lines():
    events = [
        say(0, ADA, "", kind="join"),
        say(1, ADA, "!roll d20"),
        say(2, ADA, "real line"),
        own(3, "hm"),
    ]

    assert room_share(events).bot == pytest.approx(1 / 2)
