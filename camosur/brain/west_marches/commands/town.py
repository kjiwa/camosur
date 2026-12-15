"""the town: inn, temple, market, hire and dismiss"""

from camosur.brain.commands.parse import text
from camosur.brain.commands.registry import PLAYER, CommandError, Context
from camosur.brain.west_marches import expedition, town
from camosur.brain.west_marches.characters import Character, CharacterError
from camosur.brain.west_marches.commands import DND_REGISTRY
from camosur.brain.west_marches.commands.play import (
    campaign_of,
    canonical,
    changed,
    character,
    my_expedition,
    not_in_one,
    refusing,
    require_name,
)
from camosur.brain.west_marches.expedition import Expedition, ExpeditionError
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.table import srd
from camosur.brain.west_marches.town import TownError


def _require_home(found: Character) -> None:
    if found.expedition is not None:
        raise CommandError(
            f"{found.name} is on expedition {found.expedition}; "
            "the town waits until the party returns"
        )


def _in_town(ctx: Context) -> tuple[str, Character]:
    campaign = campaign_of(ctx)
    found = character(ctx, campaign)
    _require_home(found)
    return campaign, found


def _items() -> list[str]:
    return [name for section in srd().equipment.values() for name in section]


def _save(ctx: Context, campaign: str, after: Character) -> None:
    campaign_store(ctx.store).put_pc(campaign, ctx.sender, after.item())


@DND_REGISTRY.command(
    "town",
    "show",
    "",
    "the town's name, services and rumors",
    default=True,
    audience=PLAYER,
)
def show(ctx: Context) -> list[str]:
    campaign = campaign_of(ctx)
    gs = campaign_store(ctx.store)
    if gs.pc(campaign, ctx.sender):
        _require_home(character(ctx, campaign))
    meta = gs.campaign(campaign)
    head = (
        f"{meta['town']}: inn {town.INN_CP} cp, temple {town.TEMPLE_CP} cp, "
        f"the market buys back at {town.SELL_PERCENT}%, "
        f"a hireling costs {town.HIRELING_CP} cp for one expedition"
    )
    found = town.rumors(meta["seed"], gs.hexes(campaign))
    return [head, *(f"rumor: {r}" for r in found)] if found else [head, "no rumors"]


@DND_REGISTRY.command(
    "town", "inn", "", f"long rest at the inn for {town.INN_CP} cp", audience=PLAYER
)
def inn(ctx: Context) -> list[str]:
    campaign, found = _in_town(ctx)
    with refusing(TownError):
        after = town.inn(srd(), found)
    _save(ctx, campaign, after)
    return [
        f"{found.name} rests at the inn for {town.INN_CP} cp; {after.money} cp left"
    ]


@DND_REGISTRY.command(
    "town",
    "temple",
    "",
    f"heal fully at the temple for {town.TEMPLE_CP} cp",
    audience=PLAYER,
)
def temple(ctx: Context) -> list[str]:
    campaign, found = _in_town(ctx)
    with refusing(TownError):
        after = town.temple(found)
    _save(ctx, campaign, after)
    return [
        f"{found.name} is healed at the temple for {town.TEMPLE_CP} cp; {after.money} cp left"
    ]


@DND_REGISTRY.command(
    "town",
    "buy",
    "<item...>",
    "buy one item from the market",
    types=(text,),
    audience=PLAYER,
)
def buy(ctx: Context, item: str) -> list[str]:
    campaign, found = _in_town(ctx)
    item = canonical(_items(), item)
    with refusing(TownError):
        after = town.buy(srd(), found, item)
    _save(ctx, campaign, after)
    return [
        f"{found.name} buys {item} for {found.money - after.money} cp; {after.money} cp left"
    ]


@DND_REGISTRY.command(
    "town",
    "sell",
    "<item...>",
    f"sell one item back for {town.SELL_PERCENT}% of its price",
    types=(text,),
    audience=PLAYER,
)
def sell(ctx: Context, item: str) -> list[str]:
    campaign, found = _in_town(ctx)
    item = canonical(_items(), item)
    with refusing(TownError):
        after = town.sell(srd(), found, item)
    _save(ctx, campaign, after)
    return [
        f"{found.name} sells {item} for {after.money - found.money} cp; {after.money} cp left"
    ]


def _proposed(ctx: Context, campaign: str) -> Expedition:
    exp = my_expedition(ctx, campaign)
    if exp is None:
        raise CommandError(not_in_one())
    return exp


def _names_in_use(ctx: Context, campaign: str, exp: Expedition) -> set[str]:
    """Every name and handle that picks out a member of the expedition."""
    gs = campaign_store(ctx.store)
    names = {gs.pc(campaign, h)["name"] for h in exp.party}
    hired = {item["name"] for item in exp.hirelings.values()}
    return set(exp.party) | names | hired


def _save_hiring(ctx: Context, campaign: str, exp: Expedition, paid: Character) -> None:
    saved = campaign_store(ctx.store).save_expedition(campaign, exp, {ctx.sender: paid})
    if not saved:
        raise CommandError(changed())


@DND_REGISTRY.command(
    "town",
    "hire",
    "<name> <class>",
    f"hire a Human of your level into your proposed expedition for {town.HIRELING_CP} cp, "
    f"up to {expedition.MAX_HIRELINGS}; the wage covers one expedition",
    types=(text, text),
    audience=PLAYER,
)
def hire(ctx: Context, name: str, class_: str) -> list[str]:
    campaign, found = _in_town(ctx)
    require_name(name)
    exp = _proposed(ctx, campaign)
    sheet = srd()
    with refusing(TownError, CharacterError):
        paid, hireling = town.hire(
            sheet, found, ctx.sender, name, canonical(sheet.classes, class_)
        )
    taken = _names_in_use(ctx, campaign, exp)
    with refusing(ExpeditionError):
        hired = expedition.hire(exp, hireling, taken)
    _save_hiring(ctx, campaign, hired, paid)
    return [
        f"{found.name} hires {name}, a level {hireling.level} {hireling.class_}, for "
        f"{town.HIRELING_CP} cp, the wage for one expedition; {paid.money} cp left"
    ]


@DND_REGISTRY.command(
    "town",
    "dismiss",
    "<name>",
    f"dismiss one of your hirelings from your proposed expedition and get the {town.HIRELING_CP} cp back",
    types=(text,),
    audience=PLAYER,
)
def dismiss(ctx: Context, name: str) -> list[str]:
    campaign, found = _in_town(ctx)
    exp = _proposed(ctx, campaign)
    mine = [c.name for c in expedition.hired_by(exp, ctx.sender)]
    with refusing(ExpeditionError):
        dismissed = expedition.dismiss(exp, ctx.sender, name)
    paid = town.refund(found, 1)
    _save_hiring(ctx, campaign, dismissed, paid)
    return [
        f"{found.name} dismisses {canonical(mine, name)} and gets {town.HIRELING_CP} cp back; "
        f"{paid.money} cp left"
    ]
