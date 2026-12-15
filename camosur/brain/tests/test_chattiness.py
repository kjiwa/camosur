import pytest

from camosur.brain.chat import chattiness


def test_the_table_has_six_levels_and_a_default_inside_it():
    assert [level.name for level in chattiness.LEVELS] == [
        "silent",
        "shy",
        "quiet",
        "normal",
        "chatty",
        "lively",
    ]
    assert chattiness.level(chattiness.DEFAULT).name == "normal"
    assert chattiness.MAX == 5


@pytest.mark.parametrize(("n", "name"), [(-1, "silent"), (0, "silent"), (9, "lively")])
def test_level_clamps_to_the_table(n, name):
    assert chattiness.level(n).name == name


def test_describe_states_the_chances():
    assert chattiness.describe(4) == (
        "4 chatty: chimes in 45%, room questions 85%, opens 40% of sessions, "
        "follows up 80%"
    )
    assert chattiness.label(3) == "3 normal"


def test_chances_never_fall_as_the_level_rises():
    for field in ("chime", "question", "opener", "engaged"):
        values = [getattr(level, field) for level in chattiness.LEVELS]
        assert values == sorted(values)


def test_engaged_chances_by_level():
    assert [level.engaged for level in chattiness.LEVELS] == [
        0.0,
        0.50,
        0.60,
        0.70,
        0.80,
        0.90,
    ]


def test_parse_accepts_numbers_and_names():
    for idx, name in enumerate(chattiness.NAMES):
        assert chattiness.parse(idx) == idx
        assert chattiness.parse(str(idx)) == idx
        assert chattiness.parse(name) == idx
        assert chattiness.parse(f" {name.upper()} ") == idx

    for bad in (-1, 6, True, "", "loud", "6"):
        with pytest.raises(ValueError, match="bad chattiness"):
            chattiness.parse(bad)
