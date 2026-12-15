import pytest

from camosur.brain.tests.west_marches_support import ScriptedRng
from camosur.brain.west_marches import dice


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("d20", dice.Dice(1, 20, 0)),
        ("2d6", dice.Dice(2, 6, 0)),
        ("1d8+3", dice.Dice(1, 8, 3)),
        ("1d4-1", dice.Dice(1, 4, -1)),
        ("100d100", dice.Dice(100, 100, 0)),
    ],
)
def test_parse_accepts_the_grammar(text, expected):
    assert dice.parse(text) == expected


@pytest.mark.parametrize(
    "text", ["0d6", "101d6", "1d7", "d", "2d", "banana", "1d6+", "", "1d6 + 2"]
)
def test_parse_rejects_with_the_accepted_form(text):
    with pytest.raises(dice.DiceError, match="NdM"):
        dice.parse(text)


def test_dice_error_is_a_value_error():
    assert issubclass(dice.DiceError, ValueError)


def test_roll_sums_dice_and_modifier():
    result = dice.roll(dice.parse("2d6+3"), ScriptedRng(4, 5, sides=(6,)))
    assert result == dice.Roll(total=12, rolls=(4, 5))


def test_roll_negative_modifier_keeps_the_rolls():
    result = dice.roll(dice.parse("1d4-1"), ScriptedRng(3, sides=(4,)))
    assert result == dice.Roll(total=2, rolls=(3,))


def test_roll_asks_for_each_die_with_its_sides():
    rng = ScriptedRng(1, 1, 1, sides=(8,))
    dice.roll(dice.parse("3d8"), rng)
    assert rng.bounds == [(1, 8)] * 3


def test_d20_normal_rolls_one_die():
    result = dice.d20(ScriptedRng(14, sides=(20,)), "normal")
    assert result == dice.D20(rolls=(14,), kept=14)


def test_d20_advantage_keeps_the_higher():
    result = dice.d20(ScriptedRng(7, 15, sides=(20,)), "advantage")
    assert result == dice.D20(rolls=(7, 15), kept=15)


def test_d20_disadvantage_keeps_the_lower():
    result = dice.d20(ScriptedRng(7, 15, sides=(20,)), "disadvantage")
    assert result == dice.D20(rolls=(7, 15), kept=7)


def test_d20_rejects_an_unknown_mode():
    with pytest.raises(ValueError, match="mode"):
        dice.d20(ScriptedRng(), "lucky")
