"""Chat owner commands: `directive`, `schedule`, `presence`, `flag`, and `channel`."""

from brain.commands.registry import CommandRegistry

_REGISTERED = False


def register_owner_commands(registry: CommandRegistry) -> None:
    """Idempotently registers chat's owner commands onto `registry`."""
    global _REGISTERED
    if _REGISTERED:
        return
    _REGISTERED = True
    # isort: off
    from brain.chat.commands import directive, schedule, presence, flag, chattiness  # noqa: F401
    from brain.chat.commands import calendar  # noqa: F401
    # isort: on

    for noun in ("directive", "schedule", "presence", "flag"):
        registry.set_section(noun, "Chat")
