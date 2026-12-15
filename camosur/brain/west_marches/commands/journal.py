"""the campaign journal"""

from camosur.brain.commands.parse import text
from camosur.brain.commands.registry import PLAYER, Context
from camosur.brain.west_marches import journal
from camosur.brain.west_marches.commands import DND_REGISTRY, TEXT
from camosur.brain.west_marches.commands.play import (
    campaign_of,
    character,
    my_expedition,
    refusing,
)
from camosur.brain.west_marches.journal import JournalError
from camosur.brain.west_marches.store import campaign_store

SHOWN = 5


@DND_REGISTRY.command(
    "journal",
    "show",
    "",
    f"the last {SHOWN} entries, newest first",
    default=True,
    audience=PLAYER,
)
def show(ctx: Context) -> list[str]:
    entries = campaign_store(ctx.store).journal(campaign_of(ctx), SHOWN)
    lines = [journal.line(e, e["at"], ctx.config.zone) for e in entries]
    return lines or ["the journal is empty"]


@DND_REGISTRY.command(
    "journal",
    "add",
    "<text...>",
    "add an entry as your character; no personal identifiers",
    types=(text,),
    audience=PLAYER,
)
def add(ctx: Context, entry_text: str) -> list[str]:
    campaign = campaign_of(ctx)
    exp = my_expedition(ctx, campaign)
    name = character(ctx, campaign).name
    with refusing(JournalError):
        entry = journal.entry(
            name,
            entry_text,
            exp.id if exp else None,
            author_handle=ctx.sender,
            policy=TEXT,
        )
    campaign_store(ctx.store).add_journal(campaign, ctx.clock.timestamp(), entry)
    return ["added to the journal"]
