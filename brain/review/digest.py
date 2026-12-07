"""The owner's digest of a run: one line per item, each with the command that changes it."""

from typing import NamedTuple

from brain.review.properties import LABELS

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
SLIP_LINES = 2  # the digest is the header, these, and one line per check


class Item(NamedTuple):
    """A slip with its case number, or a check with its number."""

    property: str
    channel: str
    clock: str
    number: int


def compose(
    run: str,
    window_hours: int,
    bot_lines: dict[str, int],
    slips: list[Item],
    checks: list[Item],
) -> list[str]:
    """Header, slips and checks as ASCII lines; slips past `SLIP_LINES` fold into one."""
    lines = [
        _header(run, window_hours, bot_lines, len(slips), len(checks)),
        *_slips(slips),
        *(_check(c) for c in checks),
    ]
    return ["".join(c if " " <= c <= "~" else "?" for c in line) for line in lines]


def _header(run, hours, bot_lines, slips, checks) -> str:
    _, month, day = run.split("-")
    where = (
        next(iter(bot_lines)) if len(bot_lines) == 1 else f"{len(bot_lines)} channels"
    )
    return (
        f"review {MONTHS[int(month) - 1]} {int(day)} ({hours}h): "
        f"{sum(bot_lines.values())} lines of mine in {where}, "
        f"{slips} {'slip' if slips == 1 else 'slips'} saved, {checks} to check"
    )  # fmt: skip


def _slips(slips: list[Item]) -> list[str]:
    if len(slips) <= SLIP_LINES:
        return [_slip(s) for s in slips]
    rest = slips[SLIP_LINES - 1 :]
    return [
        _slip(slips[0]),
        f"slip: {len(rest)} more saved as cases {rest[0].number} to {rest[-1].number}",
    ]


def _slip(item: Item) -> str:
    return f"slip: {item.channel} {item.clock}, {LABELS[item.property]}; saved as case {item.number}"


def _check(item: Item) -> str:
    return (
        f"check {item.number}: {item.channel} {item.clock}, {LABELS[item.property]}? "
        f'"review yes {item.number}" or "review no {item.number}"'
    )
