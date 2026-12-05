"""your player character"""

import re

from brain.commands.parse import text
from brain.commands.registry import PLAYER, CommandError, Context
from brain.memory import contains_identifier
from brain.west_marches import characters
from brain.west_marches.characters import Character, CharacterError
from brain.west_marches.commands import DND_REGISTRY
from brain.west_marches.commands.play import campaign_of, character, refusing
from brain.west_marches.store import campaign_store
from brain.west_marches.table import srd

NAME = re.compile(r"[A-Za-z0-9'-]{1,24}")
NAME_RULE = "a name is 1 to 24 letters, digits, ' or -"


def _canonical(known, raw: str) -> str:
    """The SRD spelling of `raw` ignoring case, or `raw` itself for the rules to refuse."""
    folded = " ".join(raw.split()).casefold()
    return next((k for k in known if k.casefold() == folded), raw)


def _sheet(c: Character) -> list[str]:
    head = f"{c.name}, {c.race} {c.class_} {c.level}, {c.xp} xp, {c.status}"
    if c.expedition:
        head += f", on expedition {c.expedition}"
    abilities = " ".join(f"{k} {v}" for k, v in c.abilities.items())
    lines = [
        head,
        f"hp {c.hp}/{c.hp_max}, ac {c.ac}, {c.money} cp",
        abilities,
        "gear: " + ", ".join(f"{k} x{v}" if v > 1 else k for k, v in c.gear.items()),
    ]
    if c.spells:
        lines.append("spells: " + ", ".join(c.spells))
    return lines


@DND_REGISTRY.command(
    "character",
    "show",
    "",
    "your character sheet",
    default=True,
    audience=PLAYER,
)
def show(ctx: Context) -> list[str]:
    return _sheet(character(ctx, campaign_of(ctx)))


def _seat(ctx: Context, campaign: str, built: Character) -> bool:
    """Stores the new character; a dead one is replaced unless it is still in an
    open expedition. False when a living character is there."""
    gs = campaign_store(ctx.store)
    with ctx.store.transaction():
        item = gs.pc(campaign, ctx.sender)
        if not item:
            return gs.create_pc(campaign, ctx.sender, built.item())
        old = Character.from_item(item)
        if old.status != characters.DEAD:
            return False
        open_one = gs.open_expedition(campaign, ctx.sender)
        if open_one is not None:
            raise CommandError(
                f"{old.name} is dead and still in expedition {open_one.id}; "
                '"!dnd expedition leave" first'
            )
        gs.put_pc(campaign, ctx.sender, built.item())
    return True


@DND_REGISTRY.command(
    "character",
    "new",
    "<name> <class> <race...>",
    "make your character: Fighter, Rogue, Cleric or Wizard; Hill Dwarf, High Elf, Lightfoot Halfling or Human",
    types=(text, text, text),
    audience=PLAYER,
)
def new(ctx: Context, name: str, class_: str, race: str) -> list[str]:
    campaign = campaign_of(ctx)
    if not NAME.fullmatch(name) or contains_identifier(name):
        raise CommandError(NAME_RULE)
    sheet = srd()
    with refusing(CharacterError):
        built = characters.build(
            sheet,
            name,
            _canonical(sheet.races, race),
            _canonical(sheet.classes, class_),
        )
    if not _seat(ctx, campaign, built):
        raise CommandError(
            f'you already have a character in {campaign}; "!dnd character" shows it'
        )
    return [
        f'created {name}, {built.race} {built.class_}, in {campaign}; "!dnd character" shows the sheet'
    ]
