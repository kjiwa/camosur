"""what the bot remembers about its own life"""

from camosur.brain.biography import ABOUT, MAX_CHARS, Fact
from camosur.brain.commands.parse import number
from camosur.brain.commands.registry import CommandError, Context, command
from camosur.shared.keys import split_id


def _plural(count: int) -> str:
    return f"{count} fact{'s' * (count != 1)}"


def _line(fact: Fact) -> str:
    where = ", ".join(split_id(c)[1] for c in fact.told) or fact.source
    return f"{fact.id} {fact.kind} {fact.said[5:]} ({where}): {fact.text}"


@command("bio", "list", "", "facts kept, with their source", default=True)
def list_(ctx: Context) -> list[str]:
    facts = ctx.store.facts()
    if not facts:
        return ["no facts kept"]
    used = sum(len(f.text) for f in facts if f.kind == ABOUT)
    header = f"{_plural(len(facts))}, {used} of {MAX_CHARS} characters"
    return [header, *map(_line, facts)]


@command("bio", "rm", "<n>", "remove one fact", types=(number,))
def rm(ctx: Context, fact_id: int) -> list[str]:
    if not ctx.store.delete_fact(fact_id):
        raise CommandError(f'no fact {fact_id}; "bio list" shows them')
    return [f"removed fact {fact_id}"]


@command("bio", "clear", "", "remove every fact")
def clear(ctx: Context) -> list[str]:
    removed = ctx.store.clear_facts()
    return [f"removed {_plural(removed)}" if removed else "no facts kept"]
