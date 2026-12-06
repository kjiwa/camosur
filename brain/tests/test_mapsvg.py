import xml.etree.ElementTree as ET

from brain.west_marches import mapsvg, sites
from brain.west_marches.hexmap import FEATURES, TERRAIN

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


def test_render_with_tiles_embeds_clip_paths_and_images():
    hexes = {(1, 0): {"q": 1, "r": 0, "terrain": "F", "feature": None, "stage": 0}}
    tiles = {"F": "tiles/F.webp", "town": "tiles/town.webp"}
    svg = mapsvg.render(hexes, None, "Ashford", tiles=tiles)
    ET.fromstring(svg)
    assert "<clipPath" in svg
    assert 'href="tiles/F.webp"' in svg
    assert 'href="tiles/town.webp"' in svg


def test_the_party_marker_covers_neither_the_terrain_badge_nor_the_feature_tag():
    reach = mapsvg.PARTY_R + mapsvg.PARTY_STROKE / 2
    top = mapsvg.PARTY_DY - reach
    bottom = mapsvg.PARTY_DY + reach
    assert top >= mapsvg.BADGE_DY + mapsvg.BADGE_R
    assert bottom <= mapsvg.TAG_DY


def test_attribute_values_with_quotes_stay_well_formed():
    town, href = """The "Gilded" Wren's Rest""", 'tiles/a"b.webp'
    root = ET.fromstring(mapsvg.render({}, None, town, tiles={"town": href}))
    assert root.get("aria-label") == f"Hex map of {town}"
    assert root.find(".//{http://www.w3.org/2000/svg}image").get("href") == href
