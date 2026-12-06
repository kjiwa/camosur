import json
import re
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from brain.tests.commands_support import CONFIG
from brain.west_marches import (
    assets,
    emblems,
    hexmap,
    maps,
    mapsvg,
    page,
    tools,
    town,
)
from brain.west_marches.characters import build
from brain.west_marches.expedition import ACTIVE, DONE, Expedition
from brain.west_marches.srd import SRD_DIR
from brain.west_marches.store import campaign_store
from brain.west_marches.table import srd

ROOT = Path(__file__).parents[2]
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
    gs.discover_hex(
        CAMP,
        1,
        0,
        {**hexmap.hex_item(seed, 1, 0, "2026-12-01", "0001"), "notes": [note]},
    )
    done = _expedition(
        handles, id="0001", status=DONE, done=False, ended=1_800_090_000.0, xp=40
    )
    gs.save_expedition(CAMP, done, {})
    if combat:
        target = town.board(seed, {}, set())[0].hex
        foes = (tools.spawn("Goblin", 1), tools.spawn("Wolf", 1))
        log = ("Mira Vale hits goblin-1", f"{tools.NOTED} 1,0", "goblin-1 hp 0/7")
        live = _expedition(handles, foes=foes, log=log, target=target)
        gs.save_expedition(CAMP, live, {})
    return store


def _snapshot(store, seed=SEED) -> page.Snapshot:
    meta = campaign_store(store).campaign(CAMP)
    return maps.snapshot(store, CONFIG, CAMP, {**meta, "seed": seed}, None)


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
    campaign_store(store).save_expedition(CAMP, _expedition(HANDLES, log=log), {})
    assert _snapshot(store).results == tuple(f"line {n}" for n in range(29, 19, -1))


FREE_GOAL = "ZQGOAL rescue zqbob from the cave"


@pytest.mark.parametrize("afield", [True, False])
def test_a_goal_typed_by_a_player_never_reaches_the_page(store, afield):
    _world(store, combat=False)
    gs = campaign_store(store)
    home = _expedition(
        HANDLES, id="0001", status=DONE, ended=1_800_090_000.0, goal=FREE_GOAL
    )
    gs.save_expedition(CAMP, home, {})
    if afield:
        gs.save_expedition(CAMP, _expedition(HANDLES, goal=FREE_GOAL), {})
    assert "ZQGOAL" not in page.render_page(_snapshot(store))


def test_a_contract_expedition_shows_the_goal_of_its_site(store):
    shown = _snapshot(_world(store))
    site = town.board(SEED, {}, set())[0].site
    assert shown.current.goal == f"Clear the {site}"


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
    campaign_store(store).save_expedition(CAMP, home, {})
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
    gs.save_expedition(CAMP, _expedition(HANDLES, goal=evil, log=(evil,)), {})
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
    assert assets.text("page.css") in html
    assert assets.text("page.js") in html
    assert "http-equiv" not in html


def test_assets_hold_no_python_templating():
    for path in assets.ASSETS.iterdir():
        assert "{{" not in assets.text(path.name), path.name
        assert "{%" not in assets.text(path.name), path.name


def test_wheel_ships_the_assets():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    globs = data["tool"]["setuptools"]["package-data"]["brain"]
    assert {"west_marches/web/*", "west_marches/srd/*.json"} <= set(globs)


SHOWN_CHANGES = {
    "campaign": lambda s: replace(s, campaign="other"),
    "town": lambda s: replace(s, town="Elsewhere"),
    "explored": lambda s: replace(s, explored=s.explored + 1),
    "map": lambda s: replace(s, map_svg=s.map_svg + " "),
    "goal": lambda s: replace(s, current=replace(s.current, goal="new goal")),
    "target": lambda s: replace(s, current=replace(s.current, target="New Place")),
    "stage": lambda s: replace(s, current=replace(s.current, stage=2)),
    "where": lambda s: replace(s, current=replace(s.current, where="elsewhere")),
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
    assert maps._fingerprint(changed, "plain", {}) != maps._fingerprint(
        combat, "plain", {}
    )


def test_fingerprint_changes_with_style_and_tiles(combat):
    base = maps._fingerprint(combat, "plain", {})
    assert maps._fingerprint(combat, "generated", {}) != base
    assert maps._fingerprint(combat, "plain", {"P": "abc"}) != base


def test_fingerprint_ignores_handles_and_notes(db, clock):
    from brain.store import Store

    def fingerprint(handles, note):
        shown = _snapshot(_world(Store(type(db)(), clock), handles, SEED, note))
        return maps._fingerprint(shown, "plain", {})

    base = fingerprint(HANDLES, NOTE)
    assert fingerprint(("bob", "grace"), NOTE) == base
    assert fingerprint(HANDLES, "another note entirely") == base


def test_fingerprint_ignores_the_seed_beyond_what_the_board_shows(store, monkeypatch):
    _world(store, combat=False)
    fixed = town.board(SEED, {}, set())
    monkeypatch.setattr(maps.town, "board", lambda *args: fixed)
    first = maps._fingerprint(_snapshot(store, 1), "plain", {})
    assert maps._fingerprint(_snapshot(store, 2), "plain", {}) == first


CSS = (ROOT / "brain/west_marches/web/page.css").read_text()


def _tokens(selector: str) -> dict[str, str]:
    block = re.search(re.escape(selector) + r" \{(.*?)\n\}", CSS, re.S).group(1)
    return dict(re.findall(r"(--sp-[\w-]+): (#[0-9a-f]{6});", block))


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
    "light": (_tokens(":root"), mapsvg.LIGHT_PALETTE),
    "dark": (_tokens(":root[data-theme=dark]"), mapsvg.DARK_PALETTE),
}
TEXT = (
    ("on-surface", "surface"),
    ("on-surface", "card"),
    ("muted", "surface"),
    ("muted", "card"),
    ("on-surface", "code-bg"),
)
NON_TEXT = (
    ("border", "surface"),
    ("border", "card"),
    ("secondary", "surface"),
    ("secondary", "card"),
    ("meter-fill", "card"),
    ("emblem", "card"),
)


def test_dark_media_block_matches_the_dark_theme():
    media = re.search(
        r":root:not\(\[data-theme=light\]\) \{(.*?)\n  \}", CSS, re.S
    ).group(1)
    assert (
        dict(re.findall(r"(--sp-[\w-]+): (#[0-9a-f]{6});", media)) == THEMES["dark"][0]
    )


@pytest.mark.parametrize("theme", THEMES)
def test_page_tokens_match_the_map_palette(theme):
    tokens, palette = THEMES[theme]
    pairs = {
        "surface": "surface",
        "card": "card",
        "on-surface": "ink",
        "muted": "muted",
        "border": "border",
        "secondary": "accent",
    }
    for token, key in pairs.items():
        assert tokens[f"--sp-{token}"] == palette[key], (theme, token)


@pytest.mark.parametrize("theme", THEMES)
def test_page_contrast(theme):
    tokens, _ = THEMES[theme]
    for fore, back in TEXT:
        assert _contrast(tokens[f"--sp-{fore}"], tokens[f"--sp-{back}"]) >= 4.5, (
            theme,
            fore,
            back,
        )
    for fore, back in NON_TEXT:
        assert _contrast(tokens[f"--sp-{fore}"], tokens[f"--sp-{back}"]) >= 3.0, (
            theme,
            fore,
            back,
        )


@pytest.mark.parametrize("theme", THEMES)
def test_map_palette_contrast(theme):
    p = THEMES[theme][1]
    pairs = (
        ("ink", "surface", 4.5),
        ("ink", "card", 4.5),
        ("muted", "surface", 4.5),
        ("muted", "card", 4.5),
        ("badge_ink", "badge_bg", 4.5),
        ("party_ink", "party_bg", 4.5),
        ("border", "surface", 3.0),
        ("border", "card", 3.0),
        ("hex_stroke", "town", 3.0),
    )
    for fore, back, floor in pairs:
        assert _contrast(p[fore], p[back]) >= floor, (theme, fore, back)
    for code in hexmap.TERRAIN:
        assert _contrast(p["hex_stroke"], p[code]) >= 3.0, (theme, code)
        assert _contrast(p["ink"], p[code]) >= 4.5, (theme, code)


def test_theme_color_metas_equal_the_page_background(combat):
    html = page.render_page(combat)
    for theme, scheme in (("light", "light"), ("dark", "dark")):
        surface = THEMES[theme][0]["--sp-surface"]
        assert f'content="{surface}" media="(prefers-color-scheme: {scheme})"' in html
