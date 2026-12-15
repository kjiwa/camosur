"""chattiness level parsing and `channel set` command"""

from camosur.brain.chat import chattiness
from camosur.brain.chat.chattiness import channel_level
from camosur.brain.commands.channel import channel_label
from camosur.brain.commands.parse import known_channel
from camosur.brain.commands.registry import CommandError, Context, command

AUTO = "auto"


def chattiness_level(ctx: Context, raw: str) -> int | str:
    if raw.lower() == AUTO:
        return AUTO
    try:
        return chattiness.parse(raw)
    except ValueError:
        names = ", ".join(chattiness.NAMES)
        raise CommandError(
            f'bad chattiness "{raw}"; use 0-{chattiness.MAX} or {names} '
            "(channel list shows each channel's level)"
        ) from None


@command(
    "channel",
    "set",
    "<#chan> <0-5|name>",
    "set chattiness and pin it against the review: 0 (silent) only when addressed, "
    "5 (lively) most talkative; auto unpins",
    types=(known_channel, chattiness_level),
)
def set_(ctx: Context, item: dict, value: int | str) -> list[str]:
    if value == AUTO:
        return _unpin(ctx, item)
    return _pin(ctx, item, int(value))


def _pin(ctx: Context, item: dict, value: int) -> list[str]:
    network, name = item["network"], item["name"]
    was = channel_level(item, ctx.config)
    with ctx.store.transaction():
        ctx.store.put_channel(network, name, {"chattiness": value})
        ctx.store.pin_channel(network, name, True)
        if value != was:
            ctx.store.add_knob(network, name, was, value, "owner", "")
    return [
        (
            f"{channel_label(ctx, item)} chattiness {chattiness.describe(value)} "
            f"(was {chattiness.label(was)})"
        )
    ]


def _unpin(ctx: Context, item: dict) -> list[str]:
    ctx.store.pin_channel(item["network"], item["name"], False)
    level = chattiness.label(channel_level(item, ctx.config))
    return [
        f"{channel_label(ctx, item)} unpinned; the review may tune it again "
        f"(chattiness {level})"
    ]
