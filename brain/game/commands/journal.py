"""the campaign journal"""

from brain.commands.parse import text
from brain.commands.registry import PLAYER, Context
from brain.game import journal
from brain.game.commands import GAME_REGISTRY
from brain.game.commands.play import campaign_of, character, my_expedition, refusing
from brain.game.journal import JournalError
from brain.game.store import game_store

SHOWN = 5


@GAME_REGISTRY.command(
    "journal",
    "show",
    "",
    f"the last {SHOWN} entries, newest first",
    default=True,
    audience=PLAYER,
)
def show(ctx: Context) -> list[str]:
    entries = game_store(ctx.store).journal(campaign_of(ctx), SHOWN)
    lines = [journal.line(e, e["at"], ctx.config.zone) for e in entries]
    return lines or ["the journal is empty"]


@GAME_REGISTRY.command(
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
            name, entry_text, exp.id if exp else None, author_handle=ctx.sender
        )
    game_store(ctx.store).add_journal(campaign, ctx.clock.timestamp(), entry)
    return ["added to the journal"]
