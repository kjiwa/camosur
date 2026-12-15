from camosur.brain.review import digest
from camosur.brain.review.digest import Item, Tuned
from camosur.brain.review.properties import ANSWERED_OTHER, LABELS, TALKED_OVER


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


def moves(count):
    return [Tuned(f"#c{n}", "lively", "chatty", "r", n) for n in range(1, count + 1)]


def slips_of(count):
    return [Item(TALKED_OVER, "#lobby", f"21:1{n}", 10 + n) for n in range(count)]


def test_the_header_date_comes_from_a_minute_resolution_run_id():
    got = digest.compose("2026-12-14T1530Z", 24, {"#lobby": 4}, [], [])

    assert got[0].startswith("review dec 14 (24h)")


def test_a_tuned_line_names_the_move_and_the_command_that_reverts_it():
    got = digest.compose("2026-12-14", 24, {"#lobby": 4}, [], [], moves(1))

    assert got[1] == 'tuned #c1 lively -> chatty: r; "review undo 1" reverts'


def test_tuned_lines_beyond_the_budget_fold_into_one_line():
    got = digest.compose("2026-12-14", 24, {"#lobby": 4}, [], [], moves(3))

    assert len(got) == 3
    assert got[2] == 'tuned: 2 more channels, "review undo 2" to "review undo 3"'


def test_tuned_lines_share_the_budget_with_slips():
    got = digest.compose("2026-12-14", 24, {"#lobby": 4}, slips_of(3), [], moves(3))

    assert len(got) == 3
    assert got[1] == 'tuned: 3 channels, "review undo 1" to "review undo 3"'
    assert got[2] == "slip: 3 saved as cases 10 to 12"


def test_one_tuned_line_leaves_one_for_slips():
    got = digest.compose("2026-12-14", 24, {"#lobby": 4}, slips_of(2), [], moves(1))

    assert len(got) == 3
    assert got[1].startswith("tuned #c1")
    assert got[2] == "slip: 2 saved as cases 10 to 11"


def test_header_and_check_lines_are_the_ones_compose_writes():
    item = Item(TALKED_OVER, "#lobby", "09:30", 7)

    got = digest.compose("2026-12-14", 24, {"#lobby": 4}, [], [item])

    assert got == [
        digest.header("2026-12-14", 24, {"#lobby": 4}, 0, 1),
        digest.check(item),
    ]
