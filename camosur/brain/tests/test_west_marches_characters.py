import json

import pytest

from camosur.brain.west_marches.characters import (
    START_MONEY_CP,
    Character,
    CharacterError,
    build,
    modifier,
)
from camosur.brain.west_marches.srd import SRD_DIR, Srd

srd = Srd.load(SRD_DIR)
PAIRS = [(race, class_) for race in srd.races for class_ in srd.classes]


@pytest.mark.parametrize(("race", "class_"), PAIRS)
def test_every_pair_builds_a_legal_level_one_sheet(race, class_):
    sheet = build(srd, "Ada", race, class_)
    class_data, race_data = srd.classes[class_], srd.races[race]
    assert sorted(sheet.abilities.values()) == sorted(
        score + race_data["abilities"].get(key, 0)
        for key, score in zip(
            class_data["abilities"], (15, 14, 13, 12, 10, 8), strict=True
        )
    )
    assert sheet.abilities[class_data["abilities"][0]] >= 15
    assert (sheet.level, sheet.xp, sheet.status) == (1, 0, "alive")
    assert (
        sheet.hp
        == sheet.hp_max
        == (
            class_data["hit_die"]
            + modifier(sheet.abilities["con"])
            + race_data.get("hp_per_level", 0)
        )
    )
    assert sheet.hit_dice == 1
    assert sheet.money == START_MONEY_CP
    assert sheet.ac >= 10
    assert set(sheet.gear) == {entry["item"] for entry in class_data["gear"]}
    caster = class_data.get("spellcasting")
    assert sheet.slots == sheet.slots_max == (caster["slots"][0] if caster else [])
    assert all(name in srd.spells for name in sheet.spells)
    assert (sheet.death_successes, sheet.death_failures, sheet.expedition) == (
        0,
        0,
        None,
    )


def test_known_sheets():
    fighter = build(srd, "Ada", "Human", "Fighter")
    assert fighter.abilities == {
        "str": 16,
        "con": 15,
        "dex": 14,
        "wis": 13,
        "cha": 11,
        "int": 9,
    }
    assert (fighter.hp, fighter.ac) == (12, 19)
    assert fighter.uses == {"Second Wind": 1}
    rogue = build(srd, "Bo", "Lightfoot Halfling", "Rogue")
    assert (rogue.abilities["dex"], rogue.ac) == (17, 14)
    dwarf = build(srd, "Cy", "Hill Dwarf", "Cleric")
    assert (dwarf.hp, dwarf.ac) == (12, 17)
    assert dwarf.slots == [2]
    assert dwarf.spells[:3] == ["Sacred Flame", "Guidance", "Spare the Dying"]


def test_high_elf_gets_the_first_wizard_cantrip_not_already_known():
    assert build(srd, "Di", "High Elf", "Wizard").spells[-1] == "Shocking Grasp"
    assert build(srd, "Di", "High Elf", "Cleric").spells[-1] == "Fire Bolt"
    assert "Fire Bolt" not in build(srd, "Di", "Human", "Cleric").spells
    assert build(srd, "Di", "High Elf", "Fighter").spells == ["Fire Bolt"]


def test_unknown_race_or_class_is_refused():
    with pytest.raises(CharacterError, match="Human"):
        build(srd, "Ed", "Orc", "Fighter")
    with pytest.raises(CharacterError, match="Wizard"):
        build(srd, "Ed", "Human", "Bard")


def test_item_round_trips_through_json():
    sheet = build(srd, "Fay", "High Elf", "Wizard")
    item = json.loads(json.dumps(sheet.item()))
    assert item["class"] == "Wizard"
    assert "class_" not in item
    assert Character.from_item(item) == sheet


def test_from_item_does_not_share_state():
    item = build(srd, "Fay", "Human", "Fighter").item()
    sheet = Character.from_item(item)
    item["gear"]["Longsword"] = 9
    assert sheet.gear["Longsword"] == 1
