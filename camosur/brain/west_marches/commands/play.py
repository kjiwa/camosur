"""What the player commands share: the sender's campaign, character and expedition."""

import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from camosur.brain.commands.registry import CommandError, Context
from camosur.brain.memory import contains_identifier
from camosur.brain.west_marches import campaigns
from camosur.brain.west_marches.characters import Character
from camosur.brain.west_marches.commands import typed_as, usage
from camosur.brain.west_marches.expedition import Expedition
from camosur.brain.west_marches.store import campaign_store

NAME = re.compile(r"[A-Za-z0-9'-]{1,24}")
NAME_RULE = "a name is 1 to 24 letters, digits, ' or -"


def no_character() -> str:
    return f'you have no character; "{usage("character", "new")}" makes one'


def not_in_one() -> str:
    return f'you are in no expedition; "{usage("expedition", "propose")}" makes one'


def not_afield() -> str:
    return (
        "you are in no active expedition; "
        f'"{typed_as("expedition", "list")}" shows them'
    )


def changed() -> str:
    return f'expeditions changed; "{typed_as("expedition", "list")}" shows them'


def require_name(name: str) -> None:
    if not NAME.fullmatch(name) or contains_identifier(name):
        raise CommandError(NAME_RULE)


def canonical(known: Iterable[str], raw: str) -> str:
    """The known spelling of `raw` ignoring case, or `raw` itself for the rules to refuse."""
    folded = " ".join(raw.split()).casefold()
    return next((k for k in known if k.casefold() == folded), raw)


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
        raise CommandError(no_character())
    return Character.from_item(item)


def bot_nick(ctx: Context) -> str:
    net = ctx.network or ctx.config.default_network
    return ctx.store.active_nick(net) or ctx.config.nicks_for(net)[0]


def my_expedition(ctx: Context, campaign: str) -> Expedition | None:
    """The sender's proposed or active expedition."""
    return campaigns.open_expedition(campaign_store(ctx.store), campaign, ctx.sender)
