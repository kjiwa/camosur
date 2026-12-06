"""Chat owner commands: `directive`, `schedule`, `presence`, `flag`, and `channel`."""

from brain.commands.registry import CommandRegistry


def register_owner_commands(registry: CommandRegistry) -> None:
    """Idempotently imports chat's owner commands, whose decorators attach them to
    `OWNER_REGISTRY`; only their section labels go to `registry`."""
    registry.register_once("chat", lambda: _register(registry))


def _register(registry: CommandRegistry) -> None:
    # isort: off
    from brain.chat.commands import directive, schedule, presence, flag, chattiness  # noqa: F401
    from brain.chat.commands import calendar  # noqa: F401
    # isort: on

    for noun in ("directive", "schedule", "presence", "flag"):
        registry.set_section(noun, "Chat")
