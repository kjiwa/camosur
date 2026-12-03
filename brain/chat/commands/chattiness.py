"""chattiness level parsing and `channel set` command"""

from brain.chat import chattiness
from brain.chat.chattiness import channel_level
from brain.commands.channel import channel_label
from brain.commands.parse import known_channel
from brain.commands.registry import CommandError, Context, command


def chattiness_level(ctx: Context, raw: str) -> int:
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
    "set chattiness: 0 (silent) only when addressed, 5 (lively) most talkative",
    types=(known_channel, chattiness_level),
)
def set_(ctx: Context, item: dict, value: int) -> list[str]:
    ctx.store.put_channel(item["network"], item["name"], {"chattiness": value})
    return [
        (
            f"{channel_label(ctx, item)} chattiness {chattiness.describe(value)} "
            f"(was {chattiness.label(channel_level(item, ctx.config))})"
        )
    ]
