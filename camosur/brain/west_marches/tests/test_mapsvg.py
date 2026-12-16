import xml.etree.ElementTree as ET
from math import sqrt

import pytest
from margrave import sites
from margrave.hexmap import FEATURES, TERRAIN

from camosur.brain.west_marches import mapsvg

SVG = "{http://www.w3.org/2000/svg}"


def test_render_empty_map_has_town_and_valid_xml():
    svg = mapsvg.render({}, None, "Ashford")
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    assert "Ashford" in svg
    assert "party-marker" not in svg


def test_render_all_terrains_features_and_party():
    hexes = {
        (1, 0): {
            "q": 1,
            "r": 0,
            "terrain": "P",
            "feature": "ruins",
            "stage": 0,
            "notes": ["secret note"],
        },
        (1, -1): {"q": 1, "r": -1, "terrain": "F", "feature": "cave", "stage": 3},
        (0, -1): {"q": 0, "r": -1, "terrain": "H", "feature": "shrine", "stage": 1},
        (-1, 0): {"q": -1, "r": 0, "terrain": "M", "feature": "tower", "stage": 0},
        (-1, 1): {"q": -1, "r": 1, "terrain": "S", "feature": "lair", "stage": 0},
        (0, 1): {"q": 0, "r": 1, "terrain": "W", "feature": None, "stage": 0},
    }
    svg = mapsvg.render(hexes, (1, -1), "Oakridge")
    for element in ET.fromstring(svg).iter():
        assert "aria-label" not in element.attrib or "role" in element.attrib
    for code in TERRAIN:
        assert f">{code}</text>" in svg
    for feat in FEATURES:
        assert f">{feat}</text>" in svg
    assert "party-marker" in svg
    assert "secret note" not in svg


def test_render_never_leaks_notes_seed_or_nicks():
    hexes = {
        (2, 0): {
            "q": 2,
            "r": 0,
            "terrain": "F",
            "feature": "ruins",
            "stage": 0,
            "notes": ["erin found 999999 gold"],
            "seed": 424242,
            "nick": "erin",
        }
    }
    svg = mapsvg.render(hexes, (2, 0), "Mossford")
    for forbidden in ("erin", "999999", "424242", "secret"):
        assert forbidden not in svg


def _by_id(svg):
    return {el.get("id"): el for el in ET.fromstring(svg).iter() if el.get("id")}


def _targets(svg):
    return [el.get("href")[1:] for el in ET.fromstring(svg).iter(f"{SVG}use")]


def test_site_badges_differ_by_shape_when_cleared():
    def tag(stage):
        hexes = {(1, 0): {"terrain": "F", "feature": "cave", "stage": stage}}
        return mapsvg.render(hexes, None, "Ashford")

    open_svg, cleared_svg = tag(0), tag(len(sites.KINDS))
    assert mapsvg.site_mark_id(True) in _targets(cleared_svg)
    assert mapsvg.site_mark_id(False) not in _targets(cleared_svg)
    assert mapsvg.site_mark_id(False) in _targets(open_svg)
    assert mapsvg.site_mark_id(True) not in _targets(open_svg)
    marks = _by_id(open_svg)
    assert marks[mapsvg.site_mark_id(True)].find(f"{SVG}polyline") is not None
    ring = marks[mapsvg.site_mark_id(False)].find(f"{SVG}circle")
    assert (ring.get("r"), ring.get("fill")) == ("3", "none")


def test_every_use_target_is_defined_inside_the_map():
    hexes = {
        (q, 1): {"terrain": code, "feature": "cave", "stage": 0}
        for q, code in enumerate(TERRAIN)
    }
    svg = mapsvg.render(hexes, (1, 1), "Ashford")
    assert _targets(svg)
    assert set(_targets(svg)) <= set(_by_id(svg))


def test_the_party_marker_covers_neither_the_terrain_badge_nor_the_feature_tag():
    reach = mapsvg.PARTY_R + mapsvg.PARTY_STROKE / 2
    top = mapsvg.PARTY_DY - reach
    bottom = mapsvg.PARTY_DY + reach
    assert top >= mapsvg.BADGE_DY + mapsvg.BADGE_R
    assert bottom <= mapsvg.TAG_DY


def test_attribute_values_with_quotes_stay_well_formed():
    town = """The "Gilded" Wren's Rest"""
    root = ET.fromstring(mapsvg.render({}, None, town))
    assert root.get("aria-label") == f"Hex map of {town}"


def _texts(svg):
    return list(ET.fromstring(svg).iter(f"{SVG}text"))


@pytest.mark.parametrize(
    "town",
    ["Ashford", "Greyhollow", "Lower Wickering-upon-the-Marsh", "Q" * 48],
)
def test_the_town_label_holds_the_whole_name(town):
    svg = mapsvg.render({}, (0, 0), town)
    label = ET.fromstring(svg).find(f".//{SVG}text[@class='town-name']")
    shown = "".join(label.itertext())
    assert shown.replace(" ", "") == town.replace(" ", "")


def test_the_party_marker_in_town_stands_beside_the_house():
    root = ET.fromstring(mapsvg.render({}, (0, 0), "Ashford"))
    marker = root.find(f".//{SVG}g[@class='party-marker']/{SVG}circle")
    house = root.find(f".//{SVG}use[@href='#map-town-house']")
    roof = root.find(f".//{SVG}g[@id='map-town-house']/{SVG}polygon")
    half = max(abs(float(x)) for x in roof.get("points").split()[::2])
    left = float(marker.get("cx")) - float(marker.get("r"))
    assert left >= float(house.get("x")) + half


def test_no_map_text_straddles_user_space_zero():
    """Chrome reports a box for such text, which reads as an overflow."""
    hexes = {(1, 0): {"terrain": "F", "feature": "cave", "stage": 0}}
    for text in _texts(mapsvg.render(hexes, (1, 0), "Ashford")):
        assert float(text.get("x", "0")) > mapsvg.ORIGIN / 2


@pytest.mark.parametrize(
    "town", ["Ashford", "Greyhollow", "Lower Wickering-upon-the-Marsh", "Q" * 48]
)
def test_the_town_label_stays_inside_its_hex(town):
    """The hexes drawn after the town's would cover whatever spills out of it."""
    root = ET.fromstring(mapsvg.render({}, None, town))
    rect = root.find(f".//{SVG}rect[@class='town-name-box']")
    x, y, width, height = (float(rect.get(k)) for k in ("x", "y", "width", "height"))
    below = y + height - mapsvg.ORIGIN
    half = sqrt(3) * (mapsvg.HEX_RADIUS - below)
    assert x >= mapsvg.ORIGIN - half - 0.1
    assert x + width <= mapsvg.ORIGIN + half + 0.1
