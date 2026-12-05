"""the town: inn, temple and market"""

from brain.commands.parse import text
from brain.commands.registry import PLAYER, CommandError, Context
from brain.west_marches import town
from brain.west_marches.characters import Character
from brain.west_marches.commands import DND_REGISTRY
from brain.west_marches.commands.play import (
    campaign_of,
    character,
    open_contracts,
    refusing,
)
from brain.west_marches.store import campaign_store
from brain.west_marches.table import srd
from brain.west_marches.town import TownError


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


def _canonical(item: str) -> str:
    """The SRD spelling of an item ignoring case, or the text itself for the town to refuse."""
    folded = " ".join(item.split()).casefold()
    names = (name for section in srd().equipment.values() for name in section)
    return next((n for n in names if n.casefold() == folded), item)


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
        f"the market buys back at {town.SELL_PERCENT}%"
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
    item = _canonical(item)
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
    item = _canonical(item)
    with refusing(TownError):
        after = town.sell(srd(), found, item)
    _save(ctx, campaign, after)
    return [
        f"{found.name} sells {item} for {after.money - found.money} cp; {after.money} cp left"
    ]


def _contract_line(n: int, contract: town.Contract) -> str:
    paid = town.bounty(srd(), contract.hex)
    return (
        f"{n}. {contract.site} {contract.bearing}: bounty {paid.xp} xp and {paid.cp} cp; "
        f"!dnd expedition accept {n}"
    )


@DND_REGISTRY.command(
    "board",
    "",
    "",
    "contracts for the nearest sites, each with its bounty",
    audience=PLAYER,
)
def board(ctx: Context) -> list[str]:
    contracts = open_contracts(ctx, campaign_of(ctx))
    if not contracts:
        return ["no contracts on the board"]
    return [_contract_line(n, c) for n, c in enumerate(contracts, 1)]
