import xml.etree.ElementTree as ET

from brain.west_marches import mapsvg
from brain.west_marches.hexmap import FEATURES, TERRAIN


def _relative_luminance(hex_color: str) -> float:
    raw = hex_color.lstrip("#")
    channels = [int(raw[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]

    def _linear(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (_linear(c) for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(c1: str, c2: str) -> float:
    l1, l2 = _relative_luminance(c1), _relative_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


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
            "notes": ["secret note"],
        },
        (1, -1): {"q": 1, "r": -1, "terrain": "F", "feature": "cave"},
        (0, -1): {"q": 0, "r": -1, "terrain": "H", "feature": "shrine"},
        (-1, 0): {"q": -1, "r": 0, "terrain": "M", "feature": "tower"},
        (-1, 1): {"q": -1, "r": 1, "terrain": "S", "feature": "lair"},
        (0, 1): {"q": 0, "r": 1, "terrain": "W", "feature": None},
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
            "notes": ["erin found 999999 gold"],
            "seed": 424242,
            "nick": "erin",
        }
    }
    svg = mapsvg.render(hexes, (2, 0), "Mossford")
    html = mapsvg.render_page(
        svg,
        campaign="west",
        town="Mossford",
        explored=1,
        party_line="Party at 2,0",
    )
    for forbidden in ("erin", "999999", "424242", "secret"):
        assert forbidden not in svg
        assert forbidden not in html


def test_render_with_tiles_embeds_clip_paths_and_images():
    hexes = {(1, 0): {"q": 1, "r": 0, "terrain": "F", "feature": None}}
    tiles = {"F": "tiles/F.webp", "town": "tiles/town.webp"}
    svg = mapsvg.render(hexes, None, "Ashford", tiles=tiles)
    ET.fromstring(svg)
    assert "<clipPath" in svg
    assert 'href="tiles/F.webp"' in svg
    assert 'href="tiles/town.webp"' in svg


def test_render_page_escapes_html_and_sets_refresh():
    svg = mapsvg.render({}, None, "<script>alert(1)</script>")
    html = mapsvg.render_page(
        svg,
        campaign="<bad>",
        town="<script>alert(1)</script>",
        explored=0,
        party_line="At town",
    )
    assert "<script>alert(1)</script>" not in html
    assert "&lt;bad&gt;" in html
    assert '<meta http-equiv="refresh" content="60">' in html


def test_wcag_contrast_in_both_light_and_dark_palettes():
    for name, p in (("light", mapsvg.LIGHT_PALETTE), ("dark", mapsvg.DARK_PALETTE)):
        assert _contrast(p["ink"], p["surface"]) >= 4.5, name
        assert _contrast(p["ink"], p["card"]) >= 4.5, name
        assert _contrast(p["muted"], p["surface"]) >= 4.5, name
        assert _contrast(p["muted"], p["card"]) >= 4.5, name
        assert _contrast(p["badge_ink"], p["badge_bg"]) >= 4.5, name
        assert _contrast(p["party_ink"], p["party_bg"]) >= 4.5, name
        assert _contrast(p["border"], p["surface"]) >= 3.0, name
        assert _contrast(p["border"], p["card"]) >= 3.0, name
        assert _contrast(p["hex_stroke"], p["town"]) >= 3.0, name
        for code in TERRAIN:
            assert _contrast(p["hex_stroke"], p[code]) >= 3.0, (name, code)
            assert _contrast(p["ink"], p[code]) >= 4.5, (name, code)
