"""channels and chattiness"""

from camosur.brain import activities
from camosur.brain.commands.parse import (
    channel,
    find_channel,
    known_channel,
    network,
    text,
)
from camosur.brain.commands.registry import Context, command
from camosur.brain.config import Config
from camosur.brain.statuspage import WAITING
from camosur.brain.transport import fold as casefold


def channel_label(ctx: Context, item: dict, items: list[dict] | None = None) -> str:
    multi = (
        len(ctx.config.networks) > 1
        or item["network"] not in ctx.config.networks
        or (items is not None and len({i["network"] for i in items}) > 1)
    )
    return f"{item['network']}/{item['name']}" if multi else item["name"]


def _summaries(item: dict, config: Config | None = None) -> list[str]:
    ordered = (
        activities.FALLBACK,
        *(a for a in activities.activities() if a is not activities.FALLBACK),
    )
    parts = []
    for activity in ordered:
        hook = getattr(activity, "channel_summary", None)
        if hook and (summary := hook(item, config)):
            parts.append(summary)
    return parts


def _state(ctx: Context, item: dict) -> str:
    config = ctx.config
    if item["network"] in config.networks:
        if not item.get("joined"):
            return "parted"
        waiting = casefold(item["name"]) in ctx.store.waiting(item["network"])
        return WAITING if waiting else "joined"
    if item.get("joined"):
        return "network not configured"
    return "parted, network not configured"


@command(
    "channel",
    "list",
    "",
    "channels, joined state, chattiness, and activity status",
    default=True,
)
def list_(ctx: Context) -> list[str]:
    items = sorted(
        ctx.store.channel_items(),
        key=lambda i: (i["network"], casefold(i["name"])),
    )
    out = []
    for item in items:
        state = _state(ctx, item)
        details = [state, *_summaries(item, ctx.config)]
        out.append(f"{channel_label(ctx, item, items)}: {', '.join(details)}")
    return out or ["no channels"]


@command(
    "channel",
    "join",
    "<target> [#chan]",
    "join; pass <#chan>, <network> <#chan>, or <network>/<#chan>",
    types=(text, text),
)
def join(ctx: Context, first: str, second: str | None) -> list[str]:
    if second is not None:
        net = network(ctx, first)
        chan = channel(ctx, second)
    elif "/" in first:
        net_raw, _, chan_raw = first.partition("/")
        net = network(ctx, net_raw)
        chan = channel(ctx, chan_raw)
    else:
        net = ctx.network or ctx.config.default_network
        chan = channel(ctx, first)
    existing = find_channel(ctx, f"{net}/{chan}")
    name = existing["name"] if existing else chan
    fields: dict = {"joined": True}
    if existing is None:
        fields["chattiness"] = ctx.config.default_chattiness_for(net)
    ctx.store.put_channel(net, name, fields)
    label = channel_label(ctx, {"network": net, "name": name})
    return [f"joining {label}; the relay follows within a minute"]


@command(
    "channel",
    "part",
    "<#chan>",
    "leave; the relay follows within a minute",
    types=(known_channel,),
)
def part(ctx: Context, item: dict) -> list[str]:
    ctx.store.put_channel(item["network"], item["name"], {"joined": False})
    return [f"leaving {channel_label(ctx, item)}; the relay follows within a minute"]
