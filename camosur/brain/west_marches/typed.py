"""A play command's words as one tool call, with the choices named when one is unknown."""

from typing import NamedTuple

from camosur.brain.commands.parse import split
from camosur.brain.commands.registry import PLAYER, CommandError
from camosur.brain.west_marches import hexmap, intent, rules, sites
from camosur.brain.west_marches.characters import DEAD, Character
from camosur.brain.west_marches.commands import (
    DND_REGISTRY,
    register_channel_commands,
    typed_as,
    usage,
)
from camosur.brain.west_marches.table import Table, srd


class Act(NamedTuple):
    tool: str
    args: dict


class WordsError(ValueError):
    pass


def weapons(character: Character) -> list[str]:
    """The weapons carried, the class's own first."""
    return [name for name in character.gear if name in srd().equipment["weapons"]]


def hit_dice_to_spend(character: Character) -> int:
    return int(character.hp < character.hp_max)


def _foe(board: Table, word: str) -> str:
    ids = [f["id"] for f in board.expedition.foes]
    if not ids:
        raise WordsError("no foes stand here")
    if word.casefold() not in ids:
        raise WordsError(f"no foe {word!r}; foes: {', '.join(ids)}")
    return word.casefold()


def _usage(noun: str, verb: str = "") -> WordsError:
    return WordsError(f"usage: {usage(noun, verb)}")


def explore(board: Table, handle: str, words: str) -> Act:
    """Takes no words but the name of the site where the party stands."""
    here = board.expedition.hex
    found = sites.site(board.seed, *here) if here in board.hexes else None
    named = " ".join(words.casefold().split()).removeprefix("the ")
    if named and (found is None or named != found.name.casefold()):
        raise _usage("explore")
    return Act("explore", {"pc": handle})


def short_rest(board: Table, handle: str, words: str) -> Act:
    if words and not (words.isascii() and words.isdigit()):
        raise _usage("short", "rest")
    dice = int(words) if words else hit_dice_to_spend(board.pcs[handle])
    return Act("rest", {"pc": handle, "hit_dice": dice})


def long_rest(board: Table, handle: str, words: str) -> Act:
    return Act("long_rest", {"pc": handle})


def death_save(board: Table, handle: str, words: str) -> Act:
    return Act("death_save", {"pc": handle})


def travel(order: tuple[str, ...]) -> Act:
    """The move for what `intent.move_intent` read; two headings are a due north or
    south that no hex answers."""
    if len(order) == 2:
        first, second = order
        axis = "north" if "n" in first else "south"
        raise WordsError(
            f"There is no due {axis} here: "
            f"{typed_as('go', '', first)} or {typed_as('go', '', second)}"
        )
    return Act("move", {"direction": order[0]})


def _travel_by(board: Table, line: str, noun: str) -> Act:
    here = board.expedition.hex
    order = intent.move_intent(line, here)
    if order is None:
        if here == hexmap.TOWN_HEX:
            raise WordsError("the party is already in town")
        raise _usage(noun)
    return travel(order)


def go(board: Table, handle: str, words: str) -> Act:
    return _travel_by(board, f"go {words}", "go")


def flee(board: Table, handle: str, words: str) -> Act:
    return _travel_by(board, "flee", "flee")


def attack(board: Table, handle: str, words: str) -> Act:
    word, _, wanted = words.partition(" ")
    foe = _foe(board, word)
    character = board.pcs[handle]
    carried = weapons(character)
    if not carried:
        raise WordsError(f"{character.name} carries no weapon")
    wanted = " ".join(wanted.split())
    found = {name.casefold(): name for name in carried}
    if wanted and wanted.casefold() not in found:
        raise WordsError(
            f"{character.name} does not carry {wanted!r}; weapons: {', '.join(carried)}"
        )
    weapon = found[wanted.casefold()] if wanted else carried[0]
    return Act("attack", {"pc": handle, "foe": foe, "weapon": weapon})


def _spell(character: Character, words: str) -> tuple[str, str]:
    """The known spell that opens `words`, and the words after it."""
    parts = words.split()
    for end in range(len(parts), 0, -1):
        wanted = " ".join(parts[:end]).casefold()
        for name in character.spells:
            if name.casefold() == wanted:
                return name, " ".join(parts[end:])
    if not character.spells:
        raise WordsError(f"{character.name} knows no spells")
    known = ", ".join(character.spells)
    raise WordsError(f"{character.name} does not know {words!r}; spells: {known}")


def _healed(board: Table, word: str) -> str:
    members = {k: c for k, c in board.pcs.items() if c.status != DEAD}
    for key, character in members.items():
        if word.casefold() in (key.casefold(), character.name.casefold()):
            return key
    names = ", ".join(c.name for c in members.values())
    raise WordsError(f"no one called {word!r} to heal; choose: {names}")


def _aim(board: Table, name: str, target: str) -> dict:
    """The tool arguments that name what the spell is aimed at."""
    spell = srd().spells[name]
    effect = next((k for k in rules.EFFECTS if k in spell), None)
    if effect == "heal":
        return {"target": _healed(board, target)} if target else {}
    if effect == "damage" or "save" in spell:
        ids = [f["id"] for f in board.expedition.foes]
        if not target and len(ids) > 1:
            raise WordsError(f"{name} needs a target: {', '.join(ids)}")
        return {"foes": [_foe(board, target or next(iter(ids), ""))]}
    if target:
        raise WordsError(f"{name} takes no target")
    return {}


def cast(board: Table, handle: str, words: str) -> Act:
    name, target = _spell(board.pcs[handle], words)
    args = {"pc": handle, "spell": name, **_aim(board, name, target)}
    return Act("cast", args)


def parse(board: Table, handle: str, line: str) -> Act:
    """The act the play command `line` names: `CommandError` when it names none,
    `WordsError` when its words do not fit."""
    register_channel_commands()
    command, rest = DND_REGISTRY.lookup(line, PLAYER)
    build = getattr(command.run, "build", None)
    if build is None:
        raise CommandError(f"{command.usage} is no play command")
    try:
        words = split(command, rest, DND_REGISTRY.usage_of(command))
    except CommandError as error:
        raise WordsError(str(error)) from None
    return build(board, handle, " ".join(words))
