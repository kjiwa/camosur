"""what camosur makes of people"""

from datetime import datetime

from camosur.brain import regard
from camosur.brain.commands.parse import claimed, handle, handles, number
from camosur.brain.commands.records import appraisals_of, place, regard_line
from camosur.brain.commands.registry import CommandError, Context, command
from camosur.brain.lines import epoch_of


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'s' * (count != 1)}"


def _slights(ctx: Context, found: str) -> list[dict]:
    return [a for a in ctx.store.appraisals(found) if a["kind"] in regard.SLIGHTS]


@command(
    "regard",
    "list",
    "[handle]",
    "needles and stance from what people did to camosur",
    types=(handle,),
    default=True,
)
def list_(ctx: Context, one: str | None) -> list[str]:
    out = []
    for found in handles(ctx, one):
        felt = regard_line(ctx, found)
        if felt:
            count = _plural(len(ctx.store.appraisals(found)), "appraisal")
            out.append(f"{found}: {felt} ({count})")
    return out or ["no regard recorded"]


@command(
    "regard",
    "show",
    "<handle>",
    "slights with date and channel, numbered for rm",
    types=(handle,),
)
def show(ctx: Context, found: str) -> list[str]:
    felt = regard_line(ctx, found)
    if felt is None:
        return [f"{found}: no regard recorded"]
    slights = _slights(ctx, found)
    rest = len(appraisals_of(ctx, found)) - len(slights)
    lines = [f"{found}: {felt}"]
    for i, slight in enumerate(slights, 1):
        at = datetime.fromtimestamp(epoch_of(slight["event"]), ctx.clock.tzinfo)
        where = place(slight["channel"])
        lines.append(f"{i}: {at:%m-%d %H:%M} {where} {slight['kind']}")
    if rest:
        lines.append(f"{rest} other {'appraisal' if rest == 1 else 'appraisals'}")
    return lines


@command(
    "regard",
    "rm",
    "<handle> <n>",
    "remove a slight, as numbered by show",
    types=(handle, number),
)
def rm(ctx: Context, found: str, index: int) -> list[str]:
    slights = _slights(ctx, found)
    if not 1 <= index <= len(slights):
        raise CommandError(
            f'no slight {index} for {found}; "regard show {found}" lists them'
        )
    claimed(ctx.store.delete_appraisal(found, slights[index - 1]["event"]))
    return [f"removed slight {index} for {found}"]


@command(
    "regard",
    "clear",
    "<handle>",
    "forget every appraisal of a person",
    types=(handle,),
)
def clear(ctx: Context, found: str) -> list[str]:
    appraisals = ctx.store.appraisals(found)
    if not appraisals:
        return [f"{found}: no regard recorded"]
    for item in appraisals:
        ctx.store.delete_appraisal(found, item["event"])
    return [f"cleared regard for {found} ({_plural(len(appraisals), 'appraisal')})"]
