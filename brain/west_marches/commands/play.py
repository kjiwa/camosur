"""What the player commands share: the sender's campaign, character and expedition."""

import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from brain.commands.registry import CommandError, Context
from brain.memory import contains_identifier
from brain.west_marches.characters import Character
from brain.west_marches.expedition import Expedition
from brain.west_marches.store import campaign_store

NO_CHARACTER = (
    'you have no character; "!dnd character new <name> <class> <race...>" makes one'
)
NOT_IN_ONE = 'you are in no expedition; "!dnd expedition propose <goal...>" makes one'
CHANGED = 'expeditions changed; "!dnd expedition list" shows them'
NAME = re.compile(r"[A-Za-z0-9'-]{1,24}")
NAME_RULE = "a name is 1 to 24 letters, digits, ' or -"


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
        raise CommandError(NO_CHARACTER)
    return Character.from_item(item)


def names_in_use(ctx: Context, campaign: str, exp: Expedition) -> set[str]:
    """Every name and handle that picks out a member of the expedition."""
    gs = campaign_store(ctx.store)
    names = {gs.pc(campaign, h)["name"] for h in exp.party}
    hired = {item["name"] for item in exp.hirelings.values()}
    return set(exp.party) | names | hired


def my_expedition(ctx: Context, campaign: str) -> Expedition | None:
    """The sender's proposed or active expedition."""
    return campaign_store(ctx.store).open_expedition(campaign, ctx.sender)
