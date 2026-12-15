"""Argument splitting and the converters that turn words into checked values."""

import re
from datetime import timedelta

from camosur.brain.commands.registry import Command, CommandError, Context
from camosur.brain.transport import fold as casefold

MAX_CHANNEL = 50
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
MASK = re.compile(r"[^\s!@]+![^\s!@]+@[^\s!@]+")
NAME_RULE = "use a-z, 0-9, _ and -, up to 32 characters"
DURATION = re.compile(r"(\d{1,4})([mh])")
DURATION_UNITS = {"m": timedelta(minutes=1), "h": timedelta(hours=1)}


def owner(ctx: Context) -> str:
    return ctx.config.owner_handle.lower()


def people(ctx: Context) -> set[str]:
    return {owner(ctx), *ctx.store.all_masks()}


def nick(seen: dict) -> str:
    return seen.get("prefix", "").partition("!")[0]


def claimed(stored: bool) -> None:
    if not stored:
        raise CommandError("that id was just taken; run the command again")


def handles(ctx: Context, one: str | None) -> list[str]:
    return [one] if one else sorted(people(ctx))


def split(command: Command, text: str, usage: str | None = None) -> list[str]:
    """The words `text` holds for `command`; the last takes the rest when it ends in `...`."""
    wanted = command.args
    takes_rest = bool(wanted) and "..." in wanted[-1]
    parts = text.split(None, len(wanted) - 1) if takes_rest else text.split()
    required = sum(not arg.startswith("[") for arg in wanted)
    if not required <= len(parts) <= len(wanted):
        raise CommandError(f"usage: {usage or command.usage}")
    return parts


def convert(command: Command, ctx: Context, words: list[str]) -> list[object | None]:
    """One value per argument, left to right so the first bad one is the one named."""
    parsed = [kind(ctx, word) for kind, word in zip(command.types, words, strict=False)]
    return parsed + [None] * (len(command.types) - len(parsed))


def text(ctx: Context, raw: str) -> str:
    return raw


def lowered(ctx: Context, raw: str) -> str:
    return raw.lower()


def _valid_name(kind: str, raw: str) -> str:
    lowered_name = raw.lower()
    if not NAME.fullmatch(lowered_name):
        raise CommandError(f'bad {kind} "{lowered_name}"; {NAME_RULE}')
    return lowered_name


def new_name(ctx: Context, raw: str) -> str:
    return _valid_name("name", raw)


def new_handle(ctx: Context, raw: str) -> str:
    found = _valid_name("handle", raw)
    if found in people(ctx):
        raise CommandError(f'person "{found}" exists; "person show {found}" shows it')
    return found


def handle(ctx: Context, raw: str) -> str:
    """The handle `raw` names, as a handle or as the nick it was last seen with."""
    known = sorted(people(ctx))
    if raw.lower() in known:
        return raw.lower()
    folded = casefold(raw)
    named = [
        h
        for h in known
        if any(casefold(nick(s)) == folded for s in ctx.store.seens(h).values())
    ]
    if len(named) > 1:
        raise CommandError(
            f'"{raw}" matches {", ".join(named)}; use a handle, "person list" shows them'
        )
    if not named:
        raise CommandError(f'no person "{raw}"; "person list" shows handles')
    return named[0]


def editable_handle(ctx: Context, raw: str) -> str:
    found = handle(ctx, raw)
    if found == owner(ctx):
        raise CommandError(f"{found}'s masks are set in config")
    return found


def mask(ctx: Context, raw: str) -> str:
    if not (raw.isascii() and MASK.fullmatch(raw)):
        raise CommandError(
            f'bad mask "{raw}"; use nick!user@host with * and ? wildcards'
        )
    if not raw.split("!", 1)[1].strip("*?!@"):
        raise CommandError(f'mask "{raw}" matches everyone; name a user or host')
    return raw


def number(ctx: Context, raw: str) -> int:
    if not (raw.isascii() and raw.isdigit()):
        raise CommandError(f'bad id "{raw}"; ids are numbers')
    return int(raw)


def network(ctx: Context, raw: str) -> str:
    if raw not in ctx.config.networks:
        known = ", ".join(sorted(ctx.config.networks))
        raise CommandError(f'unknown network "{raw}"; configured: {known}')
    return raw


def opt_network(ctx: Context, raw: str | None) -> str:
    return (
        network(ctx, raw)
        if raw is not None
        else (ctx.network or ctx.config.default_network)
    )


def channel(ctx: Context, raw: str) -> str:
    if not ctx.transport.valid_channel(raw):
        raise CommandError(f'bad channel "{raw}"; {ctx.transport.channel_rule}')
    return raw


def _channel_in_network(ctx: Context, net: str, name: str) -> dict | None:
    folded = casefold(name)
    return next(
        (
            i
            for i in ctx.store.channel_items()
            if i["network"] == net and casefold(i["name"]) == folded
        ),
        None,
    )


def find_channel(ctx: Context, raw: str) -> dict | None:
    if "/" in raw:
        net, _, name = raw.partition("/")
        network(ctx, net)
        return _channel_in_network(ctx, net, name)
    preferred = ctx.network or ctx.config.default_network
    hit = _channel_in_network(ctx, preferred, raw)
    if hit is not None:
        return hit
    folded = casefold(raw)
    matches = [i for i in ctx.store.channel_items() if casefold(i["name"]) == folded]
    if len(matches) > 1:
        nets = ", ".join(sorted(i["network"] for i in matches))
        raise CommandError(
            f'"{raw}" exists on multiple networks ({nets}); use <network>/{raw}'
        )
    return matches[0] if matches else None


def known_channel(ctx: Context, raw: str) -> dict:
    if "/" in raw:
        net, _, name = raw.partition("/")
        network(ctx, net)
        channel(ctx, name)
    else:
        channel(ctx, raw)
    item = find_channel(ctx, raw)
    if item is None:
        raise CommandError(f'no channel "{raw}"; "channel list" shows channels')
    return item


def duration(ctx: Context, raw: str) -> timedelta:
    found = DURATION.fullmatch(raw.lower())
    if not found:
        raise CommandError(f'bad duration "{raw}"; use 15m, 2h or 90m')
    return int(found[1]) * DURATION_UNITS[found[2]]
