"""What the player commands share: the sender's campaign, character and expedition."""

from collections.abc import Iterator
from contextlib import contextmanager

from brain.commands.registry import CommandError, Context
from brain.west_marches import expedition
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


def campaign_of(ctx: Context, new: bool = False, require_pc: bool = True) -> str:
    """The open campaign for this channel (when in-channel) or the sender's sole campaign."""
    gs = campaign_store(ctx.store)
    if ctx.channel_pk:
        campaign = gs.campaign_at(ctx.channel_pk)
        if not campaign:
            raise CommandError("no open campaign in this channel")
        if require_pc and not new and not gs.pc(campaign, ctx.sender):
            raise CommandError(NO_CHARACTER)
        return campaign
    opened = open_campaigns(ctx)
    if not opened:
        raise CommandError("no open campaigns")
    pool = (
        opened
        if (new or not require_pc)
        else [c for c in opened if gs.pc(c, ctx.sender)]
    )
    if not pool:
        raise CommandError(NO_CHARACTER)
    if len(pool) > 1:
        raise CommandError(
            f"{len(pool)} open campaigns ({', '.join(pool)}); ask the owner to close one"
        )
    return pool[0]


def character(ctx: Context, campaign: str) -> Character:
    return Character.from_item(campaign_store(ctx.store).pc(campaign, ctx.sender))


def my_expedition(ctx: Context, campaign: str) -> Expedition | None:
    """The sender's proposed or active expedition."""
    return next(
        (
            e
            for e in campaign_store(ctx.store).expeditions(campaign).values()
            if e.status != expedition.DONE and ctx.sender in e.party
        ),
        None,
    )
