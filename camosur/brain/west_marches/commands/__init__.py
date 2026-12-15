"""West Marches commands: owner `campaign` commands and in-channel `!dnd` commands."""

import re
from datetime import datetime
from random import Random
from typing import TYPE_CHECKING

from camosur.brain.commands.registry import (
    PLAYER,
    Command,
    CommandError,
    CommandRegistry,
    Context,
    runnable,
)
from camosur.brain.config import Config
from camosur.brain.memory import contains_identifier
from camosur.brain.store import Store
from camosur.brain.west_marches.text import TextPolicy

if TYPE_CHECKING:
    from camosur.brain.commands import Result

DND_REGISTRY = CommandRegistry(prefix="!dnd")
DND_PREFIX = re.compile(rf"^{re.escape(DND_REGISTRY.prefix)}(?:\s+|$)", re.IGNORECASE)
GUEST = "(guest)"
PLAY, CAMPAIGN = "Play", "Campaign"


def player_command(noun: str, verb: str = "") -> Command:
    """The registered player command; with no `verb`, the noun's bare or default one."""
    register_channel_commands()
    for cmd in DND_REGISTRY.commands:
        named = cmd.verb == verb or (not verb and cmd.default)
        if cmd.noun == noun and named and runnable(cmd, PLAYER):
            return cmd
    raise LookupError(f"missing player command {noun} {verb}".strip())


def usage(noun: str, verb: str = "") -> str:
    """The command with its argument placeholders."""
    return DND_REGISTRY.usage_of(player_command(noun, verb))


def typed_as(noun: str, verb: str = "", *values: object) -> str:
    """The command as a player types it, `values` filling its arguments."""
    player_command(noun, verb)
    parts = (DND_REGISTRY.prefix, noun, verb, *values)
    return " ".join(str(p) for p in parts if p != "")


TEXT = TextPolicy(contains_identifier, typed_as)


def register_channel_commands() -> None:
    """Idempotently registers `!dnd` player commands on `DND_REGISTRY`."""
    DND_REGISTRY.register_once("channel", _register_channel)


def _register_channel() -> None:
    from camosur.brain.commands.help import register_help

    # isort: off
    from camosur.brain.west_marches.commands import status, pc, expedition, map  # noqa: F401
    from camosur.brain.west_marches.commands import journal, town, board, act  # noqa: F401

    # isort: on

    for noun in DND_REGISTRY.nouns:
        if noun not in DND_REGISTRY.sections:
            DND_REGISTRY.set_section(noun, CAMPAIGN)
    register_help(DND_REGISTRY, footer=_help_footer, sections=(PLAY, CAMPAIGN))


def _help_footer(ctx: Context) -> str:
    """Online, how to act; offline, the sender's own next step."""
    from camosur.brain.west_marches import guide
    from camosur.brain.west_marches.commands.play import campaign_of

    if not ctx.config.offline:
        return (
            f'during an expedition, "{DND_REGISTRY.prefix}" followed by what you do '
            "plays in character"
        )
    try:
        campaign = campaign_of(ctx)
    except CommandError:
        return guide.OFFLINE_NOTE
    handle = None if ctx.sender == GUEST else ctx.sender
    return guide.next_step(ctx.store, campaign, handle, offline=True)


def register_owner_commands(registry: CommandRegistry) -> None:
    """Idempotently registers owner `campaign` commands on `registry`."""
    from camosur.brain.west_marches.commands.campaign import register

    registry.register_once("campaign", lambda: register(registry))


def run_dnd(
    store: Store,
    config: Config,
    now: datetime,
    text: str,
    sender: str | None = None,
    channel_pk: str | None = None,
    network: str | None = None,
    rng: Random | None = None,
) -> "Result":
    """The reply for one in-channel `!dnd` game command."""
    from camosur.brain.commands import run_in

    register_channel_commands()
    return run_in(
        DND_REGISTRY,
        store,
        config,
        now,
        text,
        sender,
        channel_pk,
        network=network,
        rng=rng,
    )
