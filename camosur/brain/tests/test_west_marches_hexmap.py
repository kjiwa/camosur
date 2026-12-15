import pytest

from camosur.brain.west_marches import hexmap

DISC = [
    (q, r) for q in range(-6, 7) for r in range(-6, 7) if hexmap.distance((q, r)) <= 6
]


def test_terrain_and_features_are_stable_per_seed():
    first = [(hexmap.terrain(7, q, r), hexmap.feature(7, q, r)) for q, r in DISC]
    again = [(hexmap.terrain(7, q, r), hexmap.feature(7, q, r)) for q, r in DISC]
    other = [(hexmap.terrain(8, q, r), hexmap.feature(8, q, r)) for q, r in DISC]
    assert first == again
    assert first != other


def test_every_terrain_letter_has_a_name():
    assert set(hexmap.TERRAIN_NAMES) == set(hexmap.TERRAIN)


def test_terrain_letters_and_feature_names_are_known():
    assert {hexmap.terrain(3, q, r) for q, r in DISC} <= set("PFHMSW")
    found = {hexmap.feature(3, q, r) for q, r in DISC}
    assert None in found
    assert found - {None} <= set(hexmap.FEATURES)
    featured = [h for h in DISC if hexmap.feature(3, *h)]
    assert 0 < len(featured) < len(DISC) // 2


def test_town_hex_has_no_feature():
    assert all(hexmap.feature(seed, 0, 0) is None for seed in range(200))


@pytest.mark.parametrize(
    ("hex_", "expected"),
    [
        ((0, 0), 0),
        ((1, 0), 1),
        ((1, -1), 1),
        ((2, -1), 2),
        ((-3, 3), 3),
        ((3, 3), 6),
        ((-6, 0), 6),
    ],
)
def test_distance_from_town(hex_, expected):
    assert hexmap.distance(hex_) == expected


def test_distance_between_hexes():
    assert hexmap.distance((2, 1), (-1, 3)) == 3


@pytest.mark.parametrize(
    ("ring", "cr"), [(1, 1), (2, 1), (3, 2), (4, 2), (5, 3), (6, 3), (9, 3)]
)
def test_danger_tier_by_ring(ring, cr):
    assert hexmap.max_cr(ring) == cr


def test_town_has_no_danger_tier():
    with pytest.raises(hexmap.HexError):
        hexmap.max_cr(0)


def test_neighbours_cover_six_directions_at_distance_one():
    around = hexmap.neighbours(2, -1)
    assert set(around) == {"e", "ne", "nw", "w", "sw", "se"}
    assert all(hexmap.distance(h, (2, -1)) == 1 for h in around.values())
    assert around["e"] == (3, -1)
    assert around["nw"] == (2, -2)


def test_direction_names_the_nearest_compass_point():
    assert hexmap.direction((0, 0), (3, 0)) == "e"
    assert hexmap.direction((0, 0), (-2, 0)) == "w"
    assert hexmap.direction((0, 0), (0, -4)) == "nw"
    assert hexmap.direction((0, 0), (2, 3)) == "se"


def test_summary_at_town_and_on_expedition():
    discovered = {
        (1, 0): {"terrain": "S", "feature": ""},
        (-4, 0): {"terrain": "H", "feature": "ruins"},
        (-3, 0): {"terrain": "P", "feature": ""},
    }
    in_town = hexmap.summary(discovered, None, "Oakhaven")
    assert in_town == [
        "At Oakhaven (0,0), ring 0. 3 hexes explored.",
        "Around: e swamp, ne -, nw -, w -, sw -, se - (- unexplored)",
    ]
    away = hexmap.summary(discovered, (-4, 0), "Oakhaven")
    assert away == [
        "Party at -4,0: hills (ruins), ring 4; town 4 hexes e. 3 hexes explored.",
        "Around: e plains, ne -, nw -, w -, sw -, se - (- unexplored)",
    ]
    for line in in_town + away:
        assert line.isascii()
        assert len(line.encode()) < 400


def test_hex_item_records_terrain_and_feature():
    item = hexmap.hex_item(5, 2, -1, "2026-11-23", "0001")
    assert item == {
        "q": 2,
        "r": -1,
        "terrain": hexmap.terrain(5, 2, -1),
        "feature": hexmap.feature(5, 2, -1),
        "date": "2026-11-23",
        "expedition": "0001",
        "notes": [],
        "stage": 0,
    }


def test_every_heading_alias_is_a_hex_direction():
    assert set(hexmap.HEADINGS.values()) == set(hexmap.DIRECTIONS)


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("SW", "sw"),
        ("southwest", "sw"),
        ("South-West", "sw"),
        ("north east", "ne"),
        ("east", "e"),
        ("west", "w"),
        ("north", None),
        ("south", None),
        ("sideways", None),
    ],
)
def test_heading_reads_a_compass_word(word, expected):
    assert hexmap.heading(word) == expected


def test_bearing_counts_hexes_and_names_the_heading_from_any_origin():
    assert hexmap.bearing((0, 1)) == "1 hex se"
    assert hexmap.bearing((-1, 1), (1, 0)) == "2 hexes w"
    assert hexmap.bearing((1, 0), (1, 0)) == "here"


def test_way_home_names_town_from_off_the_town():
    assert hexmap.way_home((1, 0)) == "town 1 hex w"
    assert hexmap.way_home((0, 2)) == "town 2 hexes nw"
