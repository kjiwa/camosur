"""Pure SVG hex map renderer and self-contained HTML page wrapper (stdlib only)."""

from math import cos, radians, sin, sqrt
from xml.sax.saxutils import escape

from brain.west_marches.hexmap import FEATURES, TERRAIN, TERRAIN_NAMES, TOWN_HEX

HEX_RADIUS = 48.0
VIEWBOX_PAD = 24.0
REFRESH_SECONDS = 60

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
        sqrt(3) * (q + r / 2.0) * HEX_RADIUS,
        1.5 * r * HEX_RADIUS,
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


def _terrain_glyph(code: str, cx: float, cy: float) -> str:
    """Subtle vector glyph inside a plain hex so terrain is readable beyond color."""
    if code == "P":
        return (
            f'<path d="M{cx - 14:.1f},{cy + 2:.1f} q7,-4 14,0 t14,0" '
            f'fill="none" stroke="currentColor" stroke-width="1.4" opacity="0.45"/>'
        )
    if code == "F":
        return (
            f'<polygon points="{cx:.1f},{cy - 13:.1f} {cx - 9:.1f},{cy + 3:.1f} {cx + 9:.1f},{cy + 3:.1f}" '
            f'fill="currentColor" opacity="0.22"/>'
        )
    if code == "H":
        return (
            f'<path d="M{cx - 16:.1f},{cy + 4:.1f} Q{cx - 5:.1f},{cy - 9:.1f} {cx + 4:.1f},{cy + 4:.1f} '
            f'M{cx - 2:.1f},{cy + 4:.1f} Q{cx + 8:.1f},{cy - 6:.1f} {cx + 16:.1f},{cy + 4:.1f}" '
            f'fill="none" stroke="currentColor" stroke-width="1.6" opacity="0.4"/>'
        )
    if code == "M":
        return (
            f'<polyline points="{cx - 16:.1f},{cy + 5:.1f} {cx - 5:.1f},{cy - 12:.1f} '
            f'{cx + 3:.1f},{cy + 1:.1f} {cx + 10:.1f},{cy - 8:.1f} {cx + 17:.1f},{cy + 5:.1f}" '
            f'fill="none" stroke="currentColor" stroke-width="1.8" opacity="0.45"/>'
        )
    if code == "S":
        return (
            f'<path d="M{cx - 14:.1f},{cy - 2:.1f} h28 M{cx - 10:.1f},{cy + 4:.1f} h20" '
            f'fill="none" stroke="currentColor" stroke-width="1.5" stroke-dasharray="4 3" opacity="0.45"/>'
        )
    if code == "W":
        return (
            f'<path d="M{cx - 10:.1f},{cy - 6:.1f} l20,12 M{cx + 10:.1f},{cy - 6:.1f} l-20,12" '
            f'fill="none" stroke="currentColor" stroke-width="1.4" opacity="0.38"/>'
        )
    return ""


def _render_hex(
    idx: int,
    q: int,
    r: int,
    *,
    fill_var: str,
    badge: str,
    label: str,
    feature: str | None = None,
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
    badge_y = cy - HEX_RADIUS * 0.56
    parts.append(
        f'<circle cx="{cx:.1f}" cy="{badge_y:.1f}" r="9.5" '
        f'fill="var(--map-badge-bg)" stroke="var(--map-hex-stroke)" stroke-width="1.2"/>'
    )
    parts.append(
        f'<text x="{cx:.1f}" y="{badge_y + 3.8:.1f}" text-anchor="middle" '
        f'font-size="11" font-weight="700" fill="var(--map-badge-ink)">{escape(badge)}</text>'
    )

    # Feature tag (e.g. ruins, cave, shrine, tower, lair)
    if feature:
        parts.append(
            f'<rect x="{cx - 26:.1f}" y="{cy + 2:.1f}" width="52" height="14" rx="4" '
            f'fill="var(--map-badge-bg)" stroke="var(--map-hex-stroke)" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{cx:.1f}" y="{cy + 12.2:.1f}" text-anchor="middle" '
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
    py = cy - 6.0
    return (
        f'<g class="party-marker" aria-label="Party location">'
        f'<circle cx="{cx:.1f}" cy="{py:.1f}" r="12.5" '
        f'fill="var(--map-party-bg)" stroke="var(--map-party-ink)" stroke-width="2"/>'
        f'<text x="{cx:.1f}" y="{py + 4:.1f}" text-anchor="middle" '
        f'font-size="11" font-weight="800" fill="var(--map-party-ink)">P*</text>'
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


def _legend_items() -> str:
    terrain_items = "".join(
        f'<div class="legend-item">'
        f'<span class="swatch" style="background:var(--map-t-{code})">{code}</span>'
        f"<span>{escape(TERRAIN_NAMES[code])}</span>"
        f"</div>"
        for code in TERRAIN
    )
    town_item = (
        '<div class="legend-item">'
        '<span class="swatch" style="background:var(--map-town)">T</span>'
        "<span>town</span>"
        "</div>"
    )
    party_item = (
        '<div class="legend-item">'
        '<span class="swatch swatch-party">P*</span>'
        "<span>party</span>"
        "</div>"
    )
    return terrain_items + town_item + party_item


def render_page(
    svg: str,
    *,
    campaign: str,
    town: str,
    explored: int,
    party_line: str,
) -> str:
    """Wrap the SVG map in a responsive, light/dark-aware HTML5 page with 60 s auto-refresh."""
    noun = "hex" if explored == 1 else "hexes"
    title = escape(f"{campaign} — {town}")
    party_escaped = escape(party_line)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="{REFRESH_SECONDS}">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" id="theme-color-meta" content="{LIGHT_PALETTE["surface"]}">
<title>{title}</title>
<style>
:root {{
  --sp-surface: {LIGHT_PALETTE["surface"]};
  --sp-card: {LIGHT_PALETTE["card"]};
  --sp-on-surface: {LIGHT_PALETTE["ink"]};
  --sp-muted: {LIGHT_PALETTE["muted"]};
  --sp-border: {LIGHT_PALETTE["border"]};
  --sp-secondary: {LIGHT_PALETTE["accent"]};
  --sp-space-1: 0.25rem;
  --sp-space-2: 0.5rem;
  --sp-space-3: 0.75rem;
  --sp-space-4: 1rem;
  --sp-space-6: 2rem;
  --sp-touch-min: 44px;
  color-scheme: light dark;
}}
@media (prefers-color-scheme: dark) {{
  :root:not([data-theme=light]) {{
    --sp-surface: {DARK_PALETTE["surface"]};
    --sp-card: {DARK_PALETTE["card"]};
    --sp-on-surface: {DARK_PALETTE["ink"]};
    --sp-muted: {DARK_PALETTE["muted"]};
    --sp-border: {DARK_PALETTE["border"]};
    --sp-secondary: {DARK_PALETTE["accent"]};
  }}
}}
:root[data-theme=dark] {{
  --sp-surface: {DARK_PALETTE["surface"]};
  --sp-card: {DARK_PALETTE["card"]};
  --sp-on-surface: {DARK_PALETTE["ink"]};
  --sp-muted: {DARK_PALETTE["muted"]};
  --sp-border: {DARK_PALETTE["border"]};
  --sp-secondary: {DARK_PALETTE["accent"]};
  color-scheme: dark;
}}
:root[data-theme=light] {{
  color-scheme: light;
}}
*, *::before, *::after {{ box-sizing: border-box; }}
body {{
  margin: 0 auto;
  max-width: 64rem;
  padding: var(--sp-space-4) var(--sp-space-4) var(--sp-space-6);
  background: var(--sp-surface);
  color: var(--sp-on-surface);
  font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
  line-height: 1.5;
}}
header {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-space-3);
  margin-bottom: var(--sp-space-4);
}}
h1 {{
  margin: 0;
  font-size: 1.35rem;
  line-height: 1.25;
}}
.meta {{
  margin: var(--sp-space-1) 0 0;
  color: var(--sp-muted);
  font-size: 0.875rem;
}}
.theme-toggle {{
  min-height: var(--sp-touch-min);
  min-width: var(--sp-touch-min);
  padding: 0 var(--sp-space-3);
  border: 1px solid var(--sp-border);
  border-radius: 0.5rem;
  background: var(--sp-card);
  color: var(--sp-on-surface);
  font: inherit;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
}}
.theme-toggle:focus-visible {{
  outline: 2px solid var(--sp-secondary);
  outline-offset: 2px;
}}
.card {{
  background: var(--sp-card);
  border: 1px solid var(--sp-border);
  border-radius: 0.6rem;
  padding: var(--sp-space-4);
  margin-bottom: var(--sp-space-4);
}}
.map-wrap {{
  width: 100%;
  overflow: hidden;
}}
.map-wrap svg {{
  width: 100%;
  height: auto;
  max-height: 72vh;
  display: block;
}}
.legend-title {{
  margin: 0 0 var(--sp-space-2);
  font-size: 0.875rem;
  color: var(--sp-muted);
  text-transform: uppercase;
  letter-spacing: 0.04em;
}}
.legend-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(8.5rem, 1fr));
  gap: var(--sp-space-2);
}}
.legend-item {{
  display: flex;
  align-items: center;
  gap: var(--sp-space-2);
  font-size: 0.875rem;
}}
.swatch {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.75rem;
  height: 1.75rem;
  border-radius: 0.35rem;
  border: 1px solid var(--sp-border);
  font-size: 0.75rem;
  font-weight: 700;
  color: var(--sp-on-surface);
  flex-shrink: 0;
}}
.swatch-party {{
  background: {LIGHT_PALETTE["party_bg"]};
  color: {LIGHT_PALETTE["party_ink"]};
}}
:root[data-theme=dark] .swatch-party {{
  background: {DARK_PALETTE["party_bg"]};
  color: {DARK_PALETTE["party_ink"]};
}}
@media (prefers-color-scheme: dark) {{
  :root:not([data-theme=light]) .swatch-party {{
    background: {DARK_PALETTE["party_bg"]};
    color: {DARK_PALETTE["party_ink"]};
  }}
}}
</style>
</head>
<body>
<header>
  <div>
    <h1>{title}</h1>
    <p class="meta">{explored} {noun} explored · {party_escaped}</p>
  </div>
  <button type="button" class="theme-toggle" id="theme-toggle">Theme: auto</button>
</header>
<main>
  <section class="card map-wrap" aria-label="Explored hex map">
    {svg}
  </section>
  <section class="card" aria-label="Map legend">
    <h2 class="legend-title">Legend</h2>
    <div class="legend-grid">
      {_legend_items()}
    </div>
  </section>
</main>
<script>
(function() {{
  var root = document.documentElement;
  var btn = document.getElementById("theme-toggle");
  var meta = document.getElementById("theme-color-meta");
  var key = "camosur-map-theme";
  var darkMq = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
  function updateThemeColor(mode) {{
    var isDark = mode === "dark" || (mode !== "light" && darkMq && darkMq.matches);
    if (meta) meta.setAttribute("content", isDark ? "{DARK_PALETTE["surface"]}" : "{LIGHT_PALETTE["surface"]}");
  }}
  function apply(mode) {{
    if (mode === "light" || mode === "dark") {{
      root.dataset.theme = mode;
      btn.textContent = "Theme: " + mode;
    }} else {{
      delete root.dataset.theme;
      btn.textContent = "Theme: auto";
    }}
    updateThemeColor(mode);
  }}
  var saved = null;
  try {{ saved = localStorage.getItem(key); }} catch (e) {{}}
  apply(saved);
  if (darkMq && darkMq.addEventListener) {{
    darkMq.addEventListener("change", function() {{ updateThemeColor(root.dataset.theme || "auto"); }});
  }}
  btn.addEventListener("click", function() {{
    var cur = root.dataset.theme || "auto";
    var next = cur === "auto" ? "light" : (cur === "light" ? "dark" : "auto");
    try {{
      if (next === "auto") localStorage.removeItem(key);
      else localStorage.setItem(key, next);
    }} catch (e) {{}}
    apply(next);
  }});
}})();
</script>
</body>
</html>
"""
