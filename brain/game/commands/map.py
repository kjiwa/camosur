"""the hex map"""

from urllib.parse import quote

from brain.commands.registry import PLAYER, Context
from brain.game import hexmap
from brain.game.commands import GAME_REGISTRY
from brain.game.commands.play import campaign_of, my_expedition
from brain.game.expedition import ACTIVE
from brain.game.store import game_store


@GAME_REGISTRY.command(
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
    gs = game_store(ctx.store)
    meta = gs.campaign(campaign)
    town_name = meta.get("town", "town")
    lines = hexmap.summary(gs.hexes(campaign), here, town_name)
    if ctx.config and getattr(ctx.config, "map", None):
        network = str(meta.get("channel", "")).split("#", 1)[0] or ctx.network
        lines.append(
            f"Map: {ctx.config.map.url}/{quote(network, safe='')}/{quote(campaign, safe='')}/map.html"
        )
    return lines
