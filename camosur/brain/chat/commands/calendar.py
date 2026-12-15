"""Per-channel `channel calendars` and `channel timezone` owner commands."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from camosur.brain.calendar import CALENDARS, parse_calendars
from camosur.brain.commands.channel import channel_label
from camosur.brain.commands.parse import known_channel, text
from camosur.brain.commands.registry import CommandError, Context, command


def _format_calendars(codes: list[str] | tuple[str, ...]) -> str:
    return ", ".join(codes) if codes else "none"


@command(
    "channel",
    "calendars",
    "<#chan> [codes...|none|default]",
    f"show or set channel observance calendars ({', '.join(CALENDARS)})",
    types=(known_channel, text),
)
def calendars(ctx: Context, item: dict, setting: str | None) -> list[str]:
    label = channel_label(ctx, item)
    if setting is None:
        if "calendars" in item:
            return [
                f"{label} calendars: {_format_calendars(item['calendars'])} (channel)"
            ]
        default = ctx.config.calendars_for(item["network"])
        return [f"{label} calendars: {_format_calendars(default)} (default)"]

    cleaned = setting.strip()
    lowered = cleaned.lower()
    if lowered == "default":
        ctx.store.put_channel(item["network"], item["name"], {}, remove=("calendars",))
        default = ctx.config.calendars_for(item["network"])
        return [f"{label} calendars: {_format_calendars(default)} (reset to default)"]
    if lowered == "none":
        ctx.store.put_channel(item["network"], item["name"], {"calendars": []})
        return [f"{label} calendars: none (channel)"]

    tokens = [tok for part in cleaned.split(",") for tok in part.split() if tok]
    try:
        codes = parse_calendars(tokens)
    except ValueError as err:
        raise CommandError(str(err)) from None
    ctx.store.put_channel(item["network"], item["name"], {"calendars": list(codes)})
    return [f"{label} calendars: {_format_calendars(codes)} (channel)"]


@command(
    "channel",
    "timezone",
    "<#chan> [iana|default]",
    "show or set channel IANA timezone for local date and times",
    types=(known_channel, text),
)
def timezone(ctx: Context, item: dict, raw_tz: str | None) -> list[str]:
    label = channel_label(ctx, item)
    if raw_tz is None:
        if item.get("timezone"):
            return [f"{label} timezone: {item['timezone']} (channel)"]
        return [f"{label} timezone: {ctx.config.timezone} (default)"]

    cleaned = raw_tz.strip()
    if cleaned.lower() == "default":
        ctx.store.put_channel(item["network"], item["name"], {}, remove=("timezone",))
        return [f"{label} timezone: {ctx.config.timezone} (reset to default)"]

    if not cleaned.isascii():
        raise CommandError(f'bad timezone "{cleaned}"; use an ASCII IANA timezone name')
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        raise CommandError(
            f'unknown timezone "{cleaned}"; use an IANA name like America/Los_Angeles or UTC'
        ) from None
    ctx.store.put_channel(item["network"], item["name"], {"timezone": cleaned})
    return [f"{label} timezone: {cleaned} (channel)"]
