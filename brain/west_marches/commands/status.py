"""where the campaign stands and what to do next"""

from brain.commands.registry import PLAYER, Context
from brain.west_marches import guide
from brain.west_marches.commands import DND_REGISTRY, GUEST
from brain.west_marches.commands.play import campaign_of


@DND_REGISTRY.command(
    "status",
    "",
    "",
    "the campaign, your character, what happened and your next step",
    audience=PLAYER,
)
def show(ctx: Context) -> list[str]:
    handle = None if ctx.sender == GUEST else ctx.sender
    return guide.status(ctx.store, ctx.config, campaign_of(ctx), handle, ctx.network)
