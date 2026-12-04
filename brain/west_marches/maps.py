"""Change-driven campaign map publishing."""

import hashlib
import json

from brain.app import App, ignore
from brain.west_marches import gm, hexmap, mapsvg
from brain.west_marches.store import campaign_store


def _fingerprint(
    town: str,
    party: tuple[int, int] | None,
    hexes: dict[tuple[int, int], dict],
    style: str,
    tile_hashes: dict[str, str],
) -> str:
    """Hash only public map state (never seed, notes, or player identities)."""
    payload = {
        "town": town,
        "party": list(party) if party is not None else None,
        "hexes": [
            [q, r, info.get("terrain", ""), info.get("feature") or ""]
            for (q, r), info in sorted(hexes.items())
        ],
        "style": style,
        "tiles": sorted(tile_hashes.items()),
    }
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def _party_line(
    hexes: dict[tuple[int, int], dict], party: tuple[int, int] | None, town: str
) -> str:
    if party is None or party == hexmap.TOWN_HEX:
        return f"At {town} (0,0)"
    info = hexes.get(party)
    terrain = (
        hexmap.TERRAIN_NAMES.get(info["terrain"], "wilderness")
        if info
        else "wilderness"
    )
    feat = f" ({info['feature']})" if info and info.get("feature") else ""
    return f"Party at {party[0]},{party[1]}: {terrain}{feat}, ring {hexmap.distance(party)}"


def publish_all(app: App, published: dict[str, str]) -> None:
    """Render and publish any open campaign whose public map state changed."""
    cfg = getattr(app.config, "map", None)
    if cfg is None or getattr(app, "publish_map", ignore) is ignore:
        return
    gs = campaign_store(app.store)
    for campaign, meta in sorted(gs.campaigns().items()):
        if meta.get("closed"):
            continue
        network = (
            str(meta.get("channel", "")).split("#", 1)[0] or app.config.default_network
        )
        key = f"{network}/{campaign}"
        town = str(meta.get("town") or "town")
        hexes = gs.hexes(campaign)
        exp = gm.active(app.store, campaign)
        party = exp.hex if exp is not None else None

        tile_hrefs: dict[str, str] = {}
        tile_files: dict[str, tuple[bytes, str]] = {}
        tile_hashes: dict[str, str] = {}
        if cfg.style == "generated":
            from brain.west_marches import tiles

            tile_hrefs, tile_files, tile_hashes = tiles.ensure_tiles(
                app, campaign, town
            )

        digest = _fingerprint(town, party, hexes, cfg.style, tile_hashes)
        if published.get(key) == digest:
            continue

        svg = mapsvg.render(hexes, party, town, tiles=tile_hrefs or None)
        html = mapsvg.render_page(
            svg,
            campaign=campaign,
            town=town,
            explored=len(hexes),
            party_line=_party_line(hexes, party, town),
        )
        files: dict[str, tuple[bytes, str]] = {
            "map.svg": (svg.encode("utf-8"), "image/svg+xml; charset=utf-8"),
            "map.html": (html.encode("utf-8"), "text/html; charset=utf-8"),
            **tile_files,
        }
        app.publish_map(key, files)
        published[key] = digest
