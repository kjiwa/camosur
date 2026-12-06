"""Pure SVG hex map renderer (stdlib only)."""

from dataclasses import dataclass
from html import escape
from math import cos, radians, sin, sqrt

from brain.west_marches import assets, sites
from brain.west_marches.hexmap import FEATURES, TERRAIN, TOWN_HEX

HEX_RADIUS = 48.0
VIEWBOX_PAD = 24.0
# Keeps text off user-space zero: Chrome reports a client width for text that straddles it,
# which flags the town label as overflowing.
ORIGIN = 1000.0
BADGE_R = 9.5
BADGE_DY = -HEX_RADIUS * 0.56
TAG_DY = 2.0
# The party marker sits between the terrain badge and the feature tag, covering neither.
PARTY_R = 8.5
PARTY_STROKE = 2.0
PARTY_DY = -7.5

LIGHT_PALETTE = {
    "surface": "#ffffff",
    "card": "#f7f7f7",
    "ink": "#1b1b1b",
    "muted": "#595959",
    "border": "#595959",
    "hex_stroke": "#4a4a4a",
    "badge_bg": "#ffffff",
    "badge_ink": "#1b1b1b",
    "party_bg": "#b71c1c",
    "party_ink": "#ffffff",
    "accent": "#0272b5",
    "town": "#f6e8b8",
    "P": "#edf2d6",
    "F": "#d5ead8",
    "H": "#f2e5cf",
    "M": "#e2e5ea",
    "S": "#d3e7e4",
    "W": "#eadad7",
}

DARK_PALETTE = {
    "surface": "#141414",
    "card": "#1f1f1f",
    "ink": "#e8e8e8",
    "muted": "#a9a9a9",
    "border": "#8e949e",
    "hex_stroke": "#8e949e",
    "badge_bg": "#141414",
    "badge_ink": "#f0f0f0",
    "party_bg": "#ef5350",
    "party_ink": "#141414",
    "accent": "#64b5f6",
    "town": "#3a3018",
    "P": "#2b331f",
    "F": "#1c3324",
    "H": "#382d1e",
    "M": "#282d36",
    "S": "#1c3130",
    "W": "#362224",
}

FEATURE_GLYPHS = {
    "ruins": "R",
    "cave": "C",
    "shrine": "S",
    "tower": "T",
    "lair": "L",
}


@dataclass(frozen=True)
class Hex:
    index: int
    coord: tuple[int, int]
    fill: str
    badge: str
    label: str
    feature: str | None = None
    cleared: bool = False
    tile_href: str | None = None
    is_town: bool = False


def _fill(name: str, /, **values: object) -> str:
    return assets.template(name).substitute(values)


def _hex_center(q: int, r: int) -> tuple[float, float]:
    return (
        ORIGIN + sqrt(3) * (q + r / 2.0) * HEX_RADIUS,
        ORIGIN + 1.5 * r * HEX_RADIUS,
    )


def _hex_points(
    cx: float, cy: float, radius: float = HEX_RADIUS
) -> list[tuple[float, float]]:
    return [
        (
            cx + radius * cos(radians(60 * i + 30)),
            cy + radius * sin(radians(60 * i + 30)),
        )
        for i in range(6)
    ]


def _points_attr(pts: list[tuple[float, float]]) -> str:
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)


def site_mark_id(cleared: bool) -> str:
    """A check for a cleared site, an open ring for one still to clear."""
    return "map-site-cleared" if cleared else "map-site-open"


def _use(target: str, x: float, y: float) -> str:
    return _fill("map-use.svg", id=target, x=f"{x:.1f}", y=f"{y:.1f}")


def _tile(href: str, clip_id: str, points: str, cx: float, cy: float) -> str:
    half_w = sqrt(3) / 2.0 * HEX_RADIUS
    return _fill(
        "map-tile.svg",
        href=escape(href),
        x=f"{cx - half_w:.1f}",
        y=f"{cy - HEX_RADIUS:.1f}",
        width=f"{half_w * 2:.1f}",
        height=f"{HEX_RADIUS * 2:.1f}",
        clip=clip_id,
        points=points,
    )


def _art(cell: Hex, points: str, cx: float, cy: float) -> tuple[str, str]:
    """What fills the hex, as the clip path it needs and the markup."""
    if cell.tile_href:
        clip_id = f"hex-clip-{cell.index}"
        clip = _fill("map-clip.svg", id=clip_id, points=points)
        return clip, _tile(cell.tile_href, clip_id, points, cx, cy)
    if cell.is_town:
        return "", _use("map-town-house", cx, cy)
    return "", _use(f"map-terrain-{cell.badge}", cx, cy)


def _badge(badge: str, cx: float, cy: float) -> str:
    badge_y = cy + BADGE_DY
    return _fill(
        "map-badge.svg",
        x=f"{cx:.1f}",
        y=f"{badge_y:.1f}",
        radius=BADGE_R,
        text_y=f"{badge_y + 3.8:.1f}",
        badge=escape(badge),
    )


def _tag(feature: str, cleared: bool, cx: float, cy: float) -> str:
    """The site kind, marked cleared or not."""
    return _fill(
        "map-tag.svg",
        rect_x=f"{cx - 26:.1f}",
        rect_y=f"{cy + TAG_DY:.1f}",
        mark=_use(site_mark_id(cleared), cx - 19, cy + 9),
        text_x=f"{cx + 6:.1f}",
        text_y=f"{cy + 12.2:.1f}",
        feature=escape(feature),
    )


def _label(label: str, cx: float, cy: float) -> str:
    label_y = cy + HEX_RADIUS * 0.68
    return _fill(
        "map-label.svg",
        rect_x=f"{cx - 26:.1f}",
        rect_y=f"{label_y - 9.5:.1f}",
        x=f"{cx:.1f}",
        y=f"{label_y:.1f}",
        label=escape(label),
    )


def _render_hex(cell: Hex) -> tuple[str, str]:
    q, r = cell.coord
    cx, cy = _hex_center(q, r)
    points = _points_attr(_hex_points(cx, cy))
    clip, art = _art(cell, points, cx, cy)
    markup = _fill(
        "map-hex.svg",
        coord=f"{q},{r}",
        points=points,
        fill=cell.fill,
        art=art,
        badge=_badge(cell.badge, cx, cy),
        tag=_tag(cell.feature, cell.cleared, cx, cy) if cell.feature else "",
        label=_label(cell.label, cx, cy),
    )
    return clip, markup


def _render_party(q: int, r: int) -> str:
    cx, cy = _hex_center(q, r)
    return _fill("map-party.svg", mark=_use("map-party", cx, cy + PARTY_DY))


def _svg_style() -> str:
    declarations = assets.template("map-vars.css")
    palette = _fill(
        "map-palette.css",
        light=declarations.substitute(LIGHT_PALETTE),
        dark=declarations.substitute(DARK_PALETTE),
    )
    return f"{palette}\n{assets.text('map.css')}"


def render(
    hexes: dict[tuple[int, int], dict],
    party: tuple[int, int] | None,
    town: str,
    tiles: dict[str, str] | None = None,
) -> str:
    """Render explored hexes, town at (0,0), and optional party marker as standalone SVG."""
    coords: set[tuple[int, int]] = {TOWN_HEX, *hexes.keys()}
    if party is not None:
        coords.add(party)

    xs: list[float] = []
    ys: list[float] = []
    half_w = sqrt(3) / 2.0 * HEX_RADIUS
    for q, r in coords:
        cx, cy = _hex_center(q, r)
        xs.extend((cx - half_w, cx + half_w))
        ys.extend((cy - HEX_RADIUS, cy + HEX_RADIUS))

    min_x = min(xs) - VIEWBOX_PAD
    min_y = min(ys) - VIEWBOX_PAD
    width = max(xs) - min(xs) + VIEWBOX_PAD * 2
    height = max(ys) - min(ys) + VIEWBOX_PAD * 2

    tile_map = tiles or {}

    # Always draw town at (0,0)
    cells = [
        Hex(
            0,
            TOWN_HEX,
            fill="--map-town",
            badge="T",
            label=town[:10],
            tile_href=tile_map.get("town"),
            is_town=True,
        )
    ]

    for idx, coord in enumerate(sorted(hexes), start=1):
        if coord == TOWN_HEX:
            continue
        item = hexes[coord]
        code = item.get("terrain", "P")
        if code not in TERRAIN:
            code = "P"
        feature = item.get("feature")
        if feature not in FEATURES:
            feature = None
        cells.append(
            Hex(
                idx,
                coord,
                fill=f"--map-t-{code}",
                badge=code,
                label=f"{coord[0]},{coord[1]}",
                feature=feature,
                cleared=sites.cleared(item),
                tile_href=tile_map.get(code),
            )
        )

    clips, markup = zip(*(_render_hex(cell) for cell in cells), strict=True)
    glyphs = _fill("map-defs.svg", party_radius=PARTY_R, party_stroke=PARTY_STROKE)
    return _fill(
        "map.svg",
        viewbox=f"{min_x:.1f} {min_y:.1f} {width:.1f} {height:.1f}",
        town=escape(town),
        style=_svg_style(),
        defs="\n".join((glyphs, *filter(None, clips))),
        hexes="\n".join(markup),
        party="" if party is None else _render_party(*party),
    )
