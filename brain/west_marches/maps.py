"""Change-driven campaign map publishing."""

import hashlib
import json
from dataclasses import asdict
from datetime import datetime

from brain.app import App, ignore
from brain.config import Config
from brain.store import Store
from brain.west_marches import (
    expedition,
    gm,
    hexmap,
    mapsvg,
    page,
    sites,
    table,
    tools,
    town,
)
from brain.west_marches.characters import ALIVE, Character
from brain.west_marches.expedition import DONE, Expedition
from brain.west_marches.store import CampaignStore, campaign_store
from brain.west_marches.table import srd

RESULTS_SHOWN = 10
PAST_SHOWN = 5
FREE_GOAL = "An expedition without a contract"


def _fingerprint(
    snapshot: page.Snapshot, style: str, tile_hashes: dict[str, str]
) -> str:
    """Hash what the page shows (the snapshot holds no seed, notes or handles)."""
    payload = {
        "page": asdict(snapshot),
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


def hex_rows(
    hexes: dict[tuple[int, int], dict], party: tuple[int, int] | None, town_name: str
) -> tuple:
    """The places the map draws, as the page lists them: town, then explored hexes."""
    in_town = party == hexmap.TOWN_HEX
    rows = [page.Place(town_name, "town", None, False, in_town)]
    for coord in sorted(hexes):
        if coord == hexmap.TOWN_HEX:
            continue
        item = hexes[coord]
        code, feature = mapsvg.drawn_hex(item)
        rows.append(
            page.Place(
                f"{coord[0]},{coord[1]}",
                hexmap.TERRAIN_NAMES[code],
                feature,
                sites.cleared(item),
                coord == party,
            )
        )
    return tuple(rows)


def _foe(foe: dict) -> page.Foe:
    monster = srd().monsters[foe["name"]]
    return page.Foe(
        foe["id"], foe["name"], monster["type"], foe["hp"], foe["hp_max"], monster["ac"]
    )


def _member(item: dict, hirer_name: str = "") -> page.Member:
    pc = Character.from_item(item)
    return page.Member(
        pc.name,
        pc.race,
        pc.class_,
        pc.level,
        pc.status,
        pc.hp,
        pc.hp_max,
        pc.ac,
        pc.xp,
        pc.money,
        tuple(pc.gear.items()),
        hirer_name,
    )


def _goal(exp: Expedition, seed: int) -> str:
    """The goal as the page words it: a goal typed by a player can name anyone."""
    if exp.target is None:
        return FREE_GOAL
    return town.contract_goal(sites.site(seed, *exp.target).name)


def _current(exp: Expedition, hexes: dict, seed: int, town_name: str) -> page.Current:
    target, stage, bearing, paid = None, 0, "", town.Bounty(0, 0)
    if exp.target is not None:
        target = sites.site(seed, *exp.target).name
        stage = hexes.get(exp.target, {}).get("stage", 0)
        bearing = hexmap.bearing(exp.target, exp.hex)
        paid = town.bounty(srd(), exp.target)
    return page.Current(
        _goal(exp, seed),
        target,
        stage,
        _party_line(hexes, exp.hex, town_name),
        tuple(_foe(f) for f in exp.foes),
        bearing,
        paid.xp,
        paid.cp,
    )


def _party(gs: CampaignStore, campaign: str, exp: Expedition | None) -> tuple:
    pcs = gs.campaign_pcs(campaign)
    handles = exp.party if exp is not None else sorted(pcs)
    members = [_member(pcs[h]) for h in handles if h in pcs]
    if exp is None:
        return tuple(m for m in members if m.status == ALIVE)
    return (
        *members,
        *(_member(c.item(), pcs[c.hirer]["name"]) for c in expedition.hired(exp)),
    )


def _results(exp: Expedition | None) -> tuple:
    """The newest results of the expedition under way, else of the last one home."""
    if exp is None:
        return ()
    lines = [line for line in exp.log if not line.startswith(tools.NOTED)]
    return tuple(reversed(lines[-RESULTS_SHOWN:]))


def _board(store: Store, campaign: str) -> tuple:
    offers = []
    for contract in table.contracts(store, campaign):
        paid = town.bounty(srd(), contract.hex)
        offers.append(page.Offer(contract.site, contract.bearing, paid.xp, paid.cp))
    return tuple(offers)


def _day(stamp: float, config: Config) -> str:
    return datetime.fromtimestamp(stamp, config.zone).strftime("%Y-%m-%d")


def _past_one(exp: Expedition, seed: int, config: Config) -> page.Past:
    return page.Past(
        int(exp.id),
        _goal(exp, seed),
        _day(exp.started, config),
        _day(exp.ended, config),
        expedition.outcome(srd(), exp),
    )


def _returned(gs: CampaignStore, campaign: str) -> list[Expedition]:
    """The expeditions that set out and came home, newest first."""
    home = (
        e
        for e in gs.expeditions(campaign).values()
        if e.status == DONE and e.started is not None
    )
    return sorted(home, key=lambda e: int(e.id), reverse=True)


def snapshot(
    store: Store, config: Config, campaign: str, meta: dict, tiles: dict | None
) -> page.Snapshot:
    """The public state of one campaign: what its page shows."""
    gs = campaign_store(store)
    hexes = gs.hexes(campaign)
    exp = gm.active(store, campaign)
    town_name = str(meta.get("town") or "town")
    seed = meta["seed"]
    returned = _returned(gs, campaign)
    reported = exp or next(iter(returned), None)
    results = _results(reported)
    party_hex = exp.hex if exp else None
    return page.Snapshot(
        campaign,
        town_name,
        len(hexes),
        mapsvg.render(hexes, party_hex, town_name, tiles=tiles),
        hex_rows(hexes, party_hex, town_name),
        _current(exp, hexes, seed, town_name) if exp else None,
        _party(gs, campaign, exp),
        results,
        int(reported.id) if results else None,
        _board(store, campaign),
        tuple(_past_one(e, seed, config) for e in returned[:PAST_SHOWN]),
    )


def publish_all(app: App, published: dict[str, str]) -> None:
    """Render and publish any open campaign whose public page changed."""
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

        tile_hrefs: dict[str, str] = {}
        tile_files: dict[str, tuple[bytes, str]] = {}
        tile_hashes: dict[str, str] = {}
        if cfg.style == "generated":
            from brain.west_marches import tiles

            tile_hrefs, tile_files, tile_hashes = tiles.ensure_tiles(
                app, campaign, str(meta.get("town") or "town")
            )

        shown = snapshot(app.store, app.config, campaign, meta, tile_hrefs or None)
        digest = _fingerprint(shown, cfg.style, tile_hashes)
        if published.get(key) == digest:
            continue

        html = page.render_page(shown)
        files: dict[str, tuple[bytes, str]] = {
            "map.svg": (shown.map_svg.encode("utf-8"), "image/svg+xml; charset=utf-8"),
            "map.html": (html.encode("utf-8"), "text/html; charset=utf-8"),
            **tile_files,
        }
        app.publish_map(key, files)
        published[key] = digest
