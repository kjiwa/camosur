import json
import shutil
from fractions import Fraction

import pytest

from camosur.brain.west_marches.dice import parse
from camosur.brain.west_marches.srd import SRD_DIR, Srd, SrdError

FILES = ("classes", "races", "equipment", "spells", "monsters", "xp", "encounters")


@pytest.fixture(scope="module")
def srd():
    return Srd.load(SRD_DIR)


@pytest.fixture
def copy(tmp_path):
    shutil.copytree(SRD_DIR, tmp_path / "srd")
    return tmp_path / "srd"


def edit(directory, name, change):
    path = directory / f"{name}.json"
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))


@pytest.mark.parametrize("name", FILES)
def test_every_file_is_ascii_json(name):
    text = (SRD_DIR / f"{name}.json").read_text(encoding="ascii")
    assert isinstance(json.loads(text), dict)


def test_the_slice_covers_the_scope(srd):
    assert set(srd.classes) == {"Fighter", "Rogue", "Cleric", "Wizard"}
    assert set(srd.races) == {"Hill Dwarf", "High Elf", "Lightfoot Halfling", "Human"}
    assert len(srd.monsters) == 20
    for name in ("Goblin", "Wolf", "Skeleton", "Zombie", "Giant Rat", "Bandit"):
        assert name in srd.monsters
    for name in ("Orc", "Ghoul", "Ogre", "Owlbear"):
        assert name in srd.monsters
    for name in ("Fire Bolt", "Sacred Flame", "Cure Wounds", "Healing Word", "Bless"):
        assert name in srd.spells
    for name in ("Guiding Bolt", "Magic Missile", "Burning Hands", "Sleep", "Shield"):
        assert name in srd.spells
    for name in ("Fireball", "Lightning Bolt"):
        assert name in srd.spells


def test_class_spot_values(srd):
    assert srd.classes["Fighter"]["hit_die"] == 10
    assert srd.classes["Rogue"]["hit_die"] == 8
    assert srd.classes["Cleric"]["hit_die"] == 8
    assert srd.classes["Wizard"]["hit_die"] == 6
    assert srd.classes["Fighter"]["saves"] == ["str", "con"]
    assert srd.classes["Wizard"]["spellcasting"]["slots"] == [
        [2],
        [3],
        [4, 2],
        [4, 3],
        [4, 3, 2],
    ]
    assert srd.classes["Cleric"]["spellcasting"]["cantrips"] == [3, 3, 3, 4, 4]
    assert srd.classes["Fighter"].get("spellcasting") is None


def features(srd, class_):
    return {f["name"]: f for f in srd.classes[class_]["features"]}


def test_feature_numbers(srd):
    fighter = features(srd, "Fighter")
    assert fighter["Second Wind"]["dice"] == "1d10"
    assert fighter["Action Surge"]["level"] == 2
    assert fighter["Improved Critical"]["crit_range"] == 19
    assert fighter["Improved Critical"]["level"] == 3
    assert fighter["Defense"]["ac_bonus"] == 1
    assert features(srd, "Rogue")["Sneak Attack"]["dice_by_level"] == [
        "1d6",
        "1d6",
        "2d6",
        "2d6",
        "3d6",
    ]
    assert features(srd, "Cleric")["Channel Divinity"]["uses"] == 1
    assert features(srd, "Wizard")["Arcane Recovery"]["recover_max_slot"] == 5


def test_equipment_spot_values(srd):
    longsword = srd.equipment["weapons"]["Longsword"]
    assert (longsword["dice"], longsword["versatile"], longsword["damage_type"]) == (
        "1d8",
        "1d10",
        "slashing",
    )
    chain_mail = srd.equipment["armor"]["Chain mail"]
    assert (chain_mail["ac"], chain_mail["strength"], chain_mail["price_cp"]) == (
        16,
        13,
        7500,
    )
    assert srd.equipment["armor"]["Shield"]["ac_bonus"] == 2
    assert srd.equipment["armor"]["Scale mail"]["dex_cap"] == 2
    assert srd.equipment["armor"]["Leather armor"]["dex_cap"] is None
    assert srd.equipment["gear"]["Backpack"]["price_cp"] == 200


def test_race_spot_values(srd):
    assert srd.races["Hill Dwarf"]["abilities"] == {"con": 2, "wis": 1}
    assert srd.races["Hill Dwarf"]["speed"] == 25
    assert srd.races["Hill Dwarf"]["hp_per_level"] == 1
    assert srd.races["Human"]["abilities"] == dict.fromkeys(
        ("str", "dex", "con", "int", "wis", "cha"), 1
    )
    assert srd.races["Lightfoot Halfling"]["lucky"] is True
    assert srd.races["High Elf"]["weapons"] == [
        "Longsword",
        "Shortsword",
        "Shortbow",
        "Longbow",
    ]


def test_spell_spot_values(srd):
    fireball = srd.spells["Fireball"]
    assert (
        fireball["level"],
        fireball["damage"],
        fireball["save"],
        fireball["upcast"],
    ) == (3, "8d6", "dex", "1d6")
    assert fireball["on_save"] == "half"
    assert srd.spells["Fire Bolt"]["cantrip_scaling"] == {"5": "2d10"}
    assert srd.spells["Magic Missile"]["projectiles"] == 3
    assert srd.spells["Cure Wounds"]["heal"] == "1d8"
    assert srd.spells["Sleep"]["pool"] == "5d8"
    assert srd.spells["Bless"]["concentration"] is True


def test_monster_spot_values(srd):
    goblin = srd.monsters["Goblin"]
    assert (goblin["ac"], goblin["hp"], goblin["hp_dice"], goblin["xp"]) == (
        15,
        7,
        "2d6",
        50,
    )
    assert goblin["attacks"][0] == {
        "name": "Scimitar",
        "kind": "melee",
        "to_hit": 4,
        "dice": "1d6+2",
        "damage_type": "slashing",
    }
    assert srd.monsters["Owlbear"]["multiattack"] == ["Beak", "Claws"]
    assert srd.monsters["Owlbear"]["xp"] == 700


def test_the_spider_bite_halves_its_poison_on_a_save(srd):
    extra = srd.monsters["Giant Spider"]["attacks"][0]["extra"]
    assert extra["half"] is True and (extra["save"], extra["dc"]) == ("con", 11)


def test_xp_spot_values(srd):
    assert srd.xp["thresholds"] == [0, 300, 900, 2700, 6500]
    assert srd.xp["thresholds"][3] == 2700
    assert srd.xp["proficiency"] == [2, 2, 2, 2, 3]


def test_every_cross_reference_resolves(srd):
    items = (
        set(srd.equipment["weapons"])
        | set(srd.equipment["armor"])
        | set(srd.equipment["gear"])
    )
    for name, class_ in srd.classes.items():
        for entry in class_["gear"]:
            assert entry["item"] in items, (name, entry)
        spells = class_.get("spellcasting", {}).get("spells", [])
        for level, known in enumerate(spells, 1):
            for spell in known:
                assert name in srd.spells[spell]["classes"], (name, level, spell)
    for name, race in srd.races.items():
        for weapon in race.get("weapons", []):
            assert weapon in srd.equipment["weapons"], (name, weapon)


def test_every_dice_string_parses(srd):
    for weapon in srd.equipment["weapons"].values():
        parse(weapon["dice"])
    for spell in srd.spells.values():
        for key in ("damage", "heal", "pool", "upcast"):
            if key in spell:
                parse(spell[key])
    for monster in srd.monsters.values():
        parse(monster["hp_dice"])
        for attack in monster["attacks"]:
            parse(attack["dice"])


def test_class_spell_lists_fit_their_slots_and_cantrip_counts(srd):
    for name, class_ in srd.classes.items():
        caster = class_.get("spellcasting")
        if not caster:
            continue
        for level, known in enumerate(caster["spells"], 1):
            top = len(caster["slots"][level - 1])
            cantrips = [s for s in known if srd.spells[s]["level"] == 0]
            assert len(cantrips) == caster["cantrips"][level - 1], (name, level)
            assert all(srd.spells[s]["level"] <= top for s in known), (name, level)


def test_load_names_a_missing_file(copy):
    (copy / "spells.json").unlink()
    with pytest.raises(SrdError, match=r"spells\.json"):
        Srd.load(copy)


def test_load_names_a_file_that_is_not_json(copy):
    (copy / "xp.json").write_text("{")
    with pytest.raises(SrdError, match=r"xp\.json"):
        Srd.load(copy)


@pytest.mark.parametrize(
    ("name", "change", "where"),
    [
        (
            "classes",
            lambda d: d["Fighter"].__setitem__("hit_die", 7),
            r"classes\.json\.Fighter\.hit_die",
        ),
        (
            "classes",
            lambda d: d["Fighter"].pop("saves"),
            r"classes\.json\.Fighter\.saves",
        ),
        (
            "classes",
            lambda d: d["Fighter"].__setitem__("surprise", 1),
            r"classes\.json\.Fighter\.surprise",
        ),
        (
            "classes",
            lambda d: d["Fighter"]["gear"][0].__setitem__("item", "Vorpal"),
            r"classes\.json\.Fighter\.gear.*Vorpal",
        ),
        (
            "classes",
            lambda d: d["Fighter"]["features"][1].__setitem__("dice", "1d7"),
            r"classes\.json\.Fighter\.features.*dice",
        ),
        (
            "classes",
            lambda d: d["Wizard"]["spellcasting"]["spells"][0].append("Wish"),
            r"classes\.json\.Wizard\.spellcasting\.spells.*Wish",
        ),
        (
            "classes",
            lambda d: d["Wizard"]["spellcasting"]["spells"][0].append("Sacred Flame"),
            r"classes\.json\.Wizard\.spellcasting\.spells.*Sacred Flame",
        ),
        (
            "classes",
            lambda d: d["Wizard"]["spellcasting"]["cantrips"].__setitem__(0, 4),
            r"classes\.json\.Wizard\.spellcasting\.cantrips",
        ),
        (
            "races",
            lambda d: d["Human"]["abilities"].__setitem__("luck", 1),
            r"races\.json\.Human\.abilities\.luck",
        ),
        (
            "races",
            lambda d: d["High Elf"]["weapons"].append("Lightsaber"),
            r"races\.json\.High Elf\.weapons.*Lightsaber",
        ),
        (
            "equipment",
            lambda d: d["weapons"]["Longsword"].__setitem__("dice", "banana"),
            r"equipment\.json\.weapons\.Longsword\.dice",
        ),
        (
            "equipment",
            lambda d: d["weapons"]["Longsword"].pop("versatile"),
            r"equipment\.json\.weapons\.Longsword\.versatile",
        ),
        (
            "equipment",
            lambda d: d["armor"]["Chain mail"].__setitem__("ac", "16"),
            r"equipment\.json\.armor\.Chain mail\.ac",
        ),
        (
            "spells",
            lambda d: d["Fireball"].__setitem__("damage", "1d7"),
            r"spells\.json\.Fireball\.damage",
        ),
        (
            "spells",
            lambda d: d["Fireball"].__setitem__("classes", ["Bard"]),
            r"spells\.json\.Fireball\.classes",
        ),
        (
            "spells",
            lambda d: d["Fireball"].__setitem__("level", 12),
            r"spells\.json\.Fireball\.level",
        ),
        (
            "spells",
            lambda d: d["Fire Bolt"]["cantrip_scaling"].__setitem__("5", "2d9"),
            r"spells\.json\.Fire Bolt\.cantrip_scaling\.5",
        ),
        (
            "monsters",
            lambda d: d["Goblin"].__setitem__("hp", 9),
            r"monsters\.json\.Goblin\.hp",
        ),
        (
            "monsters",
            lambda d: d["Goblin"]["attacks"][0].__setitem__("dice", "1d6+"),
            r"monsters\.json\.Goblin\.attacks.*dice",
        ),
        (
            "monsters",
            lambda d: d["Goblin"]["abilities"].pop("cha"),
            r"monsters\.json\.Goblin\.abilities\.cha",
        ),
        (
            "monsters",
            lambda d: d["Owlbear"].__setitem__("multiattack", ["Beak", "Tail"]),
            r"monsters\.json\.Owlbear\.multiattack.*Tail",
        ),
        ("xp", lambda d: d["thresholds"].pop(), r"xp\.json\.thresholds"),
        (
            "encounters",
            lambda d: d["budget"]["moderate"].pop(),
            r"encounters\.json\.budget\.moderate",
        ),
        (
            "encounters",
            lambda d: d["budget"].pop("high"),
            r"encounters\.json\.budget\.high",
        ),
        (
            "xp",
            lambda d: d.__setitem__("proficiency", [2, 2, 2, 2]),
            r"xp\.json\.proficiency",
        ),
    ],
)
def test_a_broken_copy_raises_naming_file_and_field(copy, name, change, where):
    edit(copy, name, change)
    with pytest.raises(SrdError, match=where):
        Srd.load(copy)


def test_monster_xp_is_the_xp_every_monster_of_that_cr_is_worth(srd):
    assert [srd.monster_xp(cr) for cr in (1, 2, 3)] == [200, 450, 700]
    for monster in srd.monsters.values():
        assert srd.monster_xp(Fraction(monster["cr"])) == monster["xp"]


def test_monster_xp_of_a_cr_no_monster_has_is_an_error(srd):
    with pytest.raises(SrdError, match="CR 9"):
        srd.monster_xp(9)
