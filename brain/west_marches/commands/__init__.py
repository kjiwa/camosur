"""West Marches commands: owner `campaign` commands and in-channel `!dnd` commands."""

from datetime import datetime
from typing import TYPE_CHECKING

from brain.commands.registry import CommandRegistry
from brain.config import Config
from brain.store import Store

if TYPE_CHECKING:
    from brain.commands import Result

DND_REGISTRY = CommandRegistry(prefix="!dnd")
GUEST = "(guest)"


def register_channel_commands() -> None:
    """Idempotently registers `!dnd` player commands on `DND_REGISTRY`."""
    DND_REGISTRY.register_once("channel", _register_channel)


def _register_channel() -> None:
    from brain.commands.help import register_help

    # isort: off
    from brain.west_marches.commands import status, pc, expedition, map  # noqa: F401
    from brain.west_marches.commands import journal, town, board  # noqa: F401

    # isort: on

    register_help(DND_REGISTRY, footer=_help_footer)


def _help_footer(config: Config) -> str:
    from brain.west_marches import guide

    if config.offline:
        return guide.travel_only()
    return 'during an expedition, "!dnd" followed by what you do plays in character'


def register_owner_commands(registry: CommandRegistry) -> None:
    """Idempotently registers owner `campaign` commands on `registry`."""
    from brain.west_marches.commands.campaign import register

    registry.register_once("campaign", lambda: register(registry))


def run_dnd(
    store: Store,
    config: Config,
    now: datetime,
    text: str,
    sender: str | None = None,
    channel_pk: str | None = None,
    network: str | None = None,
) -> "Result":
    """The reply for one in-channel `!dnd` game command."""
    from brain.commands import run_in

    register_channel_commands()
    return run_in(
        DND_REGISTRY, store, config, now, text, sender, channel_pk, network=network
    )
