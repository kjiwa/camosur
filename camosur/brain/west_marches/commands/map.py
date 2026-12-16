"""the hex map"""

from margrave import hexmap
from margrave.expedition import ACTIVE

from camosur.brain.commands.registry import PLAYER, Context
from camosur.brain.west_marches import guide
from camosur.brain.west_marches.commands import DND_REGISTRY
from camosur.brain.west_marches.commands.play import campaign_of, my_expedition
from camosur.brain.west_marches.store import campaign_store


@DND_REGISTRY.command(
    "map",
    "",
    "",
    "a summary of the map around town or your party's hex",
    audience=PLAYER,
)
def show(ctx: Context) -> list[str]:
    campaign = campaign_of(ctx)
    exp = my_expedition(ctx, campaign)
    here = exp.hex if exp and exp.status == ACTIVE else None
    gs = campaign_store(ctx.store)
    meta = gs.campaign(campaign)
    town_name = meta.get("town", "town")
    lines = hexmap.summary(gs.hexes(campaign), here, town_name)
    link = guide.map_link(ctx.config, meta, campaign, ctx.network)
    return [*lines, link] if link else lines
