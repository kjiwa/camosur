"""The SRD slice: 5.1 rules and 5.2.1 encounter budgets, loaded from JSON and validated against schemas and cross-references."""

import json
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from camosur.brain.west_marches.dice import SIDES, DiceError, parse

SRD_DIR = Path(__file__).parent / "srd"
ABILITIES = ("str", "dex", "con", "int", "wis", "cha")
LEVELS = 5
SPELL_CLASSES = ("Cleric", "Wizard")
DAMAGE_TYPES = (
    "acid",
    "bludgeoning",
    "cold",
    "fire",
    "force",
    "lightning",
    "necrotic",
    "piercing",
    "poison",
    "radiant",
    "slashing",
    "thunder",
)


class SrdError(ValueError):
    pass


def _fail(at, problem):
    raise SrdError(f"{at}: {problem}")


def _is(kind, label):
    def check(at, value):
        if not isinstance(value, kind) or isinstance(value, bool) and kind is not bool:
            _fail(at, f"expected {label}")

    return check


_text = _is(str, "text")
_flag = _is(bool, "true or false")


def _int(low, high):
    def check(at, value):
        _is(int, "an integer")(at, value)
        if not low <= value <= high:
            _fail(at, f"expected {low} to {high}")

    return check


def _one_of(*options):
    def check(at, value):
        if value not in options:
            _fail(at, f"expected one of {', '.join(map(str, options))}")

    return check


def _dice(at, value):
    _text(at, value)
    try:
        parse(value)
    except DiceError as error:
        _fail(at, str(error))


def _list_of(check, size=None):
    def run(at, value):
        _is(list, "a list")(at, value)
        if size is not None and len(value) != size:
            _fail(at, f"expected {size} items")
        for index, item in enumerate(value):
            check(f"{at}.{index}", item)

    return run


def _table_of(check, keys=None):
    def run(at, value):
        _is(dict, "an object")(at, value)
        for key, item in value.items():
            if keys is not None:
                _one_of(*keys)(f"{at}.{key}", key)
            check(f"{at}.{key}", item)

    return run


def _object(required, optional=None):
    optional = optional or {}

    def run(at, value):
        _is(dict, "an object")(at, value)
        for key in value:
            if key not in required and key not in optional:
                _fail(f"{at}.{key}", "unknown field")
        for key, check in required.items():
            if key not in value:
                _fail(f"{at}.{key}", "missing")
            check(f"{at}.{key}", value[key])
        for key, check in optional.items():
            if key in value:
                check(f"{at}.{key}", value[key])

    return run


_ability = _one_of(*ABILITIES)
_damage_type = _one_of(*DAMAGE_TYPES)
_names = _list_of(_text)
_level = _int(1, LEVELS)
_cp = _int(0, 10_000_000)

_FEATURE = _object(
    {"name": _text, "level": _level},
    {
        "dice": _dice,
        "dice_by_level": _list_of(_dice, LEVELS),
        "plus_level": _flag,
        "uses": _int(1, 9),
        "recharge": _one_of("short", "long"),
        "crit_range": _int(2, 20),
        "ac_bonus": _int(1, 5),
        "attacks": _int(2, 4),
        "expertise": _names,
        "armor": _names,
        "heal_bonus": _int(1, 9),
        "heal_per_level": _int(1, 9),
        "cr": _text,
        "recover_divisor": _int(2, 4),
        "recover_max_slot": _int(1, 9),
        "protected_base": _int(1, 9),
    },
)

_SPELLCASTING = _object(
    {
        "ability": _ability,
        "slots": _list_of(_list_of(_int(1, 9)), LEVELS),
        "cantrips": _list_of(_int(0, 9), LEVELS),
        "spells": _list_of(_names, LEVELS),
    }
)

_CLASSES = _table_of(
    _object(
        {
            "hit_die": _one_of(*SIDES),
            "abilities": _list_of(_ability, len(ABILITIES)),
            "saves": _list_of(_ability, 2),
            "armor": _names,
            "weapons": _names,
            "skills": _names,
            "gear": _list_of(_object({"item": _text, "qty": _int(1, 99)})),
            "features": _list_of(_FEATURE),
        },
        {"spellcasting": _SPELLCASTING},
    )
)

_RACES = _table_of(
    _object(
        {"abilities": _table_of(_int(1, 2), ABILITIES), "speed": _int(20, 40)},
        {
            "darkvision": _int(0, 120),
            "skills": _names,
            "weapons": _names,
            "hp_per_level": _int(1, 2),
            "lucky": _flag,
            "wizard_cantrips": _int(1, 2),
        },
    )
)

_WEAPON = _object(
    {
        "category": _one_of("simple", "martial"),
        "kind": _one_of("melee", "ranged"),
        "price_cp": _cp,
        "dice": _dice,
        "damage_type": _damage_type,
        "properties": _names,
    },
    {"versatile": _dice, "range": _list_of(_int(5, 1000), 2)},
)

_ARMOR = _object(
    {
        "category": _one_of("light", "medium", "heavy"),
        "price_cp": _cp,
        "ac": _int(10, 20),
        "dex": _flag,
        "dex_cap": lambda at, value: value is None or _int(0, 5)(at, value),
        "strength": lambda at, value: value is None or _int(1, 20)(at, value),
        "stealth_disadvantage": _flag,
    }
)

_SHIELD = _object(
    {"category": _one_of("shield"), "price_cp": _cp, "ac_bonus": _int(1, 5)}
)

_GEAR = _table_of(_object({"price_cp": _cp}, {"heal": _dice}))


def _armor_or_shield(at, value):
    _is(dict, "an object")(at, value)
    (_SHIELD if value.get("category") == "shield" else _ARMOR)(at, value)


_EQUIPMENT = _object(
    {
        "weapons": _table_of(_WEAPON),
        "armor": _table_of(_armor_or_shield),
        "gear": _GEAR,
    }
)

_SPELL = _object(
    {
        "level": _int(0, 3),
        "school": _text,
        "classes": _list_of(_one_of(*SPELL_CLASSES)),
        "casting_time": _text,
        "range": _text,
        "duration": _text,
        "concentration": _flag,
        "ritual": _flag,
    },
    {
        "attack": _one_of("melee", "ranged"),
        "save": _ability,
        "on_save": _one_of("half", "none"),
        "damage": _dice,
        "damage_type": _damage_type,
        "heal": _dice,
        "adds_modifier": _flag,
        "upcast": _dice,
        "projectiles": _int(2, 9),
        "upcast_projectiles": _int(1, 3),
        "pool": _dice,
        "cantrip_scaling": _table_of(
            _dice, [str(level) for level in range(2, LEVELS + 1)]
        ),
        "ac_bonus": _int(1, 5),
        "base_ac": _int(10, 20),
        "revive_hp": _int(1, 9),
    },
)

_ATTACK = _object(
    {
        "name": _text,
        "kind": _one_of("melee", "ranged"),
        "to_hit": _int(-5, 20),
        "dice": _dice,
        "damage_type": _damage_type,
    },
    {
        "extra": _object(
            {
                "dice": _dice,
                "damage_type": _damage_type,
                "save": _ability,
                "dc": _int(1, 30),
            },
            {"half": _flag},
        )
    },
)

_MONSTER = _object(
    {
        "size": _one_of("Tiny", "Small", "Medium", "Large", "Huge", "Gargantuan"),
        "type": _text,
        "ac": _int(1, 30),
        "hp": _int(1, 999),
        "hp_dice": _dice,
        "speed": _int(0, 120),
        "abilities": _object({key: _int(1, 30) for key in ABILITIES}),
        "attacks": _list_of(_ATTACK),
        "cr": _text,
        "xp": _int(0, 200_000),
    },
    {
        "multiattack": _names,
        "vulnerabilities": _list_of(_damage_type),
        "immunities": _list_of(_damage_type),
    },
)

_XP = _object(
    {
        "thresholds": _list_of(_int(0, 1_000_000), LEVELS),
        "proficiency": _list_of(_int(2, 6), LEVELS),
    }
)

_XP_BUDGET = _list_of(_int(1, 100_000), LEVELS)

_ENCOUNTERS = _object(
    {"budget": _object({"low": _XP_BUDGET, "moderate": _XP_BUDGET, "high": _XP_BUDGET})}
)

_SCHEMAS = {
    "classes": _CLASSES,
    "races": _RACES,
    "equipment": _EQUIPMENT,
    "spells": _table_of(_SPELL),
    "monsters": _table_of(_MONSTER),
    "xp": _XP,
    "encounters": _ENCOUNTERS,
}


def _read(directory, name):
    path = Path(directory) / f"{name}.json"
    try:
        data = json.loads(path.read_text(encoding="ascii"))
    except OSError:
        _fail(f"{name}.json", "missing or unreadable")
    except ValueError as error:
        _fail(f"{name}.json", f"not ASCII JSON: {error}")
    _SCHEMAS[name](f"{name}.json", data)
    return data


def _check_hp(data):
    for name, monster in data["monsters"].items():
        dice = parse(monster["hp_dice"])
        average = (dice.count * (dice.sides + 1) + 2 * dice.bonus) // 2
        if average != monster["hp"]:
            _fail(
                f"monsters.json.{name}.hp",
                f"{monster['hp']} is not the average of {monster['hp_dice']}",
            )


def _check_monster_refs(data):
    for name, monster in data["monsters"].items():
        attacks = {attack["name"] for attack in monster["attacks"]}
        for index, used in enumerate(monster.get("multiattack", [])):
            if used not in attacks:
                _fail(
                    f"monsters.json.{name}.multiattack.{index}",
                    f"unknown attack {used!r}",
                )


def _check_weapons(data):
    weapons = data["equipment"]["weapons"]
    for name, weapon in weapons.items():
        has = "versatile" in weapon["properties"]
        if has != ("versatile" in weapon):
            _fail(
                f"equipment.json.weapons.{name}.versatile",
                "versatile property and damage disagree",
            )
    for name, race in data["races"].items():
        for index, weapon in enumerate(race.get("weapons", [])):
            if weapon not in weapons:
                _fail(
                    f"races.json.{name}.weapons.{index}", f"unknown weapon {weapon!r}"
                )


def _check_class_gear(data):
    equipment = data["equipment"]
    known = set(equipment["weapons"]) | set(equipment["armor"]) | set(equipment["gear"])
    categories = {"simple", "martial"}
    for name, class_ in data["classes"].items():
        for index, entry in enumerate(class_["gear"]):
            if entry["item"] not in known:
                _fail(
                    f"classes.json.{name}.gear.{index}.item",
                    f"unknown item {entry['item']!r}",
                )
        for index, weapon in enumerate(class_["weapons"]):
            if weapon not in categories and weapon not in equipment["weapons"]:
                _fail(
                    f"classes.json.{name}.weapons.{index}", f"unknown weapon {weapon!r}"
                )


def _check_class_spells(data):
    spells = data["spells"]
    for name, class_ in data["classes"].items():
        caster = class_.get("spellcasting")
        if caster:
            _check_spell_lists(spells, name, caster)


def _check_spell_lists(spells, class_name, caster):
    at = f"classes.json.{class_name}.spellcasting"
    for level, known in enumerate(caster["spells"], 1):
        for index, spell in enumerate(known):
            here = f"{at}.spells.{level - 1}.{index}"
            if spell not in spells:
                _fail(here, f"unknown spell {spell!r}")
            if class_name not in spells[spell]["classes"]:
                _fail(here, f"{spell!r} is not a {class_name} spell")
            if spells[spell]["level"] > len(caster["slots"][level - 1]):
                _fail(here, f"{spell!r} is above the level {level} slots")
        cantrips = sum(spells[spell]["level"] == 0 for spell in known)
        if cantrips != caster["cantrips"][level - 1]:
            _fail(
                f"{at}.cantrips.{level - 1}",
                f"{cantrips} cantrips listed for level {level}",
            )


@dataclass(frozen=True)
class Srd:
    classes: dict
    races: dict
    equipment: dict
    spells: dict
    monsters: dict
    xp: dict
    encounters: dict

    @classmethod
    def load(cls, directory: str | Path) -> "Srd":
        data = {name: _read(directory, name) for name in _SCHEMAS}
        _check_hp(data)
        _check_monster_refs(data)
        _check_weapons(data)
        _check_class_gear(data)
        _check_class_spells(data)
        return cls(**data)

    def monster_xp(self, cr: int | Fraction) -> int:
        """The xp of the monsters of challenge rating `cr`."""
        for monster in self.monsters.values():
            if Fraction(monster["cr"]) == cr:
                return monster["xp"]
        raise SrdError(f"no monster has CR {cr}")
