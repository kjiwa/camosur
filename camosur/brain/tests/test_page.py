import json
import re
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from camosur.brain.testing import CONFIG
from camosur.brain.tests.west_marches_support import discover_hex, hire
from camosur.brain.web import assets as web
from camosur.brain.west_marches import (
    assets,
    campaigns,
    emblems,
    hexmap,
    maps,
    mapsvg,
    page,
    tools,
    town,
)
from camosur.brain.west_marches.characters import build
from camosur.brain.west_marches.expedition import ACTIVE, DONE, Expedition
from camosur.brain.west_marches.srd import SRD_DIR
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.table import srd

ROOT = Path(__file__).parents[3]
CAMP = "west"
SEED = 918273645
HANDLES = ("zqadahandle", "zqdaVE|handle")
NOTE = "NOTEMARK-lantern"
NAMES = ("Mira Vale", "Tomas Reed")
GOAL = "Clear the Hollow Shrine"
SECTIONS = (
    "Map",
    "Current expedition",
    "Party",
    "Recent results",
    "Board",
    "Recent expeditions",
)
EMPTY = {
    "No expedition is under way.",
    "No results yet.",
    "Nothing is on the board.",
    "No expeditions have returned yet.",
    "No characters yet.",
}
SRD = srd()


def _expedition(handles, **fields) -> Expedition:
    base = {
        "id": "0002",
        "leader": handles[0],
        "party": handles,
        "goal": GOAL,
        "status": ACTIVE,
        "hex": (1, 0),
        "started": 1_800_000_000.0,
    }
    return Expedition(**{**base, **fields})


def _world(store, handles=HANDLES, seed=SEED, note=NOTE, combat=True):
    store.put_channel("efnet", "#tavern", {"joined": True})
    gs = campaign_store(store)
    assert gs.create_campaign(CAMP, "efnet##tavern", "2026-12-01", seed, "Ashford")
    for handle, name in zip(handles, NAMES, strict=True):
        assert gs.create_pc(CAMP, handle, build(SRD, name, "Human", "Fighter").item())
    discover_hex(
        gs,
        CAMP,
        1,
        0,
        {**hexmap.hex_item(seed, 1, 0, "2026-12-01", "0001"), "notes": [note]},
    )
    done = _expedition(
        handles, id="0001", status=DONE, done=False, ended=1_800_090_000.0, xp=40
    )
    campaigns.save_expedition(gs, CAMP, done, {})
    if combat:
        target = town.board(seed, {}, set())[0].hex
        foes = (tools.spawn("Goblin", 1), tools.spawn("Wolf", 1))
        log = ("Mira Vale hits goblin-1", f"{tools.NOTED} 1,0", "goblin-1 hp 0/7")
        live = _expedition(handles, foes=foes, log=log, target=target)
        campaigns.save_expedition(gs, CAMP, live, {})
    return store


def _snapshot(store, seed=SEED) -> page.Snapshot:
    meta = campaign_store(store).campaign(CAMP)
    return maps.snapshot(store, CONFIG, CAMP, {**meta, "seed": seed})


@pytest.fixture
def combat(store):
    return _snapshot(_world(store))


@pytest.fixture
def idle(store):
    return _snapshot(_world(store, combat=False))


def _headings(html: str) -> list[str]:
    return re.findall(r"<h2 [^>]*>([^<]*)</h2>", html)


def test_combat_page_shows_every_section_in_order_without_empty_states(combat):
    html = page.render_page(combat)
    assert _headings(html) == list(SECTIONS)
    assert html.count("<h1>") == 1
    for sentence in EMPTY:
        assert sentence not in html
    for shown in (
        "goblin-1",
        "Wolf",
        "HP 7 of 7",
        "Mira Vale",
        "Hollow",
        "stage 0 of 3",
        "!dnd expedition accept 1",
        "!dnd status",
        "!dnd board",
        "Expedition 1",
        "bounty",
    ):
        assert shown.lower() in html.lower(), shown


def test_idle_page_shows_every_section_and_each_empty_state(store):
    shown = _snapshot(_world(store, combat=False))
    idle = replace(shown, board=(), past=(), results=())
    html = page.render_page(idle)
    assert _headings(html) == list(SECTIONS)
    for sentence in EMPTY - {"No characters yet."}:
        assert sentence in html
    assert "Living characters in town." in html
    assert "Mira Vale" in html


def test_a_hireling_follows_the_players_and_names_its_hirer(store):
    gs = campaign_store(_world(store))
    hire(store, gs.expedition(CAMP, "0002"), hirer=HANDLES[0])
    shown = _snapshot(store)
    assert [(m.name, m.hirer) for m in shown.party] == [
        (NAMES[0], ""),
        (NAMES[1], ""),
        ("Bram", NAMES[0]),
    ]
    html = page.render_page(shown)
    assert html.count("Hired by") == 1
    assert re.search(rf"Hired by</dt>\s*<dd[^>]*>{NAMES[0]}<", html)
    for secret in ("hire:1", *HANDLES):
        assert secret not in html, secret


def _hex_list(html: str) -> list[str]:
    block = re.search(r'<details class="hex-list">.*?</details>', html, re.S).group()
    assert "<summary>Town and explored hexes</summary>" in block
    return re.findall(r"<li>(.*?)</li>", block)


def test_hex_list_names_every_explored_hex_and_nothing_private(store):
    _world(store)
    gs = campaign_store(store)
    discover_hex(
        gs,
        CAMP,
        0,
        1,
        {**hexmap.hex_item(SEED, 0, 1, "2026-12-01", "0001"), "notes": [NOTE]},
    )
    explored = gs.hexes(CAMP)
    rows = _hex_list(page.render_page(_snapshot(store)))
    assert [row.split(": ")[0] for row in rows] == [
        "Ashford",
        *(f"{q},{r}" for q, r in sorted(explored)),
    ]
    for coord, row in zip(sorted(explored), rows[1:], strict=True):
        assert hexmap.TERRAIN_NAMES[explored[coord]["terrain"]] in row
    for secret in (*HANDLES, str(SEED), NOTE):
        assert secret not in " ".join(rows), secret


def test_hex_list_words_the_site_and_the_party_and_lists_town_once():
    hexes = {
        (1, 0): {"terrain": "F", "feature": "cave", "stage": 3},
        (0, 0): {"terrain": "P", "feature": None, "stage": 0},
        (-1, 0): {"terrain": "W", "feature": "ruins", "stage": 1},
    }
    places = maps.hex_rows(hexes, (1, 0), "Ashford <&>")
    assert _hex_list(page._hex_list(places)) == [
        "Ashford &lt;&amp;&gt;: town",
        "-1,0: wastes, ruins site not cleared",
        "1,0: forest, cave site cleared, party here",
    ]
    assert maps.hex_rows({}, (0, 0), "Ashford")[0].party
    assert not any(p.party for p in maps.hex_rows(hexes, None, "Ashford"))


def test_page_script_runs_in_head_before_the_body(combat):
    html = page.render_page(combat)
    assert html.index(assets.text("page.js")) < html.index("</head>")


def test_page_has_the_elements_its_script_updates(combat):
    html = page.render_page(combat)
    header = html[html.index("<header>") : html.index("</header>")]
    assert '<p class="meta">' in header
    assert '<main class="cards">' in html
    assert "<summary>" in html


def test_active_expedition_without_foes_says_so(combat):
    html = page.render_page(replace(combat, current=replace(combat.current, foes=())))
    assert "No foes stand here." in html


def test_no_characters_says_so(idle):
    assert "No characters yet." in page.render_page(replace(idle, party=()))


def test_hex_notes_never_enter_the_results(store):
    shown = _snapshot(_world(store))
    assert not any(line.startswith(tools.NOTED) for line in shown.results)
    assert shown.results[0] == "goblin-1 hp 0/7"


def test_results_are_the_last_ten_newest_first(store):
    _world(store, combat=False)
    log = tuple(f"line {n}" for n in range(30))
    campaigns.save_expedition(
        campaign_store(store), CAMP, _expedition(HANDLES, log=log), {}
    )
    assert _snapshot(store).results == tuple(f"line {n}" for n in range(29, 19, -1))


FREE_GOAL = "ZQGOAL rescue zqbob from the cave"


@pytest.mark.parametrize("afield", [True, False])
def test_a_goal_typed_by_a_player_never_reaches_the_page(store, afield):
    _world(store, combat=False)
    gs = campaign_store(store)
    home = _expedition(
        HANDLES, id="0001", status=DONE, ended=1_800_090_000.0, goal=FREE_GOAL
    )
    campaigns.save_expedition(gs, CAMP, home, {})
    if afield:
        campaigns.save_expedition(gs, CAMP, _expedition(HANDLES, goal=FREE_GOAL), {})
    assert "ZQGOAL" not in page.render_page(_snapshot(store))


def test_a_contract_expedition_shows_the_goal_of_its_site(store):
    shown = _snapshot(_world(store))
    site = town.board(SEED, {}, set())[0].site
    assert shown.current.goal == f"Clear the {site}"


def test_the_current_expedition_keeps_the_contracts_bearing_and_bounty(store):
    shown = _snapshot(_world(store))
    target = town.board(SEED, {}, set())[0].hex
    paid = town.bounty(SRD, target)
    assert shown.current.bearing == hexmap.bearing(target, (1, 0))
    assert (shown.current.xp, shown.current.cp) == (paid.xp, paid.cp)
    html = page.render_page(shown)
    assert f"{paid.xp} xp and {paid.cp} cp" in html.split("Current expedition")[1]


def test_a_past_expedition_is_not_credited_to_a_replacement_character(store):
    _world(store, combat=False)
    replacement = build(SRD, "Zed Newcomer", "Human", "Rogue").item()
    campaign_store(store).put_pc(CAMP, HANDLES[0], replacement)
    assert "Zed Newcomer" not in repr(_snapshot(store).past)


def test_results_in_town_are_those_of_the_last_expedition_home(store):
    _world(store, combat=False)
    home = _expedition(
        HANDLES,
        id="0001",
        status=DONE,
        ended=1_800_090_000.0,
        log=("goblin-1 hp 0/7",),
    )
    campaigns.save_expedition(campaign_store(store), CAMP, home, {})
    shown = _snapshot(store)
    assert shown.results == ("goblin-1 hp 0/7",)
    assert "From expedition 1." in page.render_page(shown)


@pytest.mark.parametrize("fixture", ["combat", "idle"])
def test_page_never_carries_handles_seed_notes_or_unexplored_hexes(
    fixture, request, store
):
    shown = request.getfixturevalue(fixture)
    html = page.render_page(shown)
    for secret in (*HANDLES, str(SEED), NOTE):
        assert secret not in html, secret
    unexplored = [
        (q, r)
        for q in range(-town.RUMOR_RADIUS, town.RUMOR_RADIUS + 1)
        for r in range(-town.RUMOR_RADIUS, town.RUMOR_RADIUS + 1)
        if hexmap.feature(SEED, q, r) and (q, r) != (1, 0)
    ]
    assert unexplored
    for q, r in unexplored:
        coordinate = rf"(?<![\d.\-]){q},{r}(?![\d.])"
        assert re.search(coordinate, html) is None, (q, r)


def test_dynamic_strings_are_escaped(store):
    _world(store)
    gs = campaign_store(store)
    evil = "<script>alert(1)</script> & co"
    item = build(SRD, evil, "Human", "Fighter").item()
    gs.put_pc(CAMP, HANDLES[0], item)
    campaigns.save_expedition(
        gs, CAMP, _expedition(HANDLES, goal=evil, log=(evil,)), {}
    )
    html = page.render_page(_snapshot(store))
    assert evil not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co" in html
    assert html.count("<script>") == 1


def test_every_monster_type_has_an_emblem():
    types = {
        m["type"] for m in json.loads((SRD_DIR / "monsters.json").read_text()).values()
    }
    assert types <= set(emblems.TYPE_EMBLEMS)
    sprite = assets.text("emblems.svg")
    symbols = re.findall(r'<symbol id="emblem-([\w-]+)"', sprite)
    assert set(emblems.TYPE_EMBLEMS.values()) == set(symbols)
    assert len(symbols) == 5
    assert "<text" not in sprite
    for monster_type in types:
        svg = emblems.emblem(monster_type)
        assert 'aria-hidden="true"' in svg
        assert f'href="#emblem-{emblems.TYPE_EMBLEMS[monster_type]}"' in svg


def test_every_foe_is_named_in_text_beside_its_emblem(combat):
    html = page.render_page(combat)
    assert html.count(assets.text("emblems.svg")) == 1
    for foe in combat.current.foes:
        assert f"<h3>{foe.name}</h3>" in html


def test_page_is_self_contained(combat):
    html = page.render_page(combat)
    assert not re.search(r"""(src|href)=["']https?:""", html)
    assert "<link" not in html
    assert web.text("base.css") in html
    assert assets.text("page.css") in html
    assert assets.text("page.js") in html
    assert "http-equiv" not in html


def test_assets_hold_no_python_templating():
    for module in (assets, web):
        for path in module.ASSETS.iterdir():
            assert "{{" not in module.text(path.name), path.name
            assert "{%" not in module.text(path.name), path.name


def test_wheel_ships_the_assets():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    shipped = data["tool"]["setuptools"]["package-data"]
    assert {
        "persona.example.toml",
        "west_marches/web/*",
        "west_marches/srd/*.json",
    } <= set(shipped["camosur.brain"])
    assert "camosur.example.toml" in shipped["camosur.runner"]


SHOWN_CHANGES = {
    "campaign": lambda s: replace(s, campaign="other"),
    "town": lambda s: replace(s, town="Elsewhere"),
    "explored": lambda s: replace(s, explored=s.explored + 1),
    "map": lambda s: replace(s, map_svg=s.map_svg + " "),
    "hexes": lambda s: replace(s, hexes=s.hexes[:-1]),
    "goal": lambda s: replace(s, current=replace(s.current, goal="new goal")),
    "target": lambda s: replace(s, current=replace(s.current, target="New Place")),
    "stage": lambda s: replace(s, current=replace(s.current, stage=2)),
    "where": lambda s: replace(s, current=replace(s.current, where="elsewhere")),
    "bearing": lambda s: replace(s, current=replace(s.current, bearing="9 hexes n")),
    "target bounty": lambda s: replace(s, current=replace(s.current, xp=1)),
    "foes": lambda s: replace(s, current=replace(s.current, foes=())),
    "foe hp": lambda s: replace(
        s,
        current=replace(
            s.current, foes=(replace(s.current.foes[0], hp=1), *s.current.foes[1:])
        ),
    ),
    "no expedition": lambda s: replace(s, current=None),
    "party hp": lambda s: replace(s, party=(replace(s.party[0], hp=1), *s.party[1:])),
    "party gear": lambda s: replace(
        s, party=(replace(s.party[0], gear=()), *s.party[1:])
    ),
    "party coin": lambda s: replace(
        s, party=(replace(s.party[0], money=1), *s.party[1:])
    ),
    "results": lambda s: replace(s, results=(*s.results, "more")),
    "board": lambda s: replace(s, board=s.board[1:]),
    "bounty": lambda s: replace(s, board=(replace(s.board[0], xp=1), *s.board[1:])),
    "past": lambda s: replace(s, past=()),
}


@pytest.mark.parametrize("name", SHOWN_CHANGES)
def test_fingerprint_changes_with_everything_the_page_shows(name, combat):
    changed = SHOWN_CHANGES[name](combat)
    assert maps._fingerprint(changed) != maps._fingerprint(combat)


def test_fingerprint_ignores_handles_and_notes(db, clock):
    from camosur.brain.store import Store

    def fingerprint(handles, note):
        shown = _snapshot(_world(Store(type(db)(), clock), handles, SEED, note))
        return maps._fingerprint(shown)

    base = fingerprint(HANDLES, NOTE)
    assert fingerprint(("bob", "grace"), NOTE) == base
    assert fingerprint(HANDLES, "another note entirely") == base


def test_fingerprint_ignores_the_seed_beyond_what_the_board_shows(store, monkeypatch):
    _world(store, combat=False)
    fixed = town.board(SEED, {}, set())
    monkeypatch.setattr(maps.town, "board", lambda *args: fixed)
    first = maps._fingerprint(_snapshot(store, 1))
    assert maps._fingerprint(_snapshot(store, 2)) == first


def _luminance(color: str) -> float:
    channels = [int(color[i : i + 2], 16) / 255.0 for i in (1, 3, 5)]
    linear = [
        c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(c1: str, c2: str) -> float:
    hi, lo = sorted((_luminance(c1), _luminance(c2)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


THEMES = {
    theme: {name: pair[index] for name, pair in web.palette().items()}
    for index, theme in enumerate(("light", "dark"))
}
TEXT = (
    ("on-surface", "surface"),
    ("on-surface", "card"),
    ("muted", "surface"),
    ("muted", "card"),
    ("on-surface", "code-bg"),
    ("badge-ink", "badge-bg"),
    ("party-ink", "party-bg"),
    *(("on-surface", f"terrain-{code}") for code in hexmap.TERRAIN),
)
NON_TEXT = (
    ("border", "surface"),
    ("border", "card"),
    ("secondary", "surface"),
    ("secondary", "card"),
    ("meter-fill", "card"),
    ("emblem", "card"),
    ("hex-stroke", "town"),
    *(("hex-stroke", f"terrain-{code}") for code in hexmap.TERRAIN),
)


@pytest.mark.parametrize("theme", THEMES)
def test_page_contrast(theme):
    tokens = THEMES[theme]
    for pairs, floor in ((TEXT, 4.5), (NON_TEXT, 3.0)):
        for fore, back in pairs:
            assert _contrast(tokens[fore], tokens[back]) >= floor, (theme, fore, back)


def test_theme_color_metas_equal_the_page_background(combat):
    html = page.render_page(combat)
    for theme, scheme in (("light", "light"), ("dark", "dark")):
        surface = THEMES[theme]["surface"]
        assert f'content="{surface}" media="(prefers-color-scheme: {scheme})"' in html


@pytest.mark.parametrize(
    "item", ({"stage": 0}, {"terrain": "X", "feature": "keep", "stage": 0})
)
def test_the_hex_list_reads_an_odd_hex_as_the_map_draws_it(item):
    svg = mapsvg.render({(1, 0): item}, None, "Ashford")
    row = maps.hex_rows({(1, 0): item}, None, "Ashford")[1]
    assert 'href="#map-terrain-P"' in svg
    assert (row.terrain, row.feature) == ("plains", None)
