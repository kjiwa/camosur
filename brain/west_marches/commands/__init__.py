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

_CHANNEL_REGISTERED = False
_OWNER_REGISTERED: set[int] = set()


def register_channel_commands() -> None:
    """Idempotently registers `!dnd` player commands on `DND_REGISTRY`."""
    global _CHANNEL_REGISTERED
    if _CHANNEL_REGISTERED:
        return
    _CHANNEL_REGISTERED = True
    from brain.commands.help import register_help

    # isort: off
    from brain.west_marches.commands import status, pc, expedition, map, journal, town  # noqa: F401

    # isort: on

    register_help(
        DND_REGISTRY,
        footer='during an expedition, "!dnd" followed by what you do plays in character',
    )


def register_owner_commands(registry: CommandRegistry) -> None:
    """Idempotently registers owner `campaign` commands on `registry`."""
    key = id(registry)
    if key in _OWNER_REGISTERED:
        return
    _OWNER_REGISTERED.add(key)
    from brain.west_marches.commands.campaign import register

    register(registry)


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
