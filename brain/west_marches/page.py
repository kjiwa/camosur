"""The campaign page: one self-contained HTML file built from a public snapshot."""

from dataclasses import dataclass
from html import escape

from brain.west_marches import assets, mapsvg, sites
from brain.west_marches.emblems import emblem
from brain.west_marches.hexmap import TERRAIN, TERRAIN_NAMES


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
class Place:
    name: str
    terrain: str
    feature: str | None
    cleared: bool
    party: bool


@dataclass(frozen=True)
class Current:
    goal: str
    target: str | None
    stage: int
    where: str
    foes: tuple
    bearing: str = ""
    xp: int = 0
    cp: int = 0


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
    hexes: tuple
    current: Current | None
    party: tuple
    results: tuple
    results_of: int | None
    board: tuple
    past: tuple


def _fill(name: str, /, **values: object) -> str:
    return assets.template(name).substitute(values)


def _e(text: object) -> str:
    return escape(str(text))


def _code(command: str) -> str:
    return _fill("code.html", command=_e(command))


def _empty(sentence: str) -> str:
    return _fill("empty.html", sentence=_e(sentence))


def _stat(label: str, value: str, wide: bool = False) -> str:
    name = "stat-wide.html" if wide else "stat.html"
    return _fill(name, label=_e(label), value=value)


def _stats(*items: str) -> str:
    return _fill("stats.html", items="".join(items))


def _entry(item: str) -> str:
    return _fill("entry.html", item=item)


def _entries(items: list[str]) -> str:
    return _fill("entries.html", rows="".join(_entry(item) for item in items))


def _card(title: str, body: str, classes: str = "") -> str:
    return _fill(
        "card.html",
        classes=classes,
        slug=_e(_slug(title)),
        title=_e(title),
        body=body,
    )


def _slug(title: str) -> str:
    return "card-" + title.lower().replace(" ", "-")


def _hp(hp: int, hp_max: int) -> str:
    return _stat("HP", _e(f"{hp} of {hp_max}"))


def _meter(hp: int, hp_max: int) -> str:
    text = _e(f"HP {hp} of {hp_max}")
    return _fill("meter.html", hp=hp, hp_max=hp_max, text=text)


def _foe(foe: Foe) -> str:
    stats = _stats(
        _stat("Type", _e(foe.type)), _stat("AC", str(foe.ac)), _hp(foe.hp, foe.hp_max)
    )
    return _fill(
        "foe.html",
        emblem=emblem(foe.type),
        name=_e(foe.name),
        code=_code(foe.id),
        stats=stats,
        meter=_meter(foe.hp, foe.hp_max),
    )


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
    return _fill(
        "member.html",
        name=_e(member.name),
        stats=stats,
        meter=_meter(member.hp, member.hp_max),
        gear=_stats(_stat("Gear", _gear(member.gear), wide=True)),
    )


def _foes(foes: tuple) -> str:
    body = _entries([_foe(f) for f in foes]) if foes else _empty("No foes stand here.")
    return _fill("foes.html", body=body)


def _current(current: Current | None) -> str:
    if current is None:
        return _card("Current expedition", _empty("No expedition is under way."))
    target = (
        _stat(
            "Target",
            f"{_e(current.target)}, stage {current.stage} of {len(sites.KINDS)}",
            wide=True,
        )
        + _stat("Target lies", _e(current.bearing))
        + _stat("Bounty", f"{current.xp} xp and {current.cp} cp")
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
    return _card("Party", _fill("party.html", caption=_e(caption), body=body))


def _result(line: str) -> str:
    return _fill("result.html", line=_e(line))


def _results(results: tuple, expedition: int | None) -> str:
    if not results:
        return _card("Recent results", _empty("No results yet."))
    rows = "".join(_result(line) for line in results)
    body = _fill("results.html", expedition=_e(expedition), rows=rows)
    return _card("Recent results", body)


def _offer(n: int, offer: Offer) -> str:
    stats = _stats(
        _stat("Where", _e(offer.bearing)),
        _stat("Bounty", f"{offer.xp} xp and {offer.cp} cp"),
        _stat("To take it", _code(f"!dnd expedition accept {n}"), wide=True),
    )
    return _fill("offer.html", site=_e(offer.site), stats=stats)


def _board(board: tuple) -> str:
    if not board:
        return _card("Board", _empty("Nothing is on the board."))
    return _card("Board", _entries([_offer(n, o) for n, o in enumerate(board, 1)]))


def _past_one(past: Past) -> str:
    stats = _stats(
        _stat("Goal", _e(past.goal), wide=True),
        _stat("Started", _e(past.started)),
        _stat("Returned", _e(past.returned)),
        _stat("Outcome", _e(past.outcome), wide=True),
    )
    return _fill("past-one.html", number=past.number, stats=stats)


def _past(past: tuple) -> str:
    if not past:
        return _card("Recent expeditions", _empty("No expeditions have returned yet."))
    return _card("Recent expeditions", _entries([_past_one(p) for p in past]))


def _legend_item(swatch: str, name: str) -> str:
    return _fill("legend-item.html", swatch=swatch, name=_e(name))


def _swatch(token: str, text: str) -> str:
    return _fill("swatch.html", token=token, text=_e(text))


def _party_swatch() -> str:
    return _fill("swatch-party.html")


def _mark_swatch(cleared: bool) -> str:
    return _fill("swatch-site.html", mark=mapsvg.site_mark_id(cleared))


def _legend() -> str:
    items = [
        _legend_item(_swatch(f"--sp-terrain-{c}", c), TERRAIN_NAMES[c]) for c in TERRAIN
    ]
    items += [
        _legend_item(_swatch("--sp-town", "T"), "town"),
        _legend_item(_party_swatch(), "party"),
        _legend_item(_mark_swatch(True), "site cleared"),
        _legend_item(_mark_swatch(False), "site not cleared"),
    ]
    return _fill("legend.html", items="".join(items))


def _hex_row(place: Place) -> str:
    facts = [place.terrain]
    if place.feature:
        state = "cleared" if place.cleared else "not cleared"
        facts.append(f"{place.feature} site {state}")
    if place.party:
        facts.append("party here")
    return _fill("hex-row.html", name=_e(place.name), facts=_e(", ".join(facts)))


def _hex_list(places: tuple) -> str:
    return _fill("hex-list.html", rows="".join(_hex_row(p) for p in places))


def _map(snapshot: Snapshot) -> str:
    body = _fill(
        "map.html",
        svg=snapshot.map_svg,
        legend=_legend(),
        hexes=_hex_list(snapshot.hexes),
    )
    return _card("Map", body, "card-wide")


def _head(snapshot: Snapshot) -> str:
    return _fill(
        "head.html",
        campaign=_e(snapshot.campaign),
        town=_e(snapshot.town),
        explored=snapshot.explored,
        noun="hex" if snapshot.explored == 1 else "hexes",
        status=_code("!dnd status"),
        board=_code("!dnd board"),
    )


def render_page(snapshot: Snapshot) -> str:
    """The snapshot as an HTML5 page with its CSS and JS inlined."""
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
    theme_light, theme_dark = assets.palette()["surface"]
    page = _fill(
        "page.html",
        theme_light=theme_light,
        theme_dark=theme_dark,
        title=_e(f"{snapshot.campaign}: {snapshot.town}"),
        style=assets.text("tokens.css") + assets.text("page.css"),
        sprite=assets.text("emblems.svg"),
        head=_head(snapshot),
        cards=cards,
        script=assets.text("page.js"),
    )
    return f"{page}\n"
