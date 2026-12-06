"""Pure SVG hex map renderer (stdlib only)."""

from math import cos, radians, sin, sqrt
from xml.sax.saxutils import escape

from brain.west_marches import sites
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


def site_mark(cleared: bool, cx: float, cy: float) -> str:
    """A check for a cleared site, an open ring for one still to clear."""
    if cleared:
        return (
            f'<polyline points="{cx - 3.5:.1f},{cy + 0.5:.1f} {cx - 1:.1f},{cy + 3.2:.1f} '
            f'{cx + 3.5:.1f},{cy - 3:.1f}" fill="none" stroke="var(--map-badge-ink)" '
            f'stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    return (
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="3" fill="none" '
        f'stroke="var(--map-badge-ink)" stroke-width="1.5"/>'
    )


def _plains_glyph(cx: float, cy: float) -> str:
    return (
        f'<path d="M{cx - 14:.1f},{cy + 2:.1f} q7,-4 14,0 t14,0" '
        f'fill="none" stroke="currentColor" stroke-width="1.4" opacity="0.45"/>'
    )


def _forest_glyph(cx: float, cy: float) -> str:
    return (
        f'<polygon points="{cx:.1f},{cy - 13:.1f} {cx - 9:.1f},{cy + 3:.1f} {cx + 9:.1f},{cy + 3:.1f}" '
        f'fill="currentColor" opacity="0.22"/>'
    )


def _hills_glyph(cx: float, cy: float) -> str:
    return (
        f'<path d="M{cx - 16:.1f},{cy + 4:.1f} Q{cx - 5:.1f},{cy - 9:.1f} {cx + 4:.1f},{cy + 4:.1f} '
        f'M{cx - 2:.1f},{cy + 4:.1f} Q{cx + 8:.1f},{cy - 6:.1f} {cx + 16:.1f},{cy + 4:.1f}" '
        f'fill="none" stroke="currentColor" stroke-width="1.6" opacity="0.4"/>'
    )


def _mountains_glyph(cx: float, cy: float) -> str:
    return (
        f'<polyline points="{cx - 16:.1f},{cy + 5:.1f} {cx - 5:.1f},{cy - 12:.1f} '
        f'{cx + 3:.1f},{cy + 1:.1f} {cx + 10:.1f},{cy - 8:.1f} {cx + 17:.1f},{cy + 5:.1f}" '
        f'fill="none" stroke="currentColor" stroke-width="1.8" opacity="0.45"/>'
    )


def _swamp_glyph(cx: float, cy: float) -> str:
    return (
        f'<path d="M{cx - 14:.1f},{cy - 2:.1f} h28 M{cx - 10:.1f},{cy + 4:.1f} h20" '
        f'fill="none" stroke="currentColor" stroke-width="1.5" stroke-dasharray="4 3" opacity="0.45"/>'
    )


def _wastes_glyph(cx: float, cy: float) -> str:
    return (
        f'<path d="M{cx - 10:.1f},{cy - 6:.1f} l20,12 M{cx + 10:.1f},{cy - 6:.1f} l-20,12" '
        f'fill="none" stroke="currentColor" stroke-width="1.4" opacity="0.38"/>'
    )


_TERRAIN_GLYPHS = {
    "P": _plains_glyph,
    "F": _forest_glyph,
    "H": _hills_glyph,
    "M": _mountains_glyph,
    "S": _swamp_glyph,
    "W": _wastes_glyph,
}


def _terrain_glyph(code: str, cx: float, cy: float) -> str:
    """Subtle vector glyph inside a plain hex so terrain is readable beyond color."""
    glyph = _TERRAIN_GLYPHS.get(code)
    return glyph(cx, cy) if glyph else ""


def _render_hex(
    idx: int,
    q: int,
    r: int,
    *,
    fill_var: str,
    badge: str,
    label: str,
    feature: str | None = None,
    cleared: bool = False,
    tile_href: str | None = None,
    is_town: bool = False,
) -> tuple[list[str], list[str]]:
    cx, cy = _hex_center(q, r)
    pts = _hex_points(cx, cy)
    pts_s = _points_attr(pts)
    defs: list[str] = []
    parts: list[str] = [f'<g class="hex" data-coord="{q},{r}">']
    parts.append(
        f'<polygon points="{pts_s}" fill="var({fill_var})" '
        f'stroke="var(--map-hex-stroke)" stroke-width="1.6"/>'
    )
    if tile_href:
        clip_id = f"hex-clip-{idx}"
        defs.append(f'<clipPath id="{clip_id}"><polygon points="{pts_s}"/></clipPath>')
        half_w = sqrt(3) / 2.0 * HEX_RADIUS
        parts.append(
            f'<image href="{escape(tile_href)}" '
            f'x="{cx - half_w:.1f}" y="{cy - HEX_RADIUS:.1f}" '
            f'width="{half_w * 2:.1f}" height="{HEX_RADIUS * 2:.1f}" '
            f'clip-path="url(#{clip_id})" preserveAspectRatio="xMidYMid slice"/>'
        )
        parts.append(
            f'<polygon points="{pts_s}" fill="none" '
            f'stroke="var(--map-hex-stroke)" stroke-width="1.6"/>'
        )
    elif is_town:
        parts.append(
            f'<rect x="{cx - 9:.1f}" y="{cy - 12:.1f}" width="18" height="14" rx="2" '
            f'fill="var(--map-badge-bg)" stroke="var(--map-hex-stroke)" stroke-width="1.4"/>'
        )
        parts.append(
            f'<polygon points="{cx - 11:.1f},{cy - 12:.1f} {cx:.1f},{cy - 21:.1f} {cx + 11:.1f},{cy - 12:.1f}" '
            f'fill="var(--map-accent)" stroke="var(--map-hex-stroke)" stroke-width="1.2"/>'
        )
    else:
        parts.append(_terrain_glyph(badge, cx, cy))

    # Top terrain/town badge
    badge_y = cy + BADGE_DY
    parts.append(
        f'<circle cx="{cx:.1f}" cy="{badge_y:.1f}" r="{BADGE_R}" '
        f'fill="var(--map-badge-bg)" stroke="var(--map-hex-stroke)" stroke-width="1.2"/>'
    )
    parts.append(
        f'<text x="{cx:.1f}" y="{badge_y + 3.8:.1f}" text-anchor="middle" '
        f'font-size="11" font-weight="700" fill="var(--map-badge-ink)">{escape(badge)}</text>'
    )

    # Feature tag: the site kind, marked cleared or not
    if feature:
        parts.append(
            f'<rect x="{cx - 26:.1f}" y="{cy + TAG_DY:.1f}" width="52" height="14" rx="4" '
            f'fill="var(--map-badge-bg)" stroke="var(--map-hex-stroke)" stroke-width="1"/>'
        )
        parts.append(site_mark(cleared, cx - 19, cy + 9))
        parts.append(
            f'<text x="{cx + 6:.1f}" y="{cy + 12.2:.1f}" text-anchor="middle" '
            f'font-size="9.5" font-weight="600" fill="var(--map-badge-ink)">{escape(feature)}</text>'
        )

    # Bottom label (town name or axial coords)
    label_y = cy + HEX_RADIUS * 0.68
    parts.append(
        f'<rect x="{cx - 26:.1f}" y="{label_y - 9.5:.1f}" width="52" height="13" rx="3" '
        f'fill="var(--map-badge-bg)" opacity="0.92"/>'
    )
    parts.append(
        f'<text x="{cx:.1f}" y="{label_y:.1f}" text-anchor="middle" '
        f'font-size="9.5" font-weight="600" fill="var(--map-badge-ink)">{escape(label)}</text>'
    )
    parts.append("</g>")
    return defs, parts


def _render_party(q: int, r: int) -> str:
    cx, cy = _hex_center(q, r)
    py = cy + PARTY_DY
    return (
        f'<g class="party-marker" aria-label="Party location">'
        f'<circle cx="{cx:.1f}" cy="{py:.1f}" r="{PARTY_R}" '
        f'fill="var(--map-party-bg)" stroke="var(--map-party-ink)" '
        f'stroke-width="{PARTY_STROKE}"/>'
        f'<text x="{cx:.1f}" y="{py + 3.5:.1f}" text-anchor="middle" '
        f'font-size="10" font-weight="800" fill="var(--map-party-ink)">P*</text>'
        f"</g>"
    )


def _svg_style() -> str:
    def _vars(p: dict[str, str]) -> str:
        items = [
            f"--map-surface:{p['surface']}",
            f"--map-card:{p['card']}",
            f"--map-ink:{p['ink']}",
            f"--map-muted:{p['muted']}",
            f"--map-hex-stroke:{p['hex_stroke']}",
            f"--map-badge-bg:{p['badge_bg']}",
            f"--map-badge-ink:{p['badge_ink']}",
            f"--map-party-bg:{p['party_bg']}",
            f"--map-party-ink:{p['party_ink']}",
            f"--map-accent:{p['accent']}",
            f"--map-town:{p['town']}",
        ] + [f"--map-t-{code}:{p[code]}" for code in TERRAIN]
        return ";".join(items)

    return (
        "<style>"
        f":root{{{_vars(LIGHT_PALETTE)}}}"
        f"@media (prefers-color-scheme:dark){{:root:not([data-theme=light]){{{_vars(DARK_PALETTE)}}}}}"
        f":root[data-theme=dark]{{{_vars(DARK_PALETTE)}}}"
        "svg.hexmap{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--map-ink)}"
        "</style>"
    )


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

    defs: list[str] = []
    body: list[str] = []
    tile_map = tiles or {}

    # Always draw town at (0,0)
    t_defs, t_parts = _render_hex(
        0,
        TOWN_HEX[0],
        TOWN_HEX[1],
        fill_var="--map-town",
        badge="T",
        label=town[:10],
        tile_href=tile_map.get("town"),
        is_town=True,
    )
    defs.extend(t_defs)
    body.extend(t_parts)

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
        h_defs, h_parts = _render_hex(
            idx,
            coord[0],
            coord[1],
            fill_var=f"--map-t-{code}",
            badge=code,
            label=f"{coord[0]},{coord[1]}",
            feature=feature,
            cleared=sites.cleared(item),
            tile_href=tile_map.get(code),
        )
        defs.extend(h_defs)
        body.extend(h_parts)

    if party is not None:
        body.append(_render_party(party[0], party[1]))

    defs_xml = f"<defs>{''.join(defs)}</defs>" if defs else ""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" class="hexmap" '
        f'viewBox="{min_x:.1f} {min_y:.1f} {width:.1f} {height:.1f}" '
        f'role="img" aria-label="Hex map of {escape(town)}">'
        f"{_svg_style()}{defs_xml}{''.join(body)}</svg>"
    )
