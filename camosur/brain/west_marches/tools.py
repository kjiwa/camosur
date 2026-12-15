"""The GM's tools: Converse specs, and the executors that run each one on a Table.

An executor takes the table and the model's arguments and returns the next table and one
result line; a ValueError rejects the call and changes nothing. The model never states
a number the result lines and its prompt did not give it.
"""

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import NamedTuple

from camosur.brain.west_marches import (
    dice,
    encounters,
    expedition,
    hexmap,
    loot,
    rules,
    sites,
)
from camosur.brain.west_marches.characters import ALIVE, DEAD, DYING, STABLE, Character
from camosur.brain.west_marches.srd import ABILITIES, DAMAGE_TYPES
from camosur.brain.west_marches.table import Table, srd

LOG = logging.getLogger("brain")
STATUSES = (ALIVE, DYING, STABLE, DEAD)
MAX_RESULT = 619  # a save spell felling ten foes, the most a party of five can face, measured in the tests
MAX_NOTES = 5
NOTE_CHARS = 120
ASIDE = (
    "\x1f"  # what follows it in a result line is for the model only, never the channel
)
NOTED = "noted at"  # opens the log line of a hex note
POTION = "Potion of healing"
ACTION, BONUS, SURGE, ATTACKS, FOE_ATTACKS = (
    "action",
    "bonus",
    "surge",
    "attacks",
    "foe attacks",
)
CAST_ACTION = "1 action"
CAST_BONUS = "1 bonus action"
ENCOUNTER = "encounter"
GUARDIANS = "guardians"
SANCTUM = sites.KINDS.index("sanctum")
APPROACH_CHECK = "Perception"
REST = "rest:"
TURN = "turn:"  # in `Expedition.spent`: whose turn this round is used
BONUSED = "bonus:"  # and whose bonus action


class ToolSpec(NamedTuple):
    name: str
    description: str
    schema: dict


Executor = Callable[[Table, dict], tuple[Table, str]]
SPECS: list[ToolSpec] = []
EXECUTORS: dict[str, Executor] = {}


class ToolError(ValueError):
    pass


class Call(NamedTuple):
    name: str
    args: dict
    ok: bool
    line: str
    public: str


def call(table: Table, name: str, args: dict) -> tuple[Table, Call]:
    """`run`, kept as the record of one call."""
    table, line, ok, public = run(table, name, args)
    return table, Call(name, args, ok, line, public)


def run(table: Table, name: str, args: dict) -> tuple[Table, str, bool, str]:
    """The next table, the result line the model reads, whether the call worked and the
    part of the line the channel may show (empty for a rejected call, which returns the
    table unchanged)."""
    try:
        if table.ending:
            raise ToolError("the expedition has ended")
        if name not in EXECUTORS:
            raise ToolError(f"no tool {name!r}")
        if not isinstance(args, dict):
            raise ToolError("arguments must be an object")
        after, line = EXECUTORS[name](table, args)
    except ValueError as error:
        return table, _short(f"error: {error}"), False, ""
    except Exception:  # a broken tool must not lose the turn's other results
        LOG.exception("west_marches tool failed: %s", name)
        return table, "error: the tool failed", False, ""
    public, _, aside = line.partition(ASIDE)
    line, public = _short(public + aside), _short(public)
    log = expedition.add_log(after.expedition, public)
    return replace(after, expedition=log), line, True, public


def _short(line: str) -> str:
    line = line.encode("ascii", "replace").decode()
    return line if len(line) <= MAX_RESULT else line[: MAX_RESULT - 3] + "..."


def _prop(kind: str, description: str, **extra) -> dict:
    return {"type": kind, "description": description, **extra}


DICE = _prop("string", "NdM+K with a die of 4, 6, 8, 10, 12, 20 or 100, such as 2d6+3")
PC = _prop("string", "the character's name, as listed in the party")
FOE = _prop("string", "a foe id, as listed under foes")
MODE = _prop("string", "how the d20 rolls", enum=list(dice.MODES))


def tool(name: str, description: str, properties: dict, required=()):
    def register(executor: Executor) -> Executor:
        schema = {
            "type": "object",
            "properties": properties,
            "required": list(required),
        }
        SPECS.append(ToolSpec(name, description, schema))
        EXECUTORS[name] = executor
        return executor

    return register


def _text(args: dict, key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{key} is required")
    return value.strip()


def _plain(table: Table, text: str, what: str, limit: int) -> str:
    """`text` when it is plain ASCII within `limit` and names no one."""
    if len(text) > limit or not all(" " <= c <= "~" for c in text):
        raise ToolError(f"{what} is plain ASCII, up to {limit} characters")
    if table.policy.names_someone(text):
        raise ToolError(f"{what} must not carry a personal identifier")
    return text


def _int(args: dict, key: str, default: int | None = None) -> int:
    value = args.get(key, default)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        value = int(value)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ToolError(f"{key} must be a whole number")
    return value


def _mode(args: dict) -> str:
    return args.get("mode") or "normal"


def _named(wanted: str, names, what: str) -> str:
    found = {name.casefold(): name for name in names}
    if wanted.casefold() not in found:
        raise ToolError(f"unknown {what} {wanted!r}")
    return found[wanted.casefold()]


def _resolve_pc(table: Table, who: str) -> tuple[str, Character]:
    key = who.casefold()
    if key in table.pcs:
        return key, table.pcs[key]
    for handle, character in table.pcs.items():
        if character.name.casefold() == key:
            return handle, character
    raise ToolError(f"no character {who!r} in the party")


def handle_of(table: Table, args: dict) -> str | None:
    """Whose character a call names, None when it names none."""
    try:
        return _resolve_pc(table, _text(args, "pc"))[0]
    except (ToolError, AttributeError):
        return None


def _member(
    table: Table, who: str, states=(ALIVE, DYING, STABLE)
) -> tuple[str, Character]:
    handle, character = _resolve_pc(table, who)
    if character.status not in states:
        raise ToolError(f"{character.name} is {character.status}")
    return handle, character


def _actor(table: Table, args: dict, states=(ALIVE,)) -> tuple[str, Character]:
    """A speaker's own character or hireling: acting for anyone else's is refused."""
    handle, character = _member(table, _text(args, "pc"), tuple(STATUSES))
    if handle not in table.actors:
        raise ToolError(f"{character.name} is not the speaker's character or hireling")
    if character.status not in states:
        raise ToolError(f"{character.name} is {character.status}")
    return handle, character


def _not_yet(table: Table, character: Character) -> None:
    """In a fight a hireling acts when the round ends, which code plays."""
    if character.hirer and table.expedition.foes and not table.hirelings_turn:
        raise ToolError(f"{character.name} fights when the round ends")


def _foe(table: Table, foe_id: str) -> dict:
    foes = table.expedition.foes
    for foe in foes:
        if foe["id"] == foe_id.casefold():
            return foe
    standing = ", ".join(f["id"] for f in foes) or "none"
    raise ToolError(f"no foe {foe_id!r}; foes: {standing}")


def _foes(table: Table, args: dict) -> list[dict]:
    ids = args.get("foes") or []
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise ToolError("foes must be a list of foe ids")
    return [_foe(table, i) for i in dict.fromkeys(ids)]


def _no_foes(table: Table, what: str) -> None:
    if table.expedition.foes:
        raise ToolError(f"{what} is refused while foes stand")


def _spend(table: Table, key: str, what: str) -> tuple:
    """The expedition's spent keys with `key` added; refused when this hex visit has it."""
    if key in table.expedition.spent:
        raise ToolError(f"{what} is already spent in this hex; move on first")
    return table.expedition.spent + (key,)


def _put_pc(table: Table, handle: str, character: Character) -> Table:
    return replace(table, pcs={**table.pcs, handle: character})


def _put_expedition(table: Table, **changes) -> Table:
    return replace(table, expedition=replace(table.expedition, **changes))


def _tally(table: Table, who: str, kind: str) -> int:
    return table.acted.get((who, kind), 0)


def _bump(table: Table, who: str, kind: str) -> Table:
    key = (who, kind)
    return replace(table, acted={**table.acted, key: table.acted.get(key, 0) + 1})


def _take_action(table: Table, handle: str, character: Character) -> Table:
    if _tally(table, handle, ACTION) >= 1 + _tally(table, handle, SURGE):
        raise ToolError(f"{character.name} has no action left this turn")
    return _bump(table, handle, ACTION)


def _take_bonus(table: Table, handle: str, character: Character) -> Table:
    if _tally(table, handle, BONUS) >= 1:
        raise ToolError(f"{character.name} has no bonus action left this turn")
    return _bump(table, handle, BONUS)


def _take_attack(table: Table, handle: str, character: Character) -> Table:
    """An attack call; the first of each `attacks_per_action` calls takes an action."""
    if _tally(table, handle, ATTACKS) % rules.attacks_per_action(srd(), character) == 0:
        table = _take_action(table, handle, character)
    return _bump(table, handle, ATTACKS)


def _take_cast(table: Table, handle: str, character: Character, spell: dict) -> Table:
    """A spell costs what its casting time says; a reaction or a long cast costs neither."""
    if spell["casting_time"] == CAST_ACTION:
        return _take_action(table, handle, character)
    if spell["casting_time"] == CAST_BONUS:
        return _take_bonus(table, handle, character)
    return table


def _take_foe_attack(table: Table, foe: dict, attack: str) -> Table:
    """Each entry of a foe's multiattack once, or one attack of any kind without one."""
    listed = srd().monsters[foe["name"]].get("multiattack", [])
    kind = f"{FOE_ATTACKS}:{attack}" if listed else FOE_ATTACKS
    if _tally(table, foe["id"], kind) >= (listed.count(attack) if listed else 1):
        raise ToolError(f"{foe['id']} has no attacks left this turn")
    return _bump(table, foe["id"], kind)


def _hp(character: Character) -> str:
    state = "" if character.status == ALIVE else f" {character.status}"
    if character.status == DYING:
        state += (
            f", saves {character.death_successes}, fails {character.death_failures}"
        )
    return f"{character.name} hp {character.hp}/{character.hp_max}{state}"


def _sum(rolls: tuple, bonus: int) -> str:
    return "+".join(map(str, rolls)) + (f"{bonus:+d}" if bonus else "")


def _d20(rolls: tuple, kept: int) -> str:
    return str(kept) if len(rolls) == 1 else f"{rolls[0]}/{rolls[1]}>{kept}"


def _vs(dc: int | None) -> str:
    return "" if dc is None else f" vs DC {dc}"


def _outcome(success: bool | None) -> str:
    return "" if success is None else ": " + ("success" if success else "fail")


@tool(
    "roll",
    "Roll dice for anything the table needs, such as a trap's damage or a random result.",
    {"dice": DICE, "reason": _prop("string", "what it is for")},
    ["dice"],
)
def _roll(table: Table, args: dict) -> tuple[Table, str]:
    spec = dice.parse(_text(args, "dice"))
    rolled = dice.roll(spec, table.rng)
    reason = args.get("reason")
    aside = f" ({reason.strip()})" if isinstance(reason, str) and reason.strip() else ""
    return (
        table,
        f"roll {_text(args, 'dice')}: {_sum(rolled.rolls, spec.bonus)} = {rolled.total}{ASIDE}{aside}",
    )


def _check_line(character: Character, label: str, result: rules.Check, dc: int) -> str:
    roll = _d20(result.rolls, result.kept)
    return f"{character.name} {label}: d20 {roll}{result.bonus:+d}={result.total}{_vs(dc)}{_outcome(result.success)}"


def is_save(args: dict) -> bool:
    """Whether a `check` call asks for a saving throw."""
    return str(args.get("test", "")).strip().casefold().endswith(" save")


@tool(
    "check",
    "A character's ability check, skill check or saving throw against a DC you set: 10 easy, 15 "
    "moderate, 20 hard. Only the speaker's character or hireling rolls a check; a save such as "
    "'dex save' may be rolled for any living party member. A trap or hazard asks for a save "
    "from each character it threatens before any damage.",
    {
        "pc": PC,
        "test": _prop(
            "string", "an ability (str), a skill (Stealth) or a save (dex save)"
        ),
        "dc": _prop("integer", "the difficulty, 1 to 30"),
        "mode": MODE,
    },
    ["pc", "test", "dc"],
)
def _check(table: Table, args: dict) -> tuple[Table, str]:
    test = _text(args, "test")
    dc = _int(args, "dc")
    if not 1 <= dc <= 30:
        raise ToolError("dc must be 1 to 30")
    if is_save(args):
        _, character = _member(table, _text(args, "pc"), (ALIVE,))
        ability = _named(test[:-5].strip(), ABILITIES, "ability")
        result = rules.save(srd(), character, ability, table.rng, _mode(args), dc)
        label = f"{ability} save"
    else:
        _, character = _actor(table, args)
        label = _named(test, (*ABILITIES, *rules.SKILLS), "test")
        result = rules.check(srd(), character, label, table.rng, _mode(args), dc)
    return table, _check_line(character, label, result, dc)


def _hurt_foe(table: Table, foe: dict, amount: int) -> tuple[Table, str]:
    """Wounds a foe; one at 0 is removed, its xp counted, and the last earns a search."""
    left = max(0, foe["hp"] - amount)
    exp = table.expedition
    if left:
        foes = tuple({**f, "hp": left} if f["id"] == foe["id"] else f for f in exp.foes)
        return _put_expedition(
            table, foes=foes
        ), f"{foe['id']} hp {left}/{foe['hp_max']}"
    foes = tuple(f for f in exp.foes if f["id"] != foe["id"])
    xp = srd().monsters[foe["name"]]["xp"]
    searches = exp.loots + (0 if foes else 1)
    after = _put_expedition(table, foes=foes, loots=searches)
    after = replace(after, expedition=expedition.add_xp(after.expedition, xp))
    return after, f"{foe['id']} hp 0/{foe['hp_max']} down, +{xp} xp"


def unmarked(spent: tuple) -> tuple:
    """The spent keys without the marks of the round."""
    return tuple(k for k in spent if not k.startswith((TURN, BONUSED)))


def _fight(table: Table, foes: tuple, key: str) -> Table:
    """A new fight, in which no one has had a turn; `key` is what starting it spent."""
    spent = (*unmarked(table.expedition.spent), key)
    return _put_expedition(table, foes=foes, spent=spent)


def spawn(name: str, number: int) -> dict:
    """The foe `<name>-<number>` at full hit points."""
    hp = srd().monsters[name]["hp"]
    stem = name.casefold().replace(" ", "-")
    return {"id": f"{stem}-{number}", "name": name, "hp": hp, "hp_max": hp}


def _foe_ac(foe: dict) -> int:
    return srd().monsters[foe["name"]]["ac"]


@tool(
    "attack",
    "A weapon attack by the speaker's character on a foe: rolls to hit and, on a hit, damage. "
    "While foes stand a hireling is refused: code acts for it when the round ends.",
    {
        "pc": PC,
        "weapon": _prop("string", "a weapon the character carries"),
        "foe": FOE,
        "mode": MODE,
        "sneak": _prop("boolean", "a rogue's Sneak Attack, when it applies"),
    },
    ["pc", "weapon", "foe"],
)
def _attack(table: Table, args: dict) -> tuple[Table, str]:
    handle, character = _actor(table, args)
    _not_yet(table, character)
    foe = _foe(table, _text(args, "foe"))
    weapon = _named(_text(args, "weapon"), srd().equipment["weapons"], "weapon")
    table = _take_attack(table, handle, character)
    ac = _foe_ac(foe)
    hit = rules.attack(srd(), character, weapon, table.rng, ac, _mode(args))
    head = f"{character.name} {weapon} vs {foe['id']} AC {ac}: d20 {_d20(hit.rolls, hit.kept)}{hit.bonus:+d}={hit.total}"
    if not hit.hit:
        return table, f"{head} miss"
    sneak = args.get("sneak") is True
    damage = rules.damage(srd(), character, weapon, table.rng, hit.crit, sneak)
    after, wound = _hurt_foe(table, foe, damage.total)
    crit = " crit" if hit.crit else ""
    return after, f"{head} hit{crit}, {damage.total} {damage.damage_type}; {wound}"


def _recipient(table: Table, args: dict, handle: str) -> tuple[str, Character]:
    target = args.get("target")
    if isinstance(target, str) and target.strip():
        return _member(table, target.strip())
    return handle, table.pcs[handle]


def _heal_line(healed: Character, amount: int) -> str:
    return f"heals {healed.name} {amount}, {_hp(healed)}"


def _spell_save(table: Table, spell: dict, result: rules.Cast, foe: dict):
    save = rules.monster_save(srd(), foe["name"], spell["save"], result.dc, table.rng)
    if not save.success:
        amount = result.total
    else:
        amount = result.total // 2 if spell.get("on_save") == "half" else 0
    outcome = f"{foe['id']} save {save.total}{'+' if save.success else '-'}"
    if not amount:
        return table, outcome
    after, wound = _hurt_foe(table, foe, amount)
    return after, f"{outcome} {wound}"


def _spell_damage(table: Table, spell: dict, result: rules.Cast, foes: list[dict]):
    if "save" in spell:
        notes = []
        for foe in foes:
            table, note = _spell_save(table, spell, result, foe)
            notes.append(note)
        return table, "; ".join(notes)
    if "attack" in spell and not any(a.hit for a in result.attacks):
        return table, f"{foes[0]['id']} untouched"
    return _hurt_foe(table, foes[0], result.total)


@tool(
    "cast",
    "The speaker's character or hireling casts a spell they know: attack and save spells name foes, "
    "healing spells name a target. While foes stand a hireling is refused.",
    {
        "pc": PC,
        "spell": _prop("string", "a spell the character knows"),
        "foes": _prop(
            "array", "foe ids the spell is aimed at", items={"type": "string"}
        ),
        "target": _prop("string", "the player healed, when the spell heals"),
        "slot": _prop("integer", "the spell slot level, to cast above its level"),
        "mode": MODE,
    },
    ["pc", "spell"],
)
def _cast(table: Table, args: dict) -> tuple[Table, str]:
    handle, character = _actor(table, args)
    _not_yet(table, character)
    name = _named(_text(args, "spell"), character.spells, "spell")
    spell = srd().spells[name]
    if "pool" in spell:
        raise ToolError(f"{name} has no table rules; use something else")
    table = _take_cast(table, handle, character, spell)
    foes = _foes(table, args)
    effect = next((k for k in rules.EFFECTS if k in spell), None)
    if (effect == "damage" or "save" in spell) and not foes:
        raise ToolError(f"{name} needs foes")
    target, receiver = (
        _recipient(table, args, handle) if effect == "heal" else (handle, character)
    )
    ac = _foe_ac(foes[0]) if foes and "attack" in spell else None
    slot = _int(args, "slot") if args.get("slot") else None
    caster, result = rules.cast(
        srd(), character, name, table.rng, ac, slot, _mode(args)
    )
    table = _put_pc(table, handle, caster)
    head = f"{character.name} casts {name}"
    if effect == "heal":
        healed = rules.heal(receiver if target != handle else caster, result.total)
        return _put_pc(
            table, target, healed
        ), f"{head} {_heal_line(healed, result.total)}"
    if effect == "damage" or "save" in spell:
        after, note = _spell_damage(table, spell, result, foes)
        return after, f"{head}: {note}"
    return table, head


@tool(
    "use",
    "The speaker's character or hireling uses a feature (Second Wind, Action Surge, Preserve "
    f"Life) or drinks a {POTION}.",
    {
        "pc": PC,
        "what": _prop(
            "string", f"Second Wind, Action Surge, Preserve Life or {POTION}"
        ),
        "target": _prop("string", "the player helped, when it heals another"),
    },
    ["pc", "what"],
)
def _use(table: Table, args: dict) -> tuple[Table, str]:
    handle, character = _actor(table, args)
    what = _named(_text(args, "what"), (*rules.USABLE_FEATURES, POTION), "feature")
    target, receiver = _recipient(table, args, handle)
    other = None if target == handle else receiver
    if what == POTION:
        return _drink(
            _take_action(table, handle, character), handle, character, target, receiver
        )
    if other is not None and what != "Preserve Life":
        raise ToolError(f"{what} is only for its user")
    table = _take_feature(table, handle, character, what)
    user, healed, used = rules.use_feature(srd(), character, what, table.rng, other)
    table = _put_pc(table, handle, user)
    line = f"{character.name} uses {what}"
    if used.healed:
        shown = healed if healed else user
        line += f", {_heal_line(shown, used.healed)}"
    if healed:
        table = _put_pc(table, target, healed)
    return table, line


def _take_feature(table: Table, handle: str, character: Character, what: str) -> Table:
    """Second Wind is a bonus action, Action Surge adds an action, the rest take one."""
    if what == "Second Wind":
        return _take_bonus(table, handle, character)
    if what == "Action Surge":
        return _bump(table, handle, SURGE)
    return _take_action(table, handle, character)


def _drink(
    table: Table, handle: str, character: Character, target: str, receiver: Character
):
    if character.gear.get(POTION, 0) < 1:
        raise ToolError(f"{character.name} has no {POTION}")
    rolled = dice.roll(dice.parse(srd().equipment["gear"][POTION]["heal"]), table.rng)
    left = {**character.gear, POTION: character.gear[POTION] - 1}
    drinker = replace(character, gear={k: v for k, v in left.items() if v > 0})
    table = _put_pc(table, handle, drinker)
    receiver = drinker if target == handle else receiver
    healed = rules.heal(receiver, rolled.total)
    return _put_pc(
        table, target, healed
    ), f"{character.name} drinks {POTION}, {_heal_line(healed, rolled.total)}"


def _rider_line(character: Character, rider: rules.Rider) -> str:
    save = rider.save
    line = _check_line(character, f"{save.what} save", save, save.dc)
    return f"{line}, {rider.damage.total} {rider.damage.damage_type}"


@tool(
    "foe_attack",
    "A foe attacks a party member. Code rolls it when the round ends.",
    {
        "foe": FOE,
        "attack": _prop("string", "one of the foe's attacks, as listed in the prompt"),
        "pc": PC,
        "mode": MODE,
    },
    ["foe", "attack", "pc"],
)
def _foe_attack(table: Table, args: dict) -> tuple[Table, str]:
    foe = _foe(table, _text(args, "foe"))
    handle, character = _member(table, _text(args, "pc"))
    attacks = srd().monsters[foe["name"]]["attacks"]
    attack = _named(_text(args, "attack"), [a["name"] for a in attacks], "attack")
    table = _take_foe_attack(table, foe, attack)
    result = rules.monster_attack(
        srd(), foe["name"], attack, character, table.rng, _mode(args)
    )
    hit = result.attack
    head = f"{foe['id']} {attack} vs {character.name} AC {hit.ac}: d20 {_d20(hit.rolls, hit.kept)}{hit.bonus:+d}={hit.total}"
    if result.damage is None:
        return table, f"{head} miss"
    rider = result.rider
    total = result.damage.total + (rider.damage.total if rider else 0)
    hurt = rules.take_damage(character, total, hit.crit)
    crit = " crit" if hit.crit else ""
    line = f"{head} hit{crit}, {result.damage.total} {result.damage.damage_type}"
    if rider:
        line += f"; {_rider_line(character, rider)}"
    return _put_pc(table, handle, hurt), f"{line}; {_hp(hurt)}"


def _damage_type(args: dict) -> str:
    kind = args.get("damage_type")
    if kind is None or kind == "":
        return ""
    if not isinstance(kind, str):
        raise ToolError("damage_type must be text")
    return f" {_named(kind.strip(), DAMAGE_TYPES, 'damage type')}"


@tool(
    "damage",
    "Damage a party member from something that is not a foe's attack, such as a fall or a trap "
    "whose save failed.",
    {
        "pc": PC,
        "dice": DICE,
        "damage_type": _prop("string", "the kind of damage", enum=list(DAMAGE_TYPES)),
        "reason": _prop("string", "what hurt them"),
    },
    ["pc", "dice"],
)
def _damage(table: Table, args: dict) -> tuple[Table, str]:
    handle, character = _member(table, _text(args, "pc"))
    spec = dice.parse(_text(args, "dice"))
    kind = _damage_type(args)
    rolled = dice.roll(spec, table.rng)
    total = max(0, rolled.total)
    hurt = rules.take_damage(character, total)
    return _put_pc(
        table, handle, hurt
    ), f"{character.name} takes {total}{kind}; {_hp(hurt)}"


@tool(
    "death_save",
    "The death saving throw of the speaker's character or hireling when it is dying. Code "
    "rolls it.",
    {"pc": PC},
    ["pc"],
)
def _death_save(table: Table, args: dict) -> tuple[Table, str]:
    handle, character = _actor(table, args, (DYING,))
    if handle in table.death_saved:
        raise ToolError(f"{character.name} already rolled a death save this turn")
    saved, result = rules.death_save(character, table.rng)
    line = f"{character.name} death save {result.roll}"
    updated = replace(
        _put_pc(table, handle, saved),
        death_saved=table.death_saved | {handle},
    )
    return updated, f"{line}; {_hp(saved)}"


def _today(table: Table) -> str:
    return datetime.fromtimestamp(table.now, UTC).date().isoformat()


def _movers(table: Table) -> set[str]:
    """The living players; their hirelings lead only when none is left standing."""
    living = {k for k, c in table.pcs.items() if c.status == ALIVE}
    return {k for k in living if table.pcs[k].hirer is None} or living


@tool(
    "move",
    "The party travels one hex in a compass direction: e, ne, nw, w, sw or se. Foes left "
    "standing are left behind, and entering town ends the expedition.",
    {
        "direction": _prop(
            "string", "e, ne, nw, w, sw or se", enum=list(hexmap.DIRECTIONS)
        )
    },
    ["direction"],
)
def _move(table: Table, args: dict) -> tuple[Table, str]:
    if table.moved:
        raise ToolError("party already moved this turn")
    if not table.actors & _movers(table):
        raise ToolError("no living speaker to move the party")
    heading = _named(_text(args, "direction"), hexmap.DIRECTIONS, "direction")
    q, r = hexmap.neighbours(*table.expedition.hex)[heading]
    table = replace(
        _put_expedition(table, hex=(q, r), foes=(), loots=0, spent=()),
        moved=True,
    )
    if (q, r) == hexmap.TOWN_HEX:
        ended = replace(table, ending=True)
        return ended, f"moved {heading} to town; the expedition ends"
    fresh = (q, r) not in table.hexes
    if fresh:
        item = hexmap.hex_item(table.seed, q, r, _today(table), table.expedition.id)
        table = replace(
            table, hexes={**table.hexes, (q, r): item}, touched=table.touched | {(q, r)}
        )
    found = table.hexes[(q, r)]
    feature = f", {found['feature']}" if found["feature"] else ""
    noted = "".join(f" note: {n}." for n in found.get("notes", []))
    ring = hexmap.distance((q, r))
    return (
        table,
        f"moved {heading} to {q},{r}: {hexmap.TERRAIN_NAMES[found['terrain']]}{feature}, ring {ring}; {hexmap.way_home((q, r))}{ASIDE}{noted}",
    )


def _roster(foes: tuple) -> str:
    """Foes sharing a name, hit points and armor class share one entry, each id named."""
    groups: dict[tuple, list[str]] = {}
    for f in foes:
        key = (f["hp"], f["hp_max"], _foe_ac(f), f["name"])
        groups.setdefault(key, []).append(f["id"])
    return "; ".join(
        f"{', '.join(ids)} hp {hp}/{hp_max} AC {ac}"
        for (hp, hp_max, ac, _), ids in groups.items()
    )


def _hex_foes(table: Table, kind: str | None = None) -> tuple:
    """Foes fitted to the ring of the party's hex and to the party that stands to meet them."""
    living = sum(1 for c in table.pcs.values() if c.status != DEAD)
    ring = hexmap.distance(table.expedition.hex)
    name, count = encounters.foes(srd(), ring, living, table.rng, kind)
    return tuple(spawn(name, n) for n in range(1, count + 1))


@tool(
    "encounter",
    "Roll an encounter for the current hex: monsters fitted to how far it is from town. "
    "Refused in town or while foes stand.",
    {},
)
def _encounter(table: Table, args: dict) -> tuple[Table, str]:
    if table.expedition.hex == hexmap.TOWN_HEX:
        raise ToolError("an encounter is refused in town")
    _no_foes(table, "an encounter")
    _spend(table, ENCOUNTER, "an encounter")
    foes = _hex_foes(table)
    return _fight(table, foes, ENCOUNTER), f"encounter: {_roster(foes)}"


@tool(
    "loot",
    "Search what a defeated encounter left; the coins are shared among the living. Once per "
    "cleared encounter.",
    {},
)
def _loot(table: Table, args: dict) -> tuple[Table, str]:
    _no_foes(table, "looting")
    if table.expedition.loots < 1:
        raise ToolError("nothing left to loot")
    after, line = _pay_loot(table)
    return _put_expedition(after, loots=table.expedition.loots - 1), line


def _pay_loot(table: Table) -> tuple[Table, str]:
    tier = hexmap.max_cr(hexmap.distance(table.expedition.hex))
    total = loot.roll_cp(tier, table.rng)
    split = loot.share(table.pcs, total)
    if not (split.heirs or split.hired):
        raise ToolError("no one is alive to share the loot")
    paid = [f"loot {total} cp"]
    if split.heirs:
        paid.append(f"{split.each} cp each to {split.heirs}")
    if split.hired:
        paid.append(f"{split.half} cp each to {split.hired} hired")
    return replace(table, pcs=split.pcs), ", ".join(paid)


def _approach(table: Table, handle: str, character: Character, severity: int):
    dc = sites.dc(severity)
    result = rules.check(srd(), character, APPROACH_CHECK, table.rng, "normal", dc)
    line = _check_line(character, APPROACH_CHECK, result, dc)
    if result.success:
        return table, line
    dice_ = sites.hazard(character.level, severity)
    total = dice.roll(dice.parse(dice_), table.rng).total
    hurt = rules.take_damage(character, total)
    return _put_pc(table, handle, hurt), f"{line}; takes {total}; {_hp(hurt)}"


def _challenge(table: Table, handle: str, character: Character, severity: int):
    here = table.expedition.hex
    stored = table.hexes.get(here, {}).get("guardian")
    foes = _hex_foes(table, stored if stored in srd().monsters else None)
    item = {**table.hexes.get(here, {}), "guardian": foes[0]["name"]}
    table = replace(
        table, hexes={**table.hexes, here: item}, touched=table.touched | {here}
    )
    return _fight(table, foes, GUARDIANS), f"guardians {_roster(foes)}"


def _sanctum(table: Table, handle: str, character: Character, severity: int):
    after, line = _pay_loot(table)
    return after, f"{line}; site cleared"


def _stage(table: Table) -> int:
    """The stage to run. The sanctum opens only to a party that met the guardians this visit."""
    done = table.hexes[table.expedition.hex]["stage"]
    if done == SANCTUM and GUARDIANS not in table.expedition.spent:
        return SANCTUM - 1
    return done


def _advance(table: Table, stage: int) -> Table:
    here = table.expedition.hex
    item = {**table.hexes[here], "stage": stage}
    table = replace(
        table, hexes={**table.hexes, here: item}, touched=table.touched | {here}
    )
    if stage == len(sites.KINDS) and table.expedition.target == here:
        table = _put_expedition(table, done=True)
    return table


@tool(
    "explore",
    "Investigate, enter or search the site at the party's hex, one stage at a time: the "
    "approach (a check, with a hazard on a failure), the guardians, then the sanctum and "
    "its loot. Costs the action of the speaker's character or hireling. Refused while foes "
    "stand or where there is no site. "
    "Guardians return to a site the party walked away from.",
    {"pc": PC},
    ["pc"],
)
def _explore(table: Table, args: dict) -> tuple[Table, str]:
    handle, character = _actor(table, args)
    if all(c.status == DEAD for c in table.pcs.values() if c.hirer is None):
        raise ToolError("no player character is left alive; a hireling cannot explore")
    _no_foes(table, "exploring")
    here = table.expedition.hex
    found = sites.site(table.seed, *here) if here in table.hexes else None
    if found is None:
        raise ToolError("there is no site here")
    done = _stage(table)
    if done >= len(sites.KINDS):
        raise ToolError(f"{found.name} is already cleared")
    severity = hexmap.max_cr(hexmap.distance(here))
    run_stage = (_approach, _challenge, _sanctum)[done]
    after, line = run_stage(
        _take_action(table, handle, character), handle, character, severity
    )
    head = f"{found.name} {done + 1}/{len(sites.KINDS)} {sites.KINDS[done]}"
    line = f"{head}: {line}{ASIDE} scene: {found.stages[done]}"
    return _advance(after, done + 1), line


@tool(
    "rest",
    "A short rest for the speaker's character or hireling, spending hit dice to heal. Refused "
    "while foes stand.",
    {"pc": PC, "hit_dice": _prop("integer", "hit dice to spend, 0 or more")},
    ["pc"],
)
def _rest(table: Table, args: dict) -> tuple[Table, str]:
    handle, character = _actor(table, args)
    _no_foes(table, "a rest")
    spent = _spend(table, f"{REST}{handle}", "a rest")
    rested, result = rules.short_rest(
        srd(), character, table.rng, _int(args, "hit_dice", 0)
    )
    return (
        _put_expedition(_put_pc(table, handle, rested), spent=spent),
        f"{character.name} short rest, spent {result.spent} dice, healed {result.healed}; {_hp(rested)}",
    )


def _require_camp(table: Table, handle: str, character: Character) -> None:
    """SRD 5.1, Resting: a long rest needs at least 1 hit point and comes once in 24
    hours, which an expedition stands in for. Fighting breaks it."""
    _no_foes(table, "a long rest")
    if table.expedition.hex == hexmap.TOWN_HEX:
        raise ToolError(
            f'a long rest in town is the inn: "{table.policy.command("expedition", "end")}", '
            f'then "{table.policy.command("long", "rest")}"'
        )
    if character.hp < 1:
        raise ToolError(f"{character.name} needs at least 1 hp for a long rest")
    if handle in table.expedition.camped:
        raise ToolError(
            f"{character.name} has already taken a long rest this expedition"
        )


@tool(
    "long_rest",
    "A long rest in camp for the speaker's character or hireling: all hit points, spell "
    "slots and features back. Once per expedition for each. Refused while foes stand, at "
    "0 hit points or in town.",
    {"pc": PC},
    ["pc"],
)
def _long_rest(table: Table, args: dict) -> tuple[Table, str]:
    handle, character = _actor(table, args, (ALIVE, DYING, STABLE))
    _require_camp(table, handle, character)
    rested = rules.long_rest(srd(), character)
    camped = (*table.expedition.camped, handle)
    return (
        _put_expedition(_put_pc(table, handle, rested), camped=camped),
        f"{character.name} long rest in camp; {_hp(rested)}",
    )


@tool(
    "note_hex",
    f"Leave a note on the current hex for later expeditions, {NOTE_CHARS} characters at most.",
    {"text": _prop("string", "plain ASCII, no names or contact details")},
    ["text"],
)
def _note_hex(table: Table, args: dict) -> tuple[Table, str]:
    text = _text(args, "text")
    here = table.expedition.hex
    if here not in table.hexes:
        raise ToolError("there is no hex to note here")
    _plain(table, text, "a note", NOTE_CHARS)
    found = table.hexes[here]
    if len(found.get("notes", [])) >= MAX_NOTES:
        raise ToolError(f"the hex already has {MAX_NOTES} notes")
    updated = {**found, "notes": [*found.get("notes", []), text]}
    after = replace(
        table, hexes={**table.hexes, here: updated}, touched=table.touched | {here}
    )
    return after, f"{NOTED} {here[0]},{here[1]}{ASIDE}: {text}"


@tool(
    "end_expedition",
    "End the expedition: the party returns to town with its share of the xp.",
    {},
)
def _end_expedition(table: Table, args: dict) -> tuple[Table, str]:
    return replace(table, ending=True), "the expedition ends; the party heads home"
