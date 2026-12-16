"""The play commands, run by themselves with no model."""

import ast
from dataclasses import replace
from pathlib import Path
from random import Random

import pytest
from margrave import actions, expedition, hexmap, rounds, sites, table, town
from margrave.characters import Character, build
from margrave.testing import ScriptedRng

from camosur.brain.commands.parse import split
from camosur.brain.commands.registry import PLAYER
from camosur.brain.llm import OFFLINE
from camosur.brain.testing import CONFIG, LOCAL
from camosur.brain.west_marches import guide, typed
from camosur.brain.west_marches.commands import DND_REGISTRY, TEXT, run_dnd
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.tests.support import (
    CAMPAIGN,
    away,
    hire,
    open_campaign,
    put,
)

OFFLINE_CONFIG = replace(
    CONFIG, routes={"banter": replace(CONFIG.routes["banter"], model_id=OFFLINE)}
)
SITE_HEX = (-1, 1)
FAR_HEX = (2, -1)
HIT, MISS = 19, 2


def play(store, handle, text, *rolls, rng=None):
    rng = rng or ScriptedRng(*rolls)
    return run_dnd(store, OFFLINE_CONFIG, LOCAL, text, sender=handle, rng=rng)


def goblins(count):
    return tuple(actions.spawn("Goblin", n) for n in range(1, count + 1))


def afield(
    store, clock, party=("ada",), classes=None, hex_=(1, 0), stage=None, **changes
):
    open_campaign(store)
    exp = away(store, clock.now, party=party, classes=classes, xp=0)
    gs = campaign_store(store)
    if stage is not None:
        item = hexmap.hex_item(7, *hex_, "2026-11-20", exp.id)
        gs.put_hex(CAMPAIGN, *hex_, {**item, "stage": stage})
    exp = replace(exp, hex=hex_, **changes)
    put(gs, CAMPAIGN, exp)
    return exp


def stored(store):
    return campaign_store(store).expedition(CAMPAIGN, "0001")


def sheet(store, handle):
    return Character.from_item(campaign_store(store).pc(CAMPAIGN, handle))


def change(store, handle, **changes):
    gs = campaign_store(store)
    gs.put_pc(CAMPAIGN, handle, replace(sheet(store, handle), **changes).item())


def results(reply):
    return [line for line in reply.lines if line.startswith("Result: ")]


def actors_of(reply):
    return [line.split()[1] for line in results(reply)]


def test_an_attack_runs_the_tool_then_the_foes_turn_and_says_next(store, clock):
    afield(store, clock, foes=goblins(1))

    reply = play(store, "ada", "attack goblin-1", HIT, 1, MISS)

    assert reply.ok
    mine, theirs, then = reply.lines
    assert mine.startswith("Result: ada Longsword vs goblin-1 AC 15: d20 19+5=24 hit")
    assert theirs.startswith("Result: goblin-1 Scimitar vs ada AC ")
    assert then.startswith("Next: !dnd attack goblin-1 | ")
    assert stored(store).foes[0]["hp"] < 7
    assert len(stored(store).log) == 2


def test_felling_the_last_foe_leaves_no_foe_turn(store, clock):
    afield(store, clock, foes=goblins(1))

    reply = play(store, "ada", "attack goblin-1", HIT, 8)

    assert len(results(reply)) == 1 and "down, +50 xp" in reply.lines[0]
    assert stored(store).foes == () and stored(store).xp == 50
    assert not any(k.startswith(actions.TURN) for k in stored(store).spent)


def test_a_named_weapon_is_the_one_swung(store, clock):
    afield(store, clock, foes=goblins(1))

    reply = play(store, "ada", "attack goblin-1 crossbow, light", MISS, MISS)

    assert reply.lines[0].startswith("Result: ada Crossbow, light vs goblin-1")


def test_foes_act_once_every_living_player_has_had_a_turn(store, clock):
    afield(store, clock, party=("ada", "bob"), foes=goblins(1))

    first = play(store, "ada", "attack goblin-1", MISS)
    second = play(store, "bob", "attack goblin-1", MISS, MISS)

    assert actors_of(first) == ["ada"]
    assert actors_of(second) == ["bob", "goblin-1"]


def kill(board):
    foe = board.expedition.foes[0]["id"]
    args = {"pc": "ada", "weapon": "Longsword", "foe": foe}
    return actions.call(replace(board, rng=ScriptedRng(HIT, 8)), "attack", args)


def flee(board):
    return actions.call(board, "move", {"direction": "e"})


@pytest.mark.parametrize("begin", ["encounter", "guardians"])
@pytest.mark.parametrize("end", [kill, flee])
def test_a_new_fight_starts_with_no_turn_marks(store, clock, end, begin):
    marks = (f"{actions.TURN}ada", f"{actions.BONUSED}ada")
    exp = afield(
        store,
        clock,
        hex_=SITE_HEX,
        stage=1,
        foes=(actions.spawn("Goblin", 1),),
        spent=marks,
    )
    board = table.load(
        campaign_store(store),
        CAMPAIGN,
        exp,
        rng=Random(1),
        now=clock.now,
        actors=frozenset(("ada",)),
        policy=TEXT,
    )
    board, ended = end(board)
    assert ended.ok and not board.expedition.foes
    board = replace(board, rng=Random(1), acted={})

    if begin == "encounter":
        board, began = actions.call(board, "encounter", {})
    else:
        item = hexmap.hex_item(7, *SITE_HEX, "2026-11-20", exp.id)
        board = replace(
            board,
            expedition=replace(board.expedition, hex=SITE_HEX),
            hexes={**board.hexes, SITE_HEX: {**item, "stage": 1}},
        )
        board, began = actions.call(board, "explore", {"pc": "ada"})

    assert began.ok and board.expedition.foes
    assert not set(marks) & set(board.expedition.spent)


NO_SLOT = "cast magic missile goblin-1"


@pytest.mark.parametrize("command", ["rest", "explore", NO_SLOT])
@pytest.mark.parametrize("had_turn", [False, True])
@pytest.mark.parametrize("hireling", ["alive", "dying"])
@pytest.mark.parametrize("fighting", [False, True])
def test_a_refused_command_changes_no_game_state(
    store, clock, command, had_turn, hireling, fighting
):
    if not fighting and command == NO_SLOT:
        command = "explore"  # no site here; and the rest below is already spent
    exp = afield(
        store,
        clock,
        party=("ada", "bob"),
        classes={"ada": "Wizard"},
        foes=goblins(1) if fighting else (),
        spent=(
            *((f"{actions.TURN}ada",) if had_turn else ()),
            *(() if fighting else (f"{actions.REST}ada",)),
        ),
    )
    down = {"hp": 0, "status": "dying"} if hireling == "dying" else {}
    hire(store, exp, **down)
    change(store, "ada", slots=[0])
    before = (stored(store), sheet(store, "ada"), sheet(store, "bob"))

    reply = play(store, "ada", command, rng=Random(1))

    assert not reply.ok, reply.lines
    assert (stored(store), sheet(store, "ada"), sheet(store, "bob")) == before


def saves_rolled(reply, name):
    return [line for line in reply.lines if f"{name} death save" in line]


def test_a_dying_player_saves_once_a_round(store, clock):
    afield(store, clock, party=("ada", "bob"), foes=goblins(1))
    change(store, "ada", hp=0, status="dying")

    first = play(store, "ada", "attack goblin-1", 12)
    before = (stored(store), sheet(store, "ada"))
    again = play(store, "ada", "attack goblin-1", rng=Random(1))
    more = play(store, "ada", "rest", rng=Random(1))

    assert saves_rolled(first, "ada")
    assert not again.ok and not more.ok
    assert (stored(store), sheet(store, "ada")) == before

    play(store, "bob", "attack goblin-1", MISS, MISS)

    assert saves_rolled(play(store, "ada", "attack goblin-1", 12), "ada")


@pytest.mark.parametrize("command", ["go e", "flee"])
def test_a_dying_players_refused_travel_after_the_save_changes_nothing(
    store, clock, command
):
    spent = (f"{actions.TURN}ada", f"{actions.TURN}bob")
    afield(store, clock, party=("ada", "bob"), foes=goblins(1), spent=spent)
    change(store, "ada", hp=0, status="dying")
    before = (stored(store), sheet(store, "ada"), sheet(store, "bob"))

    reply = play(store, "ada", command, rng=Random(1))

    assert not reply.ok, reply.lines
    assert (stored(store), sheet(store, "ada"), sheet(store, "bob")) == before


def test_a_dying_hireling_saves_once_a_round(store, clock):
    exp = afield(
        store,
        clock,
        party=("ada", "bob"),
        classes={"ada": "Cleric"},
        foes=goblins(1),
    )
    hire(store, exp, hp=0, status="dying")
    change(store, "ada", hp=1, slots=[2])

    first = play(store, "ada", "cast healing word", 12, 1)
    second = play(store, "ada", "cast sacred flame goblin-1", 3, 18)

    assert saves_rolled(first, "Bram")
    assert second.ok and not saves_rolled(second, "Bram")


def test_the_round_goes_on_when_no_player_can_act(store, clock):
    hire(store, afield(store, clock, foes=goblins(1)))
    change(store, "ada", hp=0, status="dying")

    for _ in range(2):
        reply = play(store, "ada", "attack goblin-1", 12, MISS, MISS)

        assert actors_of(reply) == ["ada", "Bram", "goblin-1"]


def test_a_second_turn_by_one_player_closes_the_round_first(store, clock):
    afield(store, clock, party=("ada", "bob"), foes=goblins(1))
    play(store, "ada", "attack goblin-1", MISS)

    again = play(store, "ada", "attack goblin-1", MISS, MISS)

    assert actors_of(again) == ["goblin-1", "ada"]


def test_hirelings_attack_at_the_end_of_the_round_before_the_foes(store, clock):
    hire(store, afield(store, clock, foes=goblins(2)))

    reply = play(store, "ada", "attack goblin-2", MISS, MISS, MISS, MISS)

    assert actors_of(reply) == ["ada", "Bram", "goblin-1", "goblin-2"]
    assert "Bram Longsword vs goblin-1" in reply.lines[1]


def test_a_downed_players_hireling_fights_on(store, clock):
    exp = hire(store, afield(store, clock, foes=goblins(1)))
    change(store, "ada", hp=0, status="dying")
    board = table.load(
        campaign_store(store),
        CAMPAIGN,
        exp,
        rng=ScriptedRng(MISS, MISS),
        now=clock.now,
        actors=frozenset(("ada",)),
        policy=TEXT,
    )

    _, calls = rounds.pass_by(board, frozenset())

    assert [c.name for c in calls] == ["attack", "foe_attack"]
    assert calls[1].args["pc"] == "hire:1"


def test_a_dying_players_command_rolls_the_save_and_refuses(store, clock):
    afield(store, clock, foes=goblins(1))
    change(store, "ada", hp=0, status="dying")

    reply = play(store, "ada", "attack goblin-1", 12)

    assert (
        reply.lines[0]
        == "Result: ada death save 12; ada hp 0/12 dying, saves 1, fails 0"
    )
    assert reply.lines[1] == "ada is dying"
    assert reply.lines[-1] == "Next: !dnd death save"


def test_a_bonus_action_spell_leaves_the_action_and_only_once(store, clock):
    afield(store, clock, classes={"ada": "Cleric"}, foes=goblins(1))
    change(store, "ada", hp=1, slots=[2])

    healed = play(store, "ada", "cast healing word", 1)
    again = play(store, "ada", "cast healing word")
    struck = play(store, "ada", "cast sacred flame goblin-1", 3, HIT, MISS)

    assert actors_of(healed) == ["ada"]
    assert not again.ok and "no bonus action left" in again.lines[0]
    assert actors_of(struck) == ["ada", "goblin-1"]


def test_a_damage_spell_aims_at_the_only_foe_when_none_is_named(store, clock):
    afield(store, clock, classes={"ada": "Wizard"}, foes=goblins(1))

    reply = play(store, "ada", "cast Fire Bolt", MISS, MISS)

    assert reply.lines[0] == "Result: ada casts Fire Bolt: goblin-1 untouched"


def test_a_rest_takes_the_hirelings_along(store, clock):
    hire(store, afield(store, clock), hp=1)
    change(store, "ada", hp=1)

    reply = play(store, "ada", "rest", 5, 5)

    assert [line.split()[1] for line in results(reply)] == ["ada", "Bram"]
    assert sheet(store, "ada").hp > 1
    assert stored(store).hirelings["hire:1"]["hp"] > 1


def test_explore_runs_the_site_stage_by_stage(store, clock):
    afield(store, clock, hex_=SITE_HEX, stage=0, target=SITE_HEX)

    reply = play(store, "ada", "explore", HIT)

    name = sites.site(7, *SITE_HEX).name
    assert reply.lines[0].startswith(f"Result: {name} 1/3 approach: ada Perception")
    assert reply.lines[-1] == "Next: !dnd explore | !dnd expedition end"
    assert campaign_store(store).hexes(CAMPAIGN)[SITE_HEX]["stage"] == 1


REFUSED = {
    "attack goblin-9": "no foe 'goblin-9'; foes: goblin-1, goblin-2",
    "attack goblin-1 spoon": ("ada does not carry 'spoon'; weapons: Quarterstaff"),
    "cast wish": ("ada does not know 'wish'; spells: "),
    "cast fire bolt": "Fire Bolt needs a target: goblin-1, goblin-2",
    "cast fire bolt bob": "no foe 'bob'; foes: goblin-1, goblin-2",
    "cast shield goblin-1": "Shield takes no target",
    "explore": "exploring is refused while foes stand",
    "rest": "a rest is refused while foes stand",
    "explore the dark": "usage: !dnd explore",
    "attack": "usage: !dnd attack <foe> [weapon...]",
    "rest by the fire": "usage: !dnd rest [dice]",
}


@pytest.mark.parametrize("command", REFUSED)
def test_a_command_that_cannot_run_says_why_and_changes_nothing(store, clock, command):
    before = afield(store, clock, classes={"ada": "Wizard"}, foes=goblins(2))

    reply = play(store, "ada", command)

    assert not reply.ok
    assert reply.lines[0].startswith(REFUSED[command])
    assert stored(store) == before


@pytest.mark.parametrize(
    ("command", "refusal"),
    [
        ("go up", "usage: !dnd go <dir|home>"),
        ("go home", "the party is already in town"),
        ("flee", "the party is already in town"),
    ],
)
def test_in_town_only_a_homeward_order_is_told_the_party_is_there(
    store, clock, command, refusal
):
    before = afield(store, clock, hex_=hexmap.TOWN_HEX)

    reply = play(store, "ada", command)

    assert (reply.ok, reply.lines) == (False, [refusal])
    assert stored(store) == before


def test_a_heal_names_the_party_when_the_target_is_unknown(store, clock):
    afield(store, clock, party=("ada", "bob"), classes={"ada": "Cleric"})

    reply = play(store, "ada", "cast cure wounds zed")

    assert reply.lines == ["no one called 'zed' to heal; choose: ada, bob"]


def test_only_a_member_of_the_active_expedition_plays(store, clock):
    afield(store, clock, foes=goblins(1))

    reply = play(store, "zed", "attack goblin-1")

    assert reply.lines == [
        'you are in no active expedition; "!dnd expedition list" shows them'
    ]


STATES = {
    "foes": dict(hex_=SITE_HEX, stage=1, foes=goblins(2), target=SITE_HEX),
    "site": dict(hex_=SITE_HEX, stage=0, target=SITE_HEX),
    "travel": dict(target=FAR_HEX),
    "done": dict(hex_=SITE_HEX, stage=3, target=SITE_HEX, done=True),
    "aimless": dict(),
}


def suggested(line):
    """The commands of a `Next:` line."""
    return [
        part.removeprefix("!dnd ")
        for part in line.removeprefix("Next: ").split(" | ")
        if part.startswith("!dnd ")
    ]


@pytest.mark.parametrize("class_", ["Fighter", "Cleric", "Wizard"])
@pytest.mark.parametrize("state", STATES)
def test_every_command_an_offline_next_line_names_works(
    store, clock, state, class_, tmp_path
):
    changes = dict(STATES[state])
    afield(store, clock, classes={"ada": class_}, **changes)
    change(store, "ada", hp=3)
    before = (stored(store), sheet(store, "ada"))
    commands = suggested(guide.next_step(store, CAMPAIGN, "ada", offline=True))

    assert commands
    for command in commands:
        if command == "go <dir|home>":
            continue
        gs = campaign_store(store)
        put(gs, CAMPAIGN, before[0], {"ada": before[1]})
        if command == "expedition end":
            continue
        reply = play(store, "ada", command, rng=Random(1))
        assert reply.ok, (command, reply.lines)


def test_commands_alone_finish_a_contract_and_pay_it(store, clock):
    afield(store, clock, hex_=(0, 0), target=SITE_HEX)
    change(store, "ada", hp=500, hp_max=500)
    rng = Random(1)
    for _ in range(60):
        exp = stored(store)
        if exp.done:
            break
        command = suggested(guide.next_step(store, CAMPAIGN, "ada", offline=True))[0]
        if command.startswith("go "):
            moved = replace(exp, hex=SITE_HEX)
            item = hexmap.hex_item(7, *SITE_HEX, "2026-11-20", exp.id)
            campaign_store(store).put_hex(CAMPAIGN, *SITE_HEX, item)
            put(campaign_store(store), CAMPAIGN, moved)
            continue
        assert play(store, "ada", command, rng=rng).ok
    money = sheet(store, "ada").money

    ended = play(store, "ada", "expedition end", rng=rng)

    assert "Contract completed" in ended.lines[-1]
    assert sheet(store, "ada").money > money


NEXT_STATES = {
    **STATES,
    "dying": dict(foes=goblins(1)),
    "stable": dict(),
    "town": None,
}


def next_commands(line):
    """The commands a `Next:` line names, each with whatever follows it up to the bar."""
    parts = line.removeprefix("Next: ").split(" | ")
    return [p[p.index("!dnd ") :] for p in parts if "!dnd " in p]


@pytest.mark.parametrize("class_", ["Fighter", "Cleric", "Wizard", "Rogue"])
@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize("state", NEXT_STATES)
def test_every_command_a_next_line_names_resolves_in_the_registry(
    store, clock, state, offline, class_
):
    if NEXT_STATES[state] is None:
        open_campaign(store)
        pc = build("ada", "Human", class_)
        campaign_store(store).create_pc(CAMPAIGN, "ada", pc.item())
    else:
        afield(store, clock, classes={"ada": class_}, **NEXT_STATES[state])
        down = {"dying": "dying", "stable": "stable"}.get(state)
        change(store, "ada", **({"hp": 0, "status": down} if down else {"hp": 3}))

    commands = next_commands(guide.next_step(store, CAMPAIGN, "ada", offline=offline))

    assert commands
    for command in commands:
        found, rest = DND_REGISTRY.lookup(command.removeprefix("!dnd "), PLAYER)
        split(found, rest)
        assert " (" not in command, command


def board_of(store, clock, **changes):
    exp = afield(store, clock, **changes)
    return table.load(
        campaign_store(store),
        CAMPAIGN,
        exp,
        rng=Random(1),
        now=clock.now,
        actors=frozenset(("ada",)),
        policy=TEXT,
    )


@pytest.mark.parametrize(
    ("line", "tool"),
    [
        ("short rest", "rest"),
        ("short rest 1", "rest"),
        ("rest", "rest"),
        ("death save", "death_save"),
    ],
)
def test_short_and_long_rest_and_death_save_parse(store, clock, line, tool):
    board = board_of(store, clock)

    assert typed.parse(board, "ada", line).action == tool
    assert DND_REGISTRY.lookup("long rest", PLAYER)[0].usage == "long rest"


@pytest.mark.parametrize(
    ("line", "heading"),
    [
        ("go sw", "sw"),
        ("go southwest", "sw"),
        ("go home", "w"),
        ("go town", "w"),
        ("flee", "w"),
    ],
)
def test_travel_commands_name_a_heading(store, clock, line, heading):
    board = board_of(store, clock)

    assert typed.parse(board, "ada", line) == ("move", {"direction": heading})


def test_due_north_names_the_two_headings_that_work(store, clock):
    board = board_of(store, clock)

    with pytest.raises(typed.WordsError, match="!dnd go nw or !dnd go ne"):
        typed.parse(board, "ada", "go north")


def test_explore_accepts_the_site_name_here(store, clock):
    board = board_of(store, clock, hex_=SITE_HEX, stage=0)
    name = sites.site(7, *SITE_HEX).name

    for line in ("explore", f"explore {name}", f"explore the {name.lower()}"):
        assert typed.parse(board, "ada", line) == ("explore", {"pc": "ada"})
    with pytest.raises(typed.WordsError):
        typed.parse(board, "ada", "explore the dark")


def spelled_out(path):
    """The line numbers of the string literals, docstrings aside, that spell `!dnd`."""
    tree = ast.parse(path.read_text())
    docs = {
        node.body[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
    }
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and node not in docs
        and isinstance(node.value, str)
        and "!dnd" in node.value
    ]


def test_only_the_registry_spells_the_command_prefix():
    root = Path(guide.__file__).parent
    found = {
        str(p.relative_to(root)): lines
        for p in sorted(root.rglob("*.py"))
        if "tests" not in p.parts and (lines := spelled_out(p))
    }

    assert list(found) == ["commands/__init__.py"]
    assert len(found["commands/__init__.py"]) == 1


def journal_of(store):
    return campaign_store(store).journal(CAMPAIGN, 5)


@pytest.mark.parametrize("line", ["go w", "go home", "flee"])
def test_entering_town_by_command_ends_the_expedition(store, clock, line):
    afield(store, clock, foes=goblins(1))

    reply = play(store, "ada", line)

    assert reply.ok, reply.lines
    assert reply.lines == [
        "Result: moved w to town; the expedition ends",
        "Expedition 0001: find the tower. 1 in the party, 1 log entries, 0 xp.",
    ]
    assert stored(store).status == expedition.DONE
    assert sheet(store, "ada").expedition is None
    assert len(journal_of(store)) == 1


@pytest.mark.parametrize("done", [True, False])
def test_coming_home_pays_only_a_finished_contract(store, clock, done):
    exp = afield(store, clock, target=(1, 0), done=done)
    exp = hire(store, exp)

    play(store, "ada", "flee")

    paid = town.bounty((1, 0))
    assert sheet(store, "ada").xp == (paid.xp * 2 // 3 if done else 0)
    assert stored(store).done is done
    assert stored(store).status == expedition.DONE
    assert list(stored(store).hirelings) == ["hire:1"]


def test_a_dying_member_carried_home_wakes_with_1_hp(store, clock):
    afield(store, clock, party=("ada", "bob"))
    change(store, "bob", hp=0, status="dying")

    play(store, "ada", "flee")

    bob = sheet(store, "bob")
    assert (bob.status, bob.hp, bob.expedition) == ("alive", 1, None)


def hurt(store, handle="ada", **changes):
    change(store, handle, hp=1, hit_dice=0, **changes)


def test_long_rest_in_town_is_the_inn(store, clock):
    open_campaign(store)
    pc = build("ada", "Human", "Fighter")
    campaign_store(store).create_pc(CAMPAIGN, "ada", pc.item())
    hurt(store)

    reply = play(store, "ada", "long rest")

    assert reply.lines == [
        f"ada rests at the inn for {town.INN_CP} cp; {pc.money - town.INN_CP} cp left"
    ]
    assert sheet(store, "ada").hp == pc.hp_max


def test_long_rest_afield_once_per_expedition(store, clock):
    exp = afield(store, clock, party=("ada", "bob"))
    hire(store, exp, hp=1)
    hurt(store)
    money = sheet(store, "ada").money

    first = play(store, "ada", "long rest")

    full = sheet(store, "ada").hp_max
    assert actors_of(first) == ["ada", "Bram"]
    assert results(first)[0] == f"Result: ada long rest in camp; ada hp {full}/{full}"
    assert sheet(store, "ada").hp == full
    assert sheet(store, "ada").hit_dice == 1
    assert sheet(store, "ada").money == money
    assert stored(store).hirelings["hire:1"]["hp"] > 1
    assert stored(store).camped == ("ada", "hire:1")

    hurt(store)
    play(store, "ada", "go ne")
    again = play(store, "ada", "long rest")

    assert not again.ok
    assert again.lines == ["ada has already taken a long rest this expedition"]
    assert sheet(store, "ada").hp == 1
    hurt(store, "bob")
    assert play(store, "bob", "long rest").ok


@pytest.mark.parametrize(
    ("state", "refusal"),
    [
        ({"foes": 1}, "a long rest is refused while foes stand"),
        ({"status": "stable"}, "ada needs at least 1 hp for a long rest"),
        ({"status": "dying"}, "ada needs at least 1 hp for a long rest"),
    ],
)
def test_long_rest_refused_with_foes_or_at_0_hp(store, clock, state, refusal):
    afield(store, clock, foes=goblins(state.get("foes", 0)))
    if "status" in state:
        change(store, "ada", hp=0, status=state["status"])
    else:
        hurt(store)
    before = sheet(store, "ada").hp

    reply = play(store, "ada", "long rest", rng=Random(1))

    assert refusal in reply.lines
    assert sheet(store, "ada").hp == before
    assert stored(store).camped == ()


def test_long_rest_on_an_expedition_still_in_town_is_not_a_free_inn(store, clock):
    afield(store, clock, hex_=hexmap.TOWN_HEX)
    hurt(store)

    reply = play(store, "ada", "long rest")

    assert reply.lines == [
        'a long rest in town is the inn: "!dnd expedition end", then "!dnd long rest"'
    ]
    assert sheet(store, "ada").hp == 1


def test_an_expedition_stored_by_0_13_loads():
    item = {
        "id": "0001",
        "leader": "ada",
        "party": ["ada"],
        "goal": "find the tower",
        "status": "active",
        "hex": [1, 0],
        "started": 1.0,
        "ended": None,
        "log": [],
        "xp": 0,
        "foes": [],
        "loots": 0,
        "spent": [],
        "target": None,
        "done": False,
        "hirelings": {},
        "departed": {},
    }

    assert expedition.Expedition.from_item(item).camped == ()


def test_forgetting_a_player_scrubs_their_camp_mark(store, clock):
    afield(store, clock, party=("ada", "bob"))
    play(store, "ada", "long rest")

    campaign_store(store).forget_player("ada")

    assert stored(store).camped == ()


def test_a_command_turn_stamps_last_turn_and_a_refusal_does_not(store, clock):
    afield(store, clock)

    assert not play(store, "ada", "death save").ok
    assert stored(store).last_turn is None
    assert play(store, "ada", "short rest").ok
    assert stored(store).last_turn == LOCAL.timestamp()
