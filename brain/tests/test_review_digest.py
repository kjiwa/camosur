from brain.review import digest
from brain.review.digest import Item
from brain.review.properties import ANSWERED_OTHER, LABELS, TALKED_OVER


def lines(slips=(), checks=(), channels=None):
    return digest.compose(
        "2026-12-14",
        24,
        channels if channels is not None else {"#lobby": 41},
        list(slips),
        list(checks),
    )


def test_one_line_a_slip_and_a_check_each_name_the_command_that_changes_it():
    got = lines(
        [Item(ANSWERED_OTHER, "#lobby", "21:14", 17)],
        [Item(TALKED_OVER, "#lobby", "22:03", 1)],
    )

    assert got == [
        "review dec 14 (24h): 41 lines of mine in #lobby, 1 slip saved, 1 to check",
        f"slip: #lobby 21:14, {LABELS[ANSWERED_OTHER]}; saved as case 17",
        f'check 1: #lobby 22:03, {LABELS[TALKED_OVER]}? "review yes 1" or "review no 1"',
    ]


def test_many_channels_are_counted_not_listed():
    assert lines(channels={"#a": 10, "#b": 5})[0].startswith(
        "review dec 14 (24h): 15 lines of mine in 2 channels"
    )


def test_slips_beyond_the_line_budget_fold_into_one_line():
    slips = [Item(TALKED_OVER, "#lobby", "21:1" + str(n), 10 + n) for n in range(4)]

    got = lines(slips)

    assert len(got) == 3
    assert got[1].endswith("saved as case 10")
    assert got[2] == "slip: 3 more saved as cases 11 to 13"


def test_every_line_is_ascii():
    got = lines(channels={"#café": 3})

    assert all(line.isascii() for line in got)
