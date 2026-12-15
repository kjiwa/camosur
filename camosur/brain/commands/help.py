from collections.abc import Callable

from camosur.brain.commands.parse import lowered, owner
from camosur.brain.commands.registry import (
    BOTH,
    OWNER,
    OWNER_REGISTRY,
    PLAYER,
    CommandError,
    CommandRegistry,
    Context,
    display_summary,
    listed,
)


def _audience(ctx: Context) -> str:
    return OWNER if ctx.sender == owner(ctx) else PLAYER


SECTION_ORDER = ("Core", "Chat", "Activities")


def _noun_lines(
    registry: CommandRegistry, audience: str, sections: tuple[str, ...]
) -> list[str]:
    visible = [
        (n, summary)
        for n, summary in registry.nouns.items()
        if any(listed(c, audience) for c in registry.for_noun(n, audience))
    ]
    if not registry.sections:
        return [f"{n}: {summary}" for n, summary in visible]
    grouped: dict[str, list[tuple[str, str]]] = {}
    for n, summary in visible:
        section = registry.sections.get(n, "Other")
        grouped.setdefault(section, []).append((n, summary))
    ordered = [s for s in sections if s in grouped]
    ordered.extend(s for s in grouped if s not in sections)
    lines: list[str] = []
    for section in ordered:
        lines.append(f"{section}:")
        lines.extend(
            f"  {registry.labels.get(n, n)}: {summary}"
            for n, summary in grouped[section]
        )
    return lines


def register_help(
    registry: CommandRegistry,
    footer: Callable[[Context], str] | None = None,
    sections: tuple[str, ...] = SECTION_ORDER,
) -> None:
    @registry.command(
        "help",
        "",
        "[noun]",
        "list nouns, or one noun's commands",
        types=(lowered,),
        audience=BOTH,
    )
    def help_(ctx: Context, noun: str | None) -> list[str]:
        audience = _audience(ctx)
        if noun is None:
            lines = _noun_lines(registry, audience, sections)
            lines.append(f'"{registry.help_cmd()} <noun>" shows its commands')
            if footer:
                lines.append(footer(ctx))
            return lines
        commands = [c for c in registry.for_noun(noun, audience) if not c.hidden]
        if not commands:
            raise CommandError(
                f'no command "{noun}"; "{registry.help_cmd()}" lists nouns'
            )
        return [f"{registry.usage_of(c)}: {display_summary(c)}" for c in commands]


register_help(OWNER_REGISTRY)
