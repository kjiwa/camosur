"""The town: lodging, healing, the market and the rumor board."""

import hashlib
from dataclasses import replace

from brain.west_marches import hexmap, rules
from brain.west_marches.characters import DEAD, Character, armor_class
from brain.west_marches.srd import Srd

# Fixed picks, not SRD text: the SRD slice carries no lodging, temple or buy-back figures.
INN_CP = 50
TEMPLE_CP = 500
SELL_PERCENT = 50

RUMOR_RADIUS = 6
SYLLABLES = (
    ("Ash", "Bram", "Cold", "Dun", "El", "Fen", "Grey", "Hol", "Iron", "Mar"),
    (
        "ford",
        "wick",
        "mere",
        "stead",
        "haven",
        "crest",
        "brook",
        "hollow",
        "gate",
        "moor",
    ),
)


class TownError(ValueError):
    pass


def name(seed: int) -> str:
    digest = hashlib.blake2b(f"town:{seed}".encode(), digest_size=2).digest()
    head, tail = SYLLABLES
    return head[digest[0] % len(head)] + tail[digest[1] % len(tail)]


def _require_in_town(character: Character) -> None:
    if character.status == DEAD:
        raise TownError(f"{character.name} is dead")
    if character.expedition is not None:
        raise TownError(f"{character.name} is on an expedition")


def _pay(character: Character, price: int) -> Character:
    if character.money < price:
        raise TownError(f"{character.name} cannot afford {price} cp")
    return replace(character, money=character.money - price)


def inn(srd: Srd, character: Character) -> Character:
    _require_in_town(character)
    try:
        rested = rules.long_rest(srd, character)
    except rules.RulesError as error:
        raise TownError(str(error)) from error
    return _pay(rested, INN_CP)


def temple(character: Character) -> Character:
    _require_in_town(character)
    return rules.heal(_pay(character, TEMPLE_CP), character.hp_max)


def _price(srd: Srd, item: str) -> int:
    for section in srd.equipment.values():
        if item in section:
            return section[item]["price_cp"]
    raise TownError(f"nothing in town sells {item}")


def _with_gear(srd: Srd, character: Character, gear: dict, money: int) -> Character:
    ac = armor_class(srd, character.class_, character.level, character.abilities, gear)
    return replace(character, gear=gear, money=money, ac=ac)


def _quantity(qty: int) -> None:
    if qty < 1:
        raise TownError("quantity must be at least 1")


def buy(srd: Srd, character: Character, item: str, qty: int = 1) -> Character:
    _require_in_town(character)
    _quantity(qty)
    paid = _pay(character, _price(srd, item) * qty)
    gear = {**character.gear, item: character.gear.get(item, 0) + qty}
    return _with_gear(srd, character, gear, paid.money)


def sell(srd: Srd, character: Character, item: str, qty: int = 1) -> Character:
    _require_in_town(character)
    _quantity(qty)
    held = character.gear.get(item, 0)
    if held < qty:
        raise TownError(f"{character.name} does not carry {qty} of {item}")
    gear = {**character.gear, item: held - qty}
    gear = {k: v for k, v in gear.items() if v}
    pay = _price(srd, item) * SELL_PERCENT // 100 * qty
    return _with_gear(srd, character, gear, character.money + pay)


def _hexes_by_distance() -> list:
    ring = [
        (q, r)
        for q in range(-RUMOR_RADIUS, RUMOR_RADIUS + 1)
        for r in range(-RUMOR_RADIUS, RUMOR_RADIUS + 1)
        if 0 < hexmap.distance((q, r)) <= RUMOR_RADIUS
    ]
    return sorted(ring, key=lambda h: (hexmap.distance(h), h))


def rumors(seed: int, discovered, count: int = 3) -> list[str]:
    found = [
        h
        for h in _hexes_by_distance()
        if h not in discovered and hexmap.feature(seed, *h)
    ]
    lines = []
    for h in found[:count]:
        n = hexmap.distance(h)
        unit = "hex" if n == 1 else "hexes"
        lines.append(
            f"{hexmap.feature(seed, *h)} {n} {unit} {hexmap.direction(hexmap.TOWN_HEX, h)}"
        )
    return lines
