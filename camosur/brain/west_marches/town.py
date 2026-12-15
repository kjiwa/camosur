"""The town: lodging, healing, the market, the rumor board and the contract board."""

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from camosur.brain.west_marches import hexmap, loot, rules, sites
from camosur.brain.west_marches.characters import DEAD, Character, armor_class, build
from camosur.brain.west_marches.srd import Srd

# Fixed picks, not SRD text: the SRD slice carries no lodging, temple or buy-back figures.
INN_CP = 50
TEMPLE_CP = 500
SELL_PERCENT = 50
# SRD 5.2.1 page 102: a skilled hireling, 2 GP a day; one expedition is priced as one day.
HIRELING_CP = 200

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


def require_home(character: Character) -> None:
    if character.expedition is not None:
        raise TownError(
            f"{character.name} is on expedition {character.expedition}; "
            "the town waits until the party returns"
        )


def _require_in_town(character: Character) -> None:
    require_home(character)
    if character.status == DEAD:
        raise TownError(f"{character.name} is dead")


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


def hire(
    srd: Srd, hirer: Character, handle: str, name: str, class_: str
) -> tuple[Character, Character]:
    """The hirer after paying the wage and the Human hireling of the hirer's level."""
    _require_in_town(hirer)
    paid = _pay(hirer, HIRELING_CP)
    sheet = build(srd, name, "Human", class_)
    leveled = rules.gain_xp(srd, sheet, srd.xp["thresholds"][hirer.level - 1])
    return paid, replace(leveled, xp=0, money=0, hirer=handle)


def refund(character: Character, count: int) -> Character:
    return replace(character, money=character.money + HIRELING_CP * count)


def _hexes_by_distance() -> list:
    ring = [
        (q, r)
        for q in range(-RUMOR_RADIUS, RUMOR_RADIUS + 1)
        for r in range(-RUMOR_RADIUS, RUMOR_RADIUS + 1)
        if 0 < hexmap.distance((q, r)) <= RUMOR_RADIUS
    ]
    return sorted(ring, key=lambda h: (hexmap.distance(h), h))


def _features(seed: int, wanted: Callable[[tuple], bool]) -> list:
    return [h for h in _hexes_by_distance() if hexmap.feature(seed, *h) and wanted(h)]


def rumors(seed: int, discovered, count: int = 3) -> list[str]:
    found = _features(seed, lambda h: h not in discovered)
    return [f"{hexmap.feature(seed, *h)} {hexmap.bearing(h)}" for h in found[:count]]


def contract_goal(site: str) -> str:
    return f"Clear the {site}"


@dataclass(frozen=True)
class Contract:
    hex: tuple
    site: str
    bearing: str

    @property
    def goal(self) -> str:
        return contract_goal(self.site)


@dataclass(frozen=True)
class Bounty:
    xp: int
    cp: int


def board(seed: int, discovered: Mapping, taken: set, count: int = 3) -> list[Contract]:
    """The nearest sites not cleared and not the target of an open expedition."""

    def open_(h: tuple) -> bool:
        return h not in taken and not sites.cleared(discovered.get(h))

    return [
        Contract(h, sites.site(seed, *h).name, hexmap.bearing(h))
        for h in _features(seed, open_)[:count]
    ]


def bounty(srd: Srd, hex_: tuple) -> Bounty:
    """What clearing the site at `hex_` pays: the SRD xp of the ring's CR ceiling and the
    mean of the ring's loot roll."""
    tier = hexmap.max_cr(hexmap.distance(hex_))
    return Bounty(srd.monster_xp(tier), loot.mean_cp(tier))


def bounty_text(paid: Bounty) -> str:
    return f"bounty {paid.xp} xp and {paid.cp} cp"


def terms(srd: Srd, target: tuple, origin: tuple = hexmap.TOWN_HEX) -> str:
    """Where the contract's site lies from `origin` and what clearing it pays."""
    return f"{hexmap.bearing(target, origin)}, {bounty_text(bounty(srd, target))}"
