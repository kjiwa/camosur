"""The campaign page: one self-contained HTML file built from a public snapshot."""

from dataclasses import dataclass
from functools import cache
from html import escape
from pathlib import Path

from brain.west_marches import mapsvg, sites
from brain.west_marches.emblems import emblem
from brain.west_marches.hexmap import TERRAIN, TERRAIN_NAMES

ASSETS = Path(__file__).parent


@dataclass(frozen=True)
class Foe:
    id: str
    name: str
    type: str
    hp: int
    hp_max: int
    ac: int


@dataclass(frozen=True)
class Member:
    name: str
    race: str
    class_: str
    level: int
    status: str
    hp: int
    hp_max: int
    ac: int
    xp: int
    money: int
    gear: tuple


@dataclass(frozen=True)
class Current:
    goal: str
    target: str | None
    stage: int
    where: str
    foes: tuple


@dataclass(frozen=True)
class Offer:
    site: str
    bearing: str
    xp: int
    cp: int


@dataclass(frozen=True)
class Past:
    number: int
    goal: str
    started: str
    returned: str
    outcome: str


@dataclass(frozen=True)
class Snapshot:
    """Everything the page shows and nothing else. The only text a player wrote is a
    character's name: never a handle, and never a goal typed in the channel."""

    campaign: str
    town: str
    explored: int
    map_svg: str
    current: Current | None
    party: tuple
    results: tuple
    results_of: int | None
    board: tuple
    past: tuple


@cache
def _asset(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


def _e(text: object) -> str:
    return escape(str(text))


def _code(command: str) -> str:
    return f"<code>{_e(command)}</code>"


def _empty(sentence: str) -> str:
    return f'<p class="empty">{_e(sentence)}</p>'


def _stat(label: str, value: str, wide: bool = False) -> str:
    wide_class = ' class="wide"' if wide else ""
    return f"<div{wide_class}><dt>{_e(label)}</dt><dd>{value}</dd></div>"


def _stats(*items: str) -> str:
    return f'<dl class="stats">{"".join(items)}</dl>'


def _entries(items: list[str]) -> str:
    rows = "".join(f'<li class="entry">{item}</li>' for item in items)
    return f'<ul class="entries">{rows}</ul>'


def _card(title: str, body: str, classes: str = "") -> str:
    return (
        f'<section class="card {classes}" aria-labelledby="{_e(_slug(title))}">'
        f'<h2 id="{_e(_slug(title))}">{_e(title)}</h2>{body}</section>'
    )


def _slug(title: str) -> str:
    return "card-" + title.lower().replace(" ", "-")


def _hp(hp: int, hp_max: int) -> str:
    return _stat("HP", _e(f"{hp} of {hp_max}"))


def _meter(hp: int, hp_max: int) -> str:
    text = f"HP {hp} of {hp_max}"
    return (
        f'<meter min="0" max="{hp_max}" value="{hp}" aria-label="{text}">{text}</meter>'
    )


def _foe(foe: Foe) -> str:
    head = (
        f'<div class="entry-head">{emblem(foe.type)}<h3>{_e(foe.name)}</h3>'
        f"{_code(foe.id)}</div>"
    )
    stats = _stats(
        _stat("Type", _e(foe.type)), _stat("AC", str(foe.ac)), _hp(foe.hp, foe.hp_max)
    )
    return head + stats + _meter(foe.hp, foe.hp_max)


def _gear(gear: tuple) -> str:
    if not gear:
        return "nothing"
    return ", ".join(_e(item if qty == 1 else f"{item} x{qty}") for item, qty in gear)


def _member(member: Member) -> str:
    status = "" if member.status == "alive" else _stat("Status", _e(member.status))
    stats = _stats(
        _stat("Race", _e(member.race)),
        _stat("Class", _e(member.class_)),
        _stat("Level", str(member.level)),
        status,
        _stat("AC", str(member.ac)),
        _stat("XP", str(member.xp)),
        _stat("Coin", f"{member.money} cp"),
        _hp(member.hp, member.hp_max),
    )
    gear = _stats(_stat("Gear", _gear(member.gear), wide=True))
    return f"<h3>{_e(member.name)}</h3>{stats}{_meter(member.hp, member.hp_max)}{gear}"


def _foes(foes: tuple) -> str:
    body = _entries([_foe(f) for f in foes]) if foes else _empty("No foes stand here.")
    return f'<h3 class="subhead">Foes</h3>{body}'


def _current(current: Current | None) -> str:
    if current is None:
        return _card("Current expedition", _empty("No expedition is under way."))
    target = (
        _stat(
            "Target",
            f"{_e(current.target)}, stage {current.stage} of {len(sites.KINDS)}",
            wide=True,
        )
        if current.target
        else ""
    )
    facts = _stats(
        _stat("Goal", _e(current.goal), wide=True),
        target,
        _stat("Where", _e(current.where), wide=True),
    )
    return _card("Current expedition", facts + _foes(current.foes))


def _party(party: tuple, afield: bool) -> str:
    if not party:
        return _card("Party", _empty("No characters yet."))
    caption = "On the expedition." if afield else "Living characters in town."
    body = _entries([_member(m) for m in party])
    return _card("Party", f'<p class="caption">{caption}</p>{body}')


def _results(results: tuple, expedition: int | None) -> str:
    if not results:
        return _card("Recent results", _empty("No results yet."))
    caption = f'<p class="caption">From expedition {expedition}.</p>'
    rows = "".join(f"<li>{_e(line)}</li>" for line in results)
    return _card("Recent results", f'{caption}<ul class="results">{rows}</ul>')


def _offer(n: int, offer: Offer) -> str:
    return f"<h3>{_e(offer.site)}</h3>" + _stats(
        _stat("Where", _e(offer.bearing)),
        _stat("Bounty", f"{offer.xp} xp and {offer.cp} cp"),
        _stat("To take it", _code(f"!dnd expedition accept {n}"), wide=True),
    )


def _board(board: tuple) -> str:
    if not board:
        return _card("Board", _empty("Nothing is on the board."))
    return _card("Board", _entries([_offer(n, o) for n, o in enumerate(board, 1)]))


def _past_one(past: Past) -> str:
    return f"<h3>Expedition {past.number}</h3>" + _stats(
        _stat("Goal", _e(past.goal), wide=True),
        _stat("Started", _e(past.started)),
        _stat("Returned", _e(past.returned)),
        _stat("Outcome", _e(past.outcome), wide=True),
    )


def _past(past: tuple) -> str:
    if not past:
        return _card("Recent expeditions", _empty("No expeditions have returned yet."))
    return _card("Recent expeditions", _entries([_past_one(p) for p in past]))


def _legend_item(swatch: str, name: str) -> str:
    return f'<div class="legend-item">{swatch}<span>{_e(name)}</span></div>'


def _swatch(token: str, text: str) -> str:
    return f'<span class="swatch" style="background:var({token})">{text}</span>'


def _mark_swatch(cleared: bool) -> str:
    mark = mapsvg.site_mark(cleared, 10, 10)
    return f'<span class="swatch swatch-site"><svg viewBox="0 0 20 20" aria-hidden="true">{mark}</svg></span>'


def _legend() -> str:
    items = [
        _legend_item(_swatch(f"--map-t-{c}", c), TERRAIN_NAMES[c]) for c in TERRAIN
    ]
    items += [
        _legend_item(_swatch("--map-town", "T"), "town"),
        _legend_item('<span class="swatch swatch-party">P*</span>', "party"),
        _legend_item(_mark_swatch(True), "site cleared"),
        _legend_item(_mark_swatch(False), "site not cleared"),
    ]
    return f'<div class="legend">{"".join(items)}</div>'


def _map(snapshot: Snapshot) -> str:
    return _card(
        "Map", f'<div class="map">{snapshot.map_svg}</div>{_legend()}', "card-wide"
    )


def _head(snapshot: Snapshot) -> str:
    noun = "hex" if snapshot.explored == 1 else "hexes"
    howto = (
        f"How to play: type {_code('!dnd status')} to see where you stand and "
        f"{_code('!dnd board')} to see the contracts."
    )
    return (
        f'<header><div class="heading"><h1>{_e(snapshot.campaign)}: {_e(snapshot.town)}</h1>'
        f'<p class="meta">{snapshot.explored} {noun} explored</p>'
        f'<p class="howto">{howto}</p></div>'
        '<button type="button" class="theme-toggle" id="theme-toggle">Theme: auto</button>'
        "</header>"
    )


def render_page(snapshot: Snapshot) -> str:
    """The snapshot as an HTML5 page with its CSS and JS inlined."""
    title = _e(f"{snapshot.campaign}: {snapshot.town}")
    cards = "".join(
        (
            _map(snapshot),
            _current(snapshot.current),
            _party(snapshot.party, snapshot.current is not None),
            _results(snapshot.results, snapshot.results_of),
            _board(snapshot.board),
            _past(snapshot.past),
        )
    )
    light, dark = mapsvg.LIGHT_PALETTE["surface"], mapsvg.DARK_PALETTE["surface"]
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="{light}" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="{dark}" media="(prefers-color-scheme: dark)">
<title>{title}</title>
<style>
{_asset("page.css")}</style>
</head>
<body>
{_head(snapshot)}
<main class="cards">{cards}</main>
<script>
{_asset("page.js")}</script>
</body>
</html>
"""
