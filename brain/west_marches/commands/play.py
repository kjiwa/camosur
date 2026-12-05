"""What the player commands share: the sender's campaign, character and expedition."""

from collections.abc import Iterator
from contextlib import contextmanager

from brain.commands.registry import CommandError, Context
from brain.west_marches import town
from brain.west_marches.characters import Character
from brain.west_marches.expedition import Expedition
from brain.west_marches.store import campaign_store

NO_CHARACTER = (
    'you have no character; "!dnd character new <name> <class> <race...>" makes one'
)


@contextmanager
def refusing(*errors: type[Exception]) -> Iterator[None]:
    """Turns the rules modules' errors into the one reply line."""
    try:
        yield
    except errors as error:
        raise CommandError(str(error)) from None


def open_campaigns(ctx: Context) -> list[str]:
    return sorted(i["campaign"] for i in ctx.store.channel_items() if i.get("campaign"))


def campaign_of(ctx: Context) -> str:
    """The open campaign for this channel (when in-channel) or the sole open campaign."""
    if ctx.channel_pk:
        campaign = campaign_store(ctx.store).campaign_at(ctx.channel_pk)
        if not campaign:
            raise CommandError("no open campaign in this channel")
        return campaign
    opened = open_campaigns(ctx)
    if not opened:
        raise CommandError("no open campaigns")
    if len(opened) > 1:
        raise CommandError(
            f"{len(opened)} open campaigns ({', '.join(opened)}); ask the owner to close one"
        )
    return opened[0]


def character(ctx: Context, campaign: str) -> Character:
    """The sender's character; the commands that act as one ask for it here."""
    item = campaign_store(ctx.store).pc(campaign, ctx.sender)
    if not item:
        raise CommandError(NO_CHARACTER)
    return Character.from_item(item)


def my_expedition(ctx: Context, campaign: str) -> Expedition | None:
    """The sender's proposed or active expedition."""
    return campaign_store(ctx.store).open_expedition(campaign, ctx.sender)


def open_contracts(ctx: Context, campaign: str) -> list[town.Contract]:
    """The contracts on the board: sites not cleared and not an open expedition's target."""
    gs = campaign_store(ctx.store)
    seed = gs.campaign(campaign)["seed"]
    return town.board(seed, gs.hexes(campaign), gs.open_targets(campaign))
