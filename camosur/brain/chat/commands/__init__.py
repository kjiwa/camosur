"""Chat owner commands: `directive`, `schedule`, `presence`, `flag`, `bio`, `review`,
`regard` and `channel`."""

from camosur.brain.commands.registry import CommandRegistry


def register_owner_commands(registry: CommandRegistry) -> None:
    """Idempotently imports chat's owner commands, whose decorators attach them to
    `OWNER_REGISTRY`; only their section labels go to `registry`."""
    registry.register_once("chat", lambda: _register(registry))


def _register(registry: CommandRegistry) -> None:
    # isort: off
    from camosur.brain.chat.commands import directive, schedule  # noqa: F401
    from camosur.brain.chat.commands import presence, flag, chattiness  # noqa: F401
    from camosur.brain.chat.commands import bio, calendar, review, regard  # noqa: F401
    # isort: on

    for noun in (
        "directive",
        "schedule",
        "presence",
        "flag",
        "bio",
        "review",
        "regard",
    ):
        registry.set_section(noun, "Chat")
