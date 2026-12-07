"""Turns played by command: a player's action, then the round it closes.

A round ends once every living player has had a turn, or when one takes a second turn
before then. Each hireling then attacks the first standing foe with its weapon, and each
foe makes its attacks on a living member of the party picked at random.
"""

from dataclasses import replace

from brain.west_marches import rules, tools, typed
from brain.west_marches.characters import ALIVE, DYING, STABLE, Character
from brain.west_marches.table import Table, srd
from brain.west_marches.tools import Call
from brain.west_marches.typed import Act

TURN = "turn:"  # in `Expedition.spent`: whose action this round is used
BONUSED = "bonus:"  # and whose bonus action
# SRD 5.1, Sneak Attack: "The attack must use a finesse or a ranged weapon."
SNEAK_PROPERTY, SNEAK_KIND = "finesse", "ranged"

Played = tuple[Table, list[Call]]


def death_saves(board: Table) -> Played:
    """One death save, rolled by code, for each dying actor."""
    calls: list[Call] = []
    for handle in sorted(board.actors):
        pc = board.pcs.get(handle)
        if pc is None or pc.status != DYING or handle in board.death_saved:
            continue
        board, made = tools.call(board, "death_save", {"pc": handle})
        calls.append(made)
    return board, calls


def take_turn(board: Table, handle: str, act: Act) -> Played:
    """The player's turn by command. Outside a fight it is the action alone."""
    board, calls = death_saves(board)
    if not board.expedition.foes:
        board = _unmarked(board)
    if f"{TURN}{handle}" in board.expedition.spent:
        board, closed = _end_round(board)
        calls += closed
    fighting = bool(board.expedition.foes)
    if f"{BONUSED}{handle}" in board.expedition.spent:
        board = replace(board, acted={**board.acted, (handle, tools.BONUS): 1})
    board, acted = _perform(board, handle, act)
    calls += acted
    if not fighting:
        return board, calls
    board, ended = _close_turn(board, handle)
    return board, calls + ended


def carry_on(board: Table) -> Played:
    """The round that goes on without a player when none is left standing."""
    if not board.expedition.foes or _players(board):
        return board, []
    return _end_round(board)


def _players(board: Table) -> list[str]:
    return [k for k, c in board.pcs.items() if c.status == ALIVE and c.hirer is None]


def _marked(board: Table, marks: tuple[str, ...]) -> Table:
    spent = tuple(dict.fromkeys((*board.expedition.spent, *marks)))
    return replace(board, expedition=replace(board.expedition, spent=spent))


def _unmarked(board: Table) -> Table:
    spent = tuple(
        k for k in board.expedition.spent if not k.startswith((TURN, BONUSED))
    )
    return replace(board, expedition=replace(board.expedition, spent=spent))


def _close_turn(board: Table, handle: str) -> Played:
    used = ((TURN, tools.ACTION), (BONUSED, tools.BONUS))
    marks = tuple(f"{m}{handle}" for m, kind in used if board.acted.get((handle, kind)))
    board = _marked(board, marks)
    if not board.expedition.foes:
        return _unmarked(board), []
    if all(f"{TURN}{k}" in board.expedition.spent for k in _players(board)):
        return _end_round(board)
    return board, []


def _end_round(board: Table) -> Played:
    board = replace(board, acted={})
    board, hired = _hirelings_attack(board)
    board, foes = _foes_attack(board)
    return _unmarked(replace(board, acted={})), hired + foes


def _hirelings_attack(board: Table) -> Played:
    calls: list[Call] = []
    for key, character in board.pcs.items():
        if character.hirer is None or character.status != ALIVE:
            continue
        board = replace(board, actors=board.actors | {key})
        weapon = typed.weapons(character)[0]
        board, made = _attack(board, key, weapon, None)
        calls += made
    return board, calls


def _foes_attack(board: Table) -> Played:
    calls: list[Call] = []
    for foe in board.expedition.foes:
        monster = srd().monsters[foe["name"]]
        for attack in monster.get("multiattack") or [monster["attacks"][0]["name"]]:
            targets = [k for k, c in board.pcs.items() if c.status == ALIVE]
            if not targets:
                return board, calls
            args = {"foe": foe["id"], "attack": attack, "pc": board.rng.choice(targets)}
            board, made = tools.call(board, "foe_attack", args)
            calls.append(made)
    return board, calls


def _sneaks(board: Table, key: str, character: Character, weapon: str) -> bool:
    """A rogue's Sneak Attack, which needs an ally standing by to distract the foe."""
    data = srd().equipment["weapons"][weapon]
    return (
        rules.has_sneak_attack(srd(), character)
        and (SNEAK_PROPERTY in data["properties"] or data["kind"] == SNEAK_KIND)
        and any(k != key and c.status == ALIVE for k, c in board.pcs.items())
    )


def _attack(board: Table, key: str, weapon: str, aimed: str | None) -> Played:
    """The attacks of one action, on `aimed` while it stands and then on the next foe."""
    calls: list[Call] = []
    character = board.pcs[key]
    for _ in range(rules.attacks_per_action(srd(), character)):
        standing = [f["id"] for f in board.expedition.foes]
        if not standing:
            break
        args = {
            "pc": key,
            "weapon": weapon,
            "foe": aimed if aimed in standing else standing[0],
            "sneak": _sneaks(board, key, character, weapon),
        }
        board, made = tools.call(board, "attack", args)
        calls.append(made)
        if not made.ok:
            break
    return board, calls


def _rest(board: Table, handle: str, args: dict) -> Played:
    """The player's short rest, and their hirelings' with it."""
    board, made = tools.call(board, "rest", args)
    calls = [made]
    if not made.ok:
        return board, calls
    for key, character in board.pcs.items():
        if character.hirer != handle or character.status not in (ALIVE, STABLE):
            continue
        hireling = {"pc": key, "hit_dice": typed.hit_dice_to_spend(character)}
        board, made = tools.call(board, "rest", hireling)
        calls.append(made)
    return board, calls


def _perform(board: Table, handle: str, act: Act) -> Played:
    if act.tool == "attack":
        return _attack(board, handle, act.args["weapon"], act.args["foe"])
    if act.tool == "rest":
        return _rest(board, handle, act.args)
    board, made = tools.call(board, act.tool, act.args)
    return board, [made]
