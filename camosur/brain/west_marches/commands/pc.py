"""your player character"""

from camosur.brain.commands.parse import text
from camosur.brain.commands.registry import PLAYER, CommandError, Context
from camosur.brain.west_marches import characters
from camosur.brain.west_marches.characters import Character, CharacterError
from camosur.brain.west_marches.commands import DND_REGISTRY, typed_as
from camosur.brain.west_marches.commands.play import (
    campaign_of,
    canonical,
    character,
    refusing,
    require_name,
)
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.table import srd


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
                f'"{typed_as("expedition", "leave")}" first'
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
    require_name(name)
    sheet = srd()
    with refusing(CharacterError):
        built = characters.build(
            sheet,
            name,
            canonical(sheet.races, race),
            canonical(sheet.classes, class_),
        )
    if not _seat(ctx, campaign, built):
        raise CommandError(
            f'you already have a character in {campaign}; "{typed_as("character")}" shows it'
        )
    return [
        f"created {name}, {built.race} {built.class_}, in {campaign}; "
        f'"{typed_as("character")}" shows the sheet'
    ]
