"""The owner's digest of a run: one line per item, each with the command that changes it."""

from collections.abc import Sequence
from typing import NamedTuple

from camosur.brain.review.artifact import run_date
from camosur.brain.review.properties import LABELS

MONTHS = (
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
)
EVENT_LINES = 2  # the digest is the header, these, and one line per check


class Item(NamedTuple):
    """A slip with its case number, or a check with its number."""

    property: str
    channel: str
    clock: str
    number: int


class Tuned(NamedTuple):
    """A channel the review moved, with the number of the move."""

    channel: str
    old: str
    new: str
    reason: str
    number: int


def compose(
    run: str,
    window_hours: int,
    bot_lines: dict[str, int],
    slips: list[Item],
    checks: list[Item],
    tuned: Sequence[Tuned] = (),
) -> list[str]:
    """Header, tuned channels, slips and checks as ASCII lines. Tuned and slip lines share
    `EVENT_LINES`; each group past its share folds into one line."""
    tuned_room = EVENT_LINES - (1 if slips else 0)
    shown = _fold(tuned, _tuned, _tuned_more, tuned_room)
    lines = [
        header(run, window_hours, bot_lines, len(slips), len(checks)),
        *shown,
        *_fold(slips, _slip, _slips_more, EVENT_LINES - len(shown)),
        *(check(c) for c in checks),
    ]
    return [ascii_only(line) for line in lines]


def ascii_only(line: str) -> str:
    return "".join(c if " " <= c <= "~" else "?" for c in line)


def header(run, hours, bot_lines, slips, checks) -> str:
    _, month, day = run_date(run).split("-")
    where = (
        next(iter(bot_lines)) if len(bot_lines) == 1 else f"{len(bot_lines)} channels"
    )
    return (
        f"review {MONTHS[int(month) - 1]} {int(day)} ({hours}h): "
        f"{sum(bot_lines.values())} lines of mine in {where}, "
        f"{slips} {'slip' if slips == 1 else 'slips'} saved, {checks} to check"
    )  # fmt: skip


def _fold(items, line, more, room: int) -> list[str]:
    """A line each when they fit in `room`, else `room` - 1 of them and one line for the rest."""
    if len(items) <= room:
        return [line(i) for i in items]
    kept = items[: room - 1]
    return [*(line(i) for i in kept), more(items[room - 1 :], bool(kept))]


def _slips_more(rest: list[Item], after: bool) -> str:
    return (
        f"slip: {len(rest)} {'more ' if after else ''}saved as cases "
        f"{rest[0].number} to {rest[-1].number}"
    )


def _tuned(item: Tuned) -> str:
    return (
        f"tuned {item.channel} {item.old} -> {item.new}: {item.reason}; "
        f'"review undo {item.number}" reverts'
    )


def _tuned_more(rest: list[Tuned], after: bool) -> str:
    return (
        f"tuned: {len(rest)} {'more ' if after else ''}channels, "
        f'"review undo {rest[0].number}" to "review undo {rest[-1].number}"'
    )


def _slip(item: Item) -> str:
    return f"slip: {item.channel} {item.clock}, {LABELS[item.property]}; saved as case {item.number}"


def check(item: Item) -> str:
    return (
        f"check {item.number}: {item.channel} {item.clock}, {LABELS[item.property]}? "
        f'"review yes {item.number}" or "review no {item.number}"'
    )
