"""Pure SVG hex map renderer (stdlib only)."""

import textwrap
from dataclasses import dataclass
from html import escape
from math import cos, radians, sin, sqrt

from margrave import sites
from margrave.hexmap import FEATURES, TERRAIN, TOWN_HEX

from camosur.brain.web import assets as web
from camosur.brain.west_marches import assets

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
# In town the marker stands right of the house.
PARTY_TOWN_DX = HEX_RADIUS / 2
# The town name fills the hex below the house, which has no feature tag there, from
# TOWN_NAME_TOP down TOWN_NAME_HEIGHT, as wide as the hex is at that bottom edge. Its type
# shrinks from TOWN_NAME_SIZES' first until the wrapped name fits.
TOWN_NAME_TOP = 4.0
TOWN_NAME_HEIGHT = 26.0
TOWN_NAME_WIDTH = 2 * sqrt(3) * (HEX_RADIUS - TOWN_NAME_TOP - TOWN_NAME_HEIGHT)
TOWN_NAME_SIZES = (9.5, 8.0, 7.0, 6.0, 5.0)
# Advance of an average character of the semibold system font, in ems.
EM_PER_CHAR = 0.62
LEADING = 1.15

FEATURE_GLYPHS = {
    "ruins": "R",
    "cave": "C",
    "shrine": "S",
    "tower": "T",
    "lair": "L",
}


@dataclass(frozen=True)
class Hex:
    coord: tuple[int, int]
    fill: str
    badge: str
    label: str
    feature: str | None = None
    cleared: bool = False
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


def _art(cell: Hex, cx: float, cy: float) -> str:
    if cell.is_town:
        return _use("map-town-house", cx, cy)
    return _use(f"map-terrain-{cell.badge}", cx, cy)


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


def _wrap_town(name: str) -> tuple[float, list[str]]:
    """The largest type size the whole `name` fits at, and its lines."""
    for size in TOWN_NAME_SIZES:
        columns = int(TOWN_NAME_WIDTH / (size * EM_PER_CHAR))
        lines = textwrap.wrap(name, columns)
        if len(lines) * size * LEADING + 1 <= TOWN_NAME_HEIGHT:
            break
    return size, lines


def _town_name(name: str, cx: float, cy: float) -> str:
    size, lines = _wrap_town(name)
    step = size * LEADING
    top = cy + TOWN_NAME_TOP
    width = min(max(map(len, lines)) * size * EM_PER_CHAR + 6, TOWN_NAME_WIDTH)
    spans = "".join(
        _fill(
            "map-town-line.svg",
            x=f"{cx:.1f}",
            y=f"{top + i * step + size:.1f}",
            line=escape(line),
        )
        for i, line in enumerate(lines)
    )
    return _fill(
        "map-town-name.svg",
        rect_x=f"{cx - width / 2:.1f}",
        rect_y=f"{top:.1f}",
        width=f"{width:.1f}",
        height=f"{len(lines) * step + 1:.1f}",
        x=f"{cx:.1f}",
        size=size,
        lines=spans,
    )


def _render_hex(cell: Hex) -> str:
    q, r = cell.coord
    cx, cy = _hex_center(q, r)
    points = _points_attr(_hex_points(cx, cy))
    return _fill(
        "map-hex.svg",
        coord=f"{q},{r}",
        points=points,
        fill=cell.fill,
        art=_art(cell, cx, cy),
        badge=_badge(cell.badge, cx, cy),
        tag=_tag(cell.feature, cell.cleared, cx, cy) if cell.feature else "",
        label=(_town_name if cell.is_town else _label)(cell.label, cx, cy),
    )


def _render_party(q: int, r: int) -> str:
    cx, cy = _hex_center(q, r)
    if (q, r) == TOWN_HEX:
        cx += PARTY_TOWN_DX
    y = cy + PARTY_DY
    return _fill(
        "map-party.svg",
        x=f"{cx:.1f}",
        y=f"{y:.1f}",
        radius=PARTY_R,
        stroke=PARTY_STROKE,
        text_y=f"{y + 3.5:.1f}",
    )


def _svg_style() -> str:
    return web.text("tokens.css") + assets.text("map.css")


def drawn_hex(item: dict) -> tuple[str, str | None]:
    """The terrain and site kind a stored hex is shown with."""
    code = item.get("terrain", "P")
    feature = item.get("feature")
    return (
        code if code in TERRAIN else "P",
        feature if feature in FEATURES else None,
    )


def render(
    hexes: dict[tuple[int, int], dict],
    party: tuple[int, int] | None,
    town: str,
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

    # Always draw town at (0,0)
    cells = [Hex(TOWN_HEX, fill="--sp-town", badge="T", label=town, is_town=True)]

    for coord in sorted(hexes):
        if coord == TOWN_HEX:
            continue
        item = hexes[coord]
        code, feature = drawn_hex(item)
        cells.append(
            Hex(
                coord,
                fill=f"--sp-terrain-{code}",
                badge=code,
                label=f"{coord[0]},{coord[1]}",
                feature=feature,
                cleared=sites.cleared(item),
            )
        )

    glyphs = _fill("map-defs.svg")
    return _fill(
        "map.svg",
        viewbox=f"{min_x:.1f} {min_y:.1f} {width:.1f} {height:.1f}",
        town=escape(town),
        style=_svg_style(),
        defs=glyphs,
        hexes="\n".join(_render_hex(cell) for cell in cells),
        party="" if party is None else _render_party(*party),
    )
