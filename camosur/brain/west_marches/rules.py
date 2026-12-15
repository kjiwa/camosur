"""Pure rules over a Character: tests, attacks, damage, spells, death, rests and levels."""

from dataclasses import dataclass, replace
from itertools import zip_longest
from random import Random

from camosur.brain.west_marches.characters import (
    ALIVE,
    DEAD,
    DYING,
    STABLE,
    Character,
    armor_class,
    features,
    modifier,
    slots_max,
    spells_known,
    uses_max,
)
from camosur.brain.west_marches.dice import D20, Dice, d20, parse, roll
from camosur.brain.west_marches.srd import ABILITIES, Srd

SKILLS = {
    "Acrobatics": "dex",
    "Animal Handling": "wis",
    "Arcana": "int",
    "Athletics": "str",
    "Deception": "cha",
    "History": "int",
    "Insight": "wis",
    "Intimidation": "cha",
    "Investigation": "int",
    "Medicine": "wis",
    "Nature": "int",
    "Perception": "wis",
    "Performance": "cha",
    "Persuasion": "cha",
    "Religion": "int",
    "Sleight of Hand": "dex",
    "Stealth": "dex",
    "Survival": "wis",
}
DEATH_SAVE_DC = 10
DEATH_SAVES = 3
ASI_LEVEL = 4
ASI_POINTS = 2
MAX_SCORE = 20
EFFECTS = ("damage", "heal", "pool")
USABLE_FEATURES = ("Second Wind", "Action Surge", "Preserve Life")
USE_POOL = {"Preserve Life": "Channel Divinity"}


class RulesError(ValueError):
    pass


@dataclass(frozen=True)
class Check:
    what: str
    rolls: tuple
    kept: int
    bonus: int
    total: int
    dc: int | None
    success: bool | None


@dataclass(frozen=True)
class Attack:
    rolls: tuple
    kept: int
    bonus: int
    total: int
    ac: int
    hit: bool
    crit: bool


@dataclass(frozen=True)
class Damage:
    rolls: tuple
    total: int
    damage_type: str


@dataclass(frozen=True)
class Rider:
    save: Check
    damage: Damage


@dataclass(frozen=True)
class MonsterAttack:
    attack: Attack
    damage: Damage | None
    rider: Rider | None = None


@dataclass(frozen=True)
class Cast:
    spell: str
    slot: int
    effect: str | None
    attacks: tuple
    rolls: tuple
    total: int
    dc: int | None


@dataclass(frozen=True)
class DeathSave:
    roll: int
    successes: int
    failures: int


@dataclass(frozen=True)
class Rest:
    healed: int
    spent: int
    rolls: tuple


@dataclass(frozen=True)
class FeatureUse:
    feature: str
    healed: int
    rolls: tuple


def proficiency(srd: Srd, character: Character) -> int:
    return srd.xp["proficiency"][character.level - 1]


def _roll_d20(srd: Srd, character: Character, rng: Random, mode: str) -> D20:
    result = d20(rng, mode)
    if result.kept != 1 or not srd.races[character.race].get("lucky"):
        return result
    rolls = list(result.rolls)
    rolls[rolls.index(1)] = rng.randint(1, 20)
    kept = min(rolls) if mode == "disadvantage" else max(rolls)
    return D20(tuple(rolls), kept)


def _test(srd, character, what, ability, level, rng, mode, dc):
    bonus = modifier(character.abilities[ability]) + level * proficiency(srd, character)
    result = _roll_d20(srd, character, rng, mode)
    total = result.kept + bonus
    success = None if dc is None else total >= dc
    return Check(what, result.rolls, result.kept, bonus, total, dc, success)


def _skill_level(srd: Srd, character: Character, skill: str) -> int:
    known = srd.classes[character.class_]["skills"] + srd.races[character.race].get(
        "skills", []
    )
    if skill not in known:
        return 0
    expert = [
        s
        for f in features(srd, character.class_, character.level)
        for s in f.get("expertise", [])
    ]
    return 2 if skill in expert else 1


def check(srd, character, what, rng, mode="normal", dc=None) -> Check:
    if what in ABILITIES:
        return _test(srd, character, what, what, 0, rng, mode, dc)
    if what not in SKILLS:
        raise RulesError(f"unknown check {what!r}: use an ability or a skill")
    level = _skill_level(srd, character, what)
    return _test(srd, character, what, SKILLS[what], level, rng, mode, dc)


def save(srd, character, ability, rng, mode="normal", dc=None) -> Check:
    if ability not in ABILITIES:
        raise RulesError(f"unknown ability {ability!r}: use {', '.join(ABILITIES)}")
    proficient = ability in srd.classes[character.class_]["saves"]
    return _test(srd, character, ability, ability, int(proficient), rng, mode, dc)


def crit_range(srd: Srd, character: Character) -> int:
    ranges = [
        f["crit_range"]
        for f in features(srd, character.class_, character.level)
        if "crit_range" in f
    ]
    return min(ranges, default=20)


def attacks_per_action(srd: Srd, character: Character) -> int:
    counts = [
        f["attacks"]
        for f in features(srd, character.class_, character.level)
        if "attacks" in f
    ]
    return max(counts, default=1)


def _resolve(d: D20, bonus: int, ac: int, crit_at: int) -> Attack:
    crit = d.kept >= crit_at
    total = d.kept + bonus
    hit = crit or (d.kept != 1 and total >= ac)
    return Attack(d.rolls, d.kept, bonus, total, ac, hit, crit)


def _weapon(srd: Srd, character: Character, name: str) -> dict:
    if name not in srd.equipment["weapons"]:
        raise RulesError(f"unknown weapon {name!r}")
    if name not in character.gear:
        raise RulesError(f"{character.name} does not carry {name}")
    return srd.equipment["weapons"][name]


def _weapon_modifier(character: Character, weapon: dict) -> int:
    strength = modifier(character.abilities["str"])
    dexterity = modifier(character.abilities["dex"])
    if "finesse" in weapon["properties"]:
        return max(strength, dexterity)
    return strength if weapon["kind"] == "melee" else dexterity


def _weapon_proficient(srd: Srd, character: Character, name: str, weapon: dict) -> bool:
    trained = srd.classes[character.class_]["weapons"] + srd.races[character.race].get(
        "weapons", []
    )
    return name in trained or weapon["category"] in trained


def attack(srd, character, weapon_name, rng, ac, mode="normal") -> Attack:
    weapon = _weapon(srd, character, weapon_name)
    bonus = _weapon_modifier(character, weapon)
    if _weapon_proficient(srd, character, weapon_name, weapon):
        bonus += proficiency(srd, character)
    d = _roll_d20(srd, character, rng, mode)
    return _resolve(d, bonus, ac, crit_range(srd, character))


def _roll_dice(notation: str, rng: Random, crit: bool = False):
    dice = parse(notation)
    return roll(Dice(dice.count * (2 if crit else 1), dice.sides, dice.bonus), rng)


def has_sneak_attack(srd: Srd, character: Character) -> bool:
    return any(
        "dice_by_level" in f for f in features(srd, character.class_, character.level)
    )


def _sneak_dice(srd: Srd, character: Character) -> str:
    for feature in features(srd, character.class_, character.level):
        if "dice_by_level" in feature:
            return feature["dice_by_level"][character.level - 1]
    raise RulesError(f"{character.name} has no Sneak Attack")


def damage(srd, character, weapon_name, rng, crit=False, sneak=False) -> Damage:
    weapon = _weapon(srd, character, weapon_name)
    base = _roll_dice(weapon["dice"], rng, crit)
    rolls, total = base.rolls, base.total + _weapon_modifier(character, weapon)
    if sneak:
        extra = _roll_dice(_sneak_dice(srd, character), rng, crit)
        rolls, total = rolls + extra.rolls, total + extra.total
    return Damage(rolls, max(0, total), weapon["damage_type"])


def _rider(srd, extra, target, rng) -> Rider:
    saved = save(srd, target, extra["save"], rng, dc=extra["dc"])
    rolled = _roll_dice(extra["dice"], rng)
    total = rolled.total
    if saved.success:
        total = total // 2 if extra.get("half") else 0
    return Rider(saved, Damage(rolled.rolls, total, extra["damage_type"]))


def monster_attack(
    srd, monster_name, attack_name, target, rng, mode="normal"
) -> MonsterAttack:
    monster = srd.monsters[monster_name]
    found = [a for a in monster["attacks"] if a["name"] == attack_name]
    if not found:
        raise RulesError(f"{monster_name} has no attack {attack_name!r}")
    spec = found[0]
    result = _resolve(d20(rng, mode), spec["to_hit"], target.ac, 20)
    if not result.hit:
        return MonsterAttack(result, None)
    rolled = _roll_dice(spec["dice"], rng, result.crit)
    damage = Damage(rolled.rolls, max(0, rolled.total), spec["damage_type"])
    extra = spec.get("extra")
    return MonsterAttack(
        result, damage, _rider(srd, extra, target, rng) if extra else None
    )


def monster_save(srd, monster_name, ability, dc, rng, mode="normal") -> Check:
    if ability not in ABILITIES:
        raise RulesError(f"unknown ability {ability!r}: use {', '.join(ABILITIES)}")
    if monster_name not in srd.monsters:
        raise RulesError(f"unknown monster {monster_name!r}")
    bonus = modifier(srd.monsters[monster_name]["abilities"][ability])
    result = d20(rng, mode)
    total = result.kept + bonus
    return Check(ability, result.rolls, result.kept, bonus, total, dc, total >= dc)


def take_damage(character: Character, amount: int, crit: bool = False) -> Character:
    if character.status == DEAD or amount <= 0:
        return character
    if character.hp > 0:
        if amount < character.hp:
            return replace(character, hp=character.hp - amount)
        if amount - character.hp >= character.hp_max:
            return replace(character, hp=0, status=DEAD)
        return replace(
            character, hp=0, status=DYING, death_successes=0, death_failures=0
        )
    if amount >= character.hp_max:
        return replace(character, status=DEAD)
    failures = (0 if character.status == STABLE else character.death_failures) + (
        2 if crit else 1
    )
    status = DEAD if failures >= DEATH_SAVES else DYING
    successes = 0 if character.status == STABLE else character.death_successes
    return replace(
        character, status=status, death_failures=failures, death_successes=successes
    )


def _revived(character: Character) -> Character:
    return replace(character, status=ALIVE, death_successes=0, death_failures=0)


def heal(character: Character, amount: int) -> Character:
    if character.status == DEAD or amount <= 0:
        return character
    hp = min(character.hp_max, character.hp + amount)
    return replace(_revived(character), hp=hp)


def brought_home(character: Character) -> Character:
    # SRD 5.1 "Stabilizing a Creature": first aid stabilizes, then 1 hp after 1d4 hours.
    if character.status not in (DYING, STABLE):
        return character
    return replace(_revived(character), hp=1)


def death_save(character: Character, rng: Random) -> tuple[Character, DeathSave]:
    if character.status != DYING:
        raise RulesError(f"{character.name} is not dying")
    natural = d20(rng).kept
    successes, failures = character.death_successes, character.death_failures
    if natural == 20:
        return replace(_revived(character), hp=1), DeathSave(natural, 0, 0)
    if natural == 1:
        failures += 2
    elif natural >= DEATH_SAVE_DC:
        successes += 1
    else:
        failures += 1
    status = DYING
    if failures >= DEATH_SAVES:
        status = DEAD
    elif successes >= DEATH_SAVES:
        status = STABLE
    updated = replace(
        character, status=status, death_successes=successes, death_failures=failures
    )
    return updated, DeathSave(natural, successes, failures)


def _usable(srd: Srd, character: Character, name: str) -> dict:
    found = [
        f for f in features(srd, character.class_, character.level) if f["name"] == name
    ]
    if name not in USABLE_FEATURES or not found:
        raise RulesError(f"{character.name} has no usable feature {name!r}")
    return found[0]


def _spend_use(character: Character, name: str) -> Character:
    if character.uses.get(name, 0) < 1:
        raise RulesError(f"{character.name} has no {name} use left")
    return replace(character, uses={**character.uses, name: character.uses[name] - 1})


def _preserve_life(feature, user: Character, target: Character | None):
    """Heals up to `heal_per_level` a level, never above half the receiver's maximum."""
    receiver = target or user
    if receiver.status == DEAD:
        raise RulesError(f"{receiver.name} is dead")
    room = receiver.hp_max // 2 - receiver.hp
    if room <= 0:
        raise RulesError(f"{receiver.name} is above half hit points")
    amount = min(feature["heal_per_level"] * user.level, room)
    healed = heal(receiver, amount)
    used = FeatureUse("Preserve Life", amount, ())
    return (healed, None, used) if target is None else (user, healed, used)


def use_feature(
    srd, character, name, rng, target=None
) -> tuple[Character, Character | None, FeatureUse]:
    """The user after the use, the healed target when it is another character, and what
    happened. Preserve Life without a `target` heals the user."""
    feature = _usable(srd, character, name)
    spent = _spend_use(character, USE_POOL.get(name, name))
    if name == "Preserve Life":
        return _preserve_life(feature, spent, target)
    if name == "Action Surge":
        return spent, None, FeatureUse(name, 0, ())
    rolled = _roll_dice(feature["dice"], rng)
    healed = heal(spent, rolled.total + character.level)
    return healed, None, FeatureUse(name, healed.hp - spent.hp, rolled.rolls)


def _caster_ability(srd: Srd, character: Character) -> str:
    caster = srd.classes[character.class_].get("spellcasting")
    return caster["ability"] if caster else "int"


def _spend_slot(character: Character, spell: dict, slot: int) -> list[int]:
    if slot < spell["level"] or slot > len(character.slots):
        raise RulesError(
            f"slot level {slot} cannot cast a level {spell['level']} spell"
        )
    if character.slots[slot - 1] < 1:
        raise RulesError(f"{character.name} has no level {slot} slot left")
    slots = list(character.slots)
    slots[slot - 1] -= 1
    return slots


def _effect_dice(spell: dict, key: str, level: int, slot: int) -> Dice:
    dice = parse(spell[key])
    scaling = spell.get("cantrip_scaling", {})
    reached = [int(at) for at in scaling if int(at) <= level]
    if key == "damage" and reached:
        dice = parse(scaling[str(max(reached))])
    if "upcast" in spell and slot > spell["level"]:
        more = parse(spell["upcast"])
        dice = Dice(
            dice.count + more.count * (slot - spell["level"]), dice.sides, dice.bonus
        )
    return dice


def _projectiles(spell: dict, slot: int) -> int:
    extra = spell.get("upcast_projectiles", 0) * max(0, slot - spell["level"])
    return spell.get("projectiles", 1) + extra


def _roll_effect(srd, character, spell, key, slot, ac, rng, mode):
    dice = _effect_dice(spell, key, character.level, slot)
    bonus = proficiency(srd, character) + modifier(
        character.abilities[_caster_ability(srd, character)]
    )
    attacks, rolls, total = [], [], 0
    for _ in range(_projectiles(spell, slot)):
        crit = False
        if "attack" in spell:
            if ac is None:
                raise RulesError("a spell attack needs the target ac")
            hit = _resolve(_roll_d20(srd, character, rng, mode), bonus, ac, 20)
            attacks.append(hit)
            if not hit.hit:
                continue
            crit = hit.crit
        rolled = roll(
            Dice(dice.count * (2 if crit else 1), dice.sides, dice.bonus), rng
        )
        rolls.extend(rolled.rolls)
        total += rolled.total
    return tuple(attacks), tuple(rolls), total


def _spell_bonus(
    srd: Srd, character: Character, spell: dict, key: str, slot: int
) -> int:
    bonus = 0
    if spell.get("adds_modifier"):
        bonus += modifier(character.abilities[_caster_ability(srd, character)])
    if key == "heal" and slot > 0:
        for feature in features(srd, character.class_, character.level):
            bonus += feature.get("heal_bonus", 0) + (
                slot if "heal_bonus" in feature else 0
            )
    return bonus


def cast(
    srd, character, spell_name, rng, ac=None, slot=None, mode="normal"
) -> tuple[Character, Cast]:
    if spell_name not in character.spells:
        raise RulesError(f"{character.name} does not know {spell_name}")
    spell = srd.spells[spell_name]
    slot = spell["level"] if slot is None or spell["level"] == 0 else slot
    slots = (
        _spend_slot(character, spell, slot)
        if spell["level"] > 0
        else list(character.slots)
    )
    dc = None
    if "save" in spell:
        dc = (
            8
            + proficiency(srd, character)
            + modifier(character.abilities[_caster_ability(srd, character)])
        )
    key = next((k for k in EFFECTS if k in spell), None)
    attacks, rolls, total = (), (), 0
    if key:
        attacks, rolls, total = _roll_effect(
            srd, character, spell, key, slot, ac, rng, mode
        )
        if not attacks or any(hit.hit for hit in attacks):
            total += _spell_bonus(srd, character, spell, key, slot)
    return replace(character, slots=slots), Cast(
        spell_name, slot, key, attacks, rolls, total, dc
    )


def _require_resting(character: Character) -> None:
    if character.status in (DYING, DEAD):
        raise RulesError(f"{character.name} cannot rest while {character.status}")


def _arcane_recovery(srd: Srd, character: Character) -> tuple[list[int], dict]:
    feature = next(
        (
            f
            for f in features(srd, character.class_, character.level)
            if "recover_divisor" in f
        ),
        None,
    )
    if feature is None or character.uses.get(feature["name"], 0) < 1:
        return character.slots, character.uses
    budget = -(-character.level // feature["recover_divisor"])
    slots = list(character.slots)
    for index in reversed(range(min(len(slots), feature["recover_max_slot"]))):
        while budget >= index + 1 and slots[index] < character.slots_max[index]:
            slots[index] += 1
            budget -= index + 1
    if slots == character.slots:
        return character.slots, character.uses
    return slots, {
        **character.uses,
        feature["name"]: character.uses[feature["name"]] - 1,
    }


def _short_uses(srd: Srd, character: Character, uses: dict) -> dict:
    refreshed = {
        f["name"]: f["uses"]
        for f in features(srd, character.class_, character.level)
        if f.get("recharge") == "short"
    }
    return {**uses, **refreshed}


def short_rest(srd, character, rng, spend=0) -> tuple[Character, Rest]:
    _require_resting(character)
    if spend < 0:
        raise RulesError("spend must be zero or more hit dice")
    count = min(spend, character.hit_dice)
    die = srd.classes[character.class_]["hit_die"]
    con = modifier(character.abilities["con"])
    rolls = tuple(rng.randint(1, die) for _ in range(count))
    healed = min(character.hp_max - character.hp, sum(max(0, r + con) for r in rolls))
    slots, uses = _arcane_recovery(srd, character)
    rested = replace(
        _revived(character) if healed else character,
        hp=character.hp + healed,
        hit_dice=character.hit_dice - count,
        slots=slots,
        uses=_short_uses(srd, character, uses),
    )
    return rested, Rest(healed, count, rolls)


def long_rest(srd: Srd, character: Character) -> Character:
    _require_resting(character)
    return replace(
        character,
        hp=character.hp_max,
        hit_dice=min(
            character.level, character.hit_dice + max(1, character.level // 2)
        ),
        slots=list(character.slots_max),
        uses=uses_max(srd, character.class_, character.level),
        status=ALIVE,
        death_successes=0,
        death_failures=0,
    )


def level_for(srd: Srd, xp: int) -> int:
    return sum(xp >= threshold for threshold in srd.xp["thresholds"])


def _improve(srd: Srd, character: Character) -> dict:
    scores = dict(character.abilities)
    points = ASI_POINTS
    for key in srd.classes[character.class_]["abilities"]:
        take = min(points, MAX_SCORE - scores[key])
        scores[key] += take
        points -= take
    return scores


def _level_up(srd: Srd, character: Character) -> Character:
    level = character.level + 1
    scores = _improve(srd, character) if level == ASI_LEVEL else character.abilities
    die = srd.classes[character.class_]["hit_die"]
    con = modifier(scores["con"])
    gain = max(1, die // 2 + 1 + con) + srd.races[character.race].get("hp_per_level", 0)
    gain += (con - modifier(character.abilities["con"])) * character.level
    maximum = slots_max(srd, character.class_, level)
    slots = [
        now + new - old
        for now, new, old in zip_longest(
            character.slots, maximum, character.slots_max, fillvalue=0
        )
    ]
    known = [
        s
        for s in spells_known(srd, character.class_, level)
        if s not in character.spells
    ]
    return replace(
        character,
        level=level,
        abilities=scores,
        hp=character.hp + gain,
        hp_max=character.hp_max + gain,
        ac=armor_class(srd, character.class_, level, scores, character.gear),
        hit_dice=character.hit_dice + 1,
        slots=slots,
        slots_max=maximum,
        spells=character.spells + known,
        uses={**uses_max(srd, character.class_, level), **character.uses},
    )


def gain_xp(srd: Srd, character: Character, amount: int) -> Character:
    gained = replace(character, xp=character.xp + amount)
    while gained.level < level_for(srd, gained.xp):
        gained = _level_up(srd, gained)
    return gained
