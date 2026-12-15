import pytest

from camosur.brain.west_marches import intent

HERE = (0, 1)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("go sw", ("sw",)),
        ("go southwest", ("sw",)),
        ("I head north-east", ("ne",)),
        ("we walk to the east", ("e",)),
        ("travel west", ("w",)),
        ("go north", ("nw", "ne")),
        ("move south", ("sw", "se")),
        ("flee", ("nw",)),
        ("retreat!", ("nw",)),
        ("return to town", ("nw",)),
        ("go back home", ("nw",)),
        ("run to the town", ("nw",)),
        ("run away east", None),
        ("go sw and attack the spider", None),
        ("I search the room", None),
        ("go", None),
        ("attack", None),
    ],
)
def test_move_intent_reads_a_travel_line(text, expected):
    assert intent.move_intent(text, HERE) == expected


def test_a_party_in_town_has_nowhere_to_flee():
    assert intent.move_intent("flee", (0, 0)) is None
    assert intent.move_intent("return home", (0, 0)) is None
    assert intent.move_intent("go east", (0, 0)) == ("e",)
