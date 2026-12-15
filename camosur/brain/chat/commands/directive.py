"""standing instructions"""

from camosur.brain import memory
from camosur.brain.commands.parse import claimed, handle, handles, number, text
from camosur.brain.commands.records import directive_lines
from camosur.brain.commands.registry import CommandError, Context, command

MAX_DIRECTIVE = 300


@command(
    "directive",
    "list",
    "[handle]",
    "standing instructions, for everyone or one person",
    types=(handle,),
    default=True,
)
def list_(ctx: Context, one: str | None) -> list[str]:
    out = [f"{h} {line}" for h in handles(ctx, one) for line in directive_lines(ctx, h)]
    return out or ["no directives"]


@command(
    "directive",
    "add",
    "<handle> <text...>",
    "add a standing instruction",
    types=(handle, text),
)
def add(ctx: Context, found: str, body: str) -> list[str]:
    if len(body) > MAX_DIRECTIVE:
        raise CommandError(f"directive text is over {MAX_DIRECTIVE} characters")
    if memory.contains_identifier(body):
        raise CommandError("directive text looks like personal identifiers; not stored")
    existing = [int(d["sk"].partition("#")[2]) for d in ctx.store.directives(found)]
    directive_id = max(existing, default=0) + 1
    claimed(ctx.store.put_directive(found, directive_id, body))
    return [f"added directive {directive_id} for {found}"]


@command(
    "directive",
    "rm",
    "<handle> <id>",
    "remove a standing instruction",
    types=(handle, number),
)
def rm(ctx: Context, found: str, directive_id: int) -> list[str]:
    if not ctx.store.delete_directive(found, directive_id):
        raise CommandError(
            f'no directive {directive_id} for {found}; "person show {found}" lists ids'
        )
    return [f"removed directive {directive_id} for {found}"]
