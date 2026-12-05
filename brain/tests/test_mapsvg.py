import xml.etree.ElementTree as ET

from brain.west_marches import mapsvg, sites
from brain.west_marches.hexmap import FEATURES, TERRAIN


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
    ET.fromstring(svg)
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


def test_site_badges_differ_by_shape_when_cleared():
    def tag(stage):
        hexes = {(1, 0): {"terrain": "F", "feature": "cave", "stage": stage}}
        return mapsvg.render(hexes, None, "Ashford")

    open_svg, cleared_svg = tag(0), tag(len(sites.KINDS))
    assert "<polyline" in cleared_svg and "<polyline" not in open_svg
    assert 'r="3" fill="none"' in open_svg and 'r="3" fill="none"' not in cleared_svg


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
