"""the weekly windows and one-off windows"""

from collections.abc import Callable
from datetime import date, datetime

from camosur.brain.chat import schedule
from camosur.brain.chat.schedule import ScheduleError, Span, Week, collapse, on_date
from camosur.brain.chat.store import chat_store
from camosur.brain.commands.parse import network, number, text
from camosur.brain.commands.records import clock
from camosur.brain.commands.registry import CommandError, Context, command


def schedule_input[T](parse: Callable[..., T], *args) -> T:
    try:
        return parse(*args)
    except schedule.ScheduleError as error:
        raise CommandError(f'{error}; "help schedule" shows the forms') from None


def days(ctx: Context, raw: str) -> tuple[int, ...]:
    return schedule_input(schedule.parse_days, raw)


def span(ctx: Context, raw: str) -> schedule.Span:
    return schedule_input(schedule.Span.parse, raw)


def spans(ctx: Context, raw: str) -> tuple[schedule.Span, ...]:
    return tuple(span(ctx, word) for word in raw.split())


def day(ctx: Context, raw: str) -> date:
    return schedule_input(schedule.parse_date, raw, ctx.clock.date())


def schedule_lines(ctx: Context, week: Week) -> list[str]:
    """The week by identical days, then the one-offs still to come, each with its id."""
    lines = collapse(week) or ["no windows scheduled"]
    return lines + [
        f"one-off {o.id}: {o.start:%a %Y-%m-%d} {o.start:%H:%M}-{o.end:%H:%M}"
        for o in week.pruned(ctx.clock).extra
    ]


def _scope(ctx: Context, raw: str | None) -> str | None:
    return network(ctx, raw) if raw is not None else None


def _store(ctx: Context, week: Week, net: str | None = None) -> list[str]:
    chat_store(ctx.store).put_week(week, ctx.clock, network=net)
    lines = schedule_lines(ctx, week)
    return [f"[{net}] {line}" for line in lines] if net else lines


def _next_window(week: Week, now: datetime) -> str:
    local = now.replace(tzinfo=None)
    upcoming = week.next_start(local)
    return (
        "no window scheduled"
        if upcoming is None
        else f"next window {clock(upcoming, local)}"
    )


@command(
    "schedule",
    "show",
    "[network]",
    "the week by identical days, upcoming one-off windows with ids, the next window",
    types=(network,),
    default=True,
)
def show(ctx: Context, raw_net: str | None) -> list[str]:
    net = _scope(ctx, raw_net)
    cs = chat_store(ctx.store)
    week = cs.week(ctx.config.zone, net)
    lines = [*schedule_lines(ctx, week), _next_window(week, ctx.clock)]
    if net is not None and not cs.has_network_week(net):
        lines.append(f"({net} inherits global schedule)")
    return lines


@command(
    "schedule",
    "set",
    "[network] <days> <HH:MM-HH:MM>...",
    "replace those days' windows; an end before its start runs past midnight",
    types=(text, text, text),
)
def set_(ctx: Context, first: str, second: str, third: str | None) -> list[str]:
    if first in ctx.config.networks:
        if third is None:
            raise CommandError("usage: schedule set [network] <days> <HH:MM-HH:MM>...")
        net: str | None = first
        day_word, span_words = second, third
    else:
        net = None
        day_word = first
        span_words = f"{second} {third}" if third is not None else second
    indexes = days(ctx, day_word)
    windows = spans(ctx, span_words)
    base = chat_store(ctx.store).week(ctx.config.zone, net)
    return _store(ctx, base.with_days(indexes, windows), net)


@command(
    "schedule",
    "clear",
    "[network] <days>",
    "remove those days' windows",
    types=(text, text),
)
def clear(ctx: Context, first: str, second: str | None) -> list[str]:
    if second is not None:
        net: str | None = network(ctx, first)
        day_word = second
    elif first in ctx.config.networks:
        raise CommandError("usage: schedule clear [network] <days>")
    else:
        net = None
        day_word = first
    indexes = days(ctx, day_word)
    base = chat_store(ctx.store).week(ctx.config.zone, net)
    return _store(ctx, base.with_days(indexes, ()), net)


@command(
    "schedule",
    "add",
    "[network] <date> <HH:MM-HH:MM>",
    "add a one-off window; date is YYYY-MM-DD, today, tomorrow or a day name",
    types=(text, text, text),
)
def add(ctx: Context, first: str, second: str, third: str | None) -> list[str]:
    if third is not None:
        net: str | None = network(ctx, first)
        when: date = day(ctx, second)
        window: Span = span(ctx, third)
    else:
        net = None
        when = day(ctx, first)
        window = span(ctx, second)
    start, end = on_date(when, window, ctx.config.zone)
    if end <= ctx.clock:
        raise CommandError(
            'that window is over; "schedule add" takes a later date or time'
        )
    base = chat_store(ctx.store).week(ctx.config.zone, net)
    week = base.with_extra(start, end)
    new = max(week.extra, key=lambda o: o.id)
    _store(ctx, week, net)
    prefix = f"[{net}] " if net else ""
    return [f"{prefix}added one-off {new.id}: {start:%a %Y-%m-%d} {window}"]


@command(
    "schedule",
    "rm",
    "[network] <id>",
    "remove a one-off window",
    types=(text, text),
)
def rm(ctx: Context, first: str, second: str | None) -> list[str]:
    if second is not None:
        net: str | None = network(ctx, first)
        raw_id = second
    elif first in ctx.config.networks:
        raise CommandError("usage: schedule rm [network] <id>")
    else:
        net = None
        raw_id = first
    one_off = number(ctx, raw_id)
    base = chat_store(ctx.store).week(ctx.config.zone, net)
    try:
        week = base.without_extra(one_off)
    except ScheduleError as error:
        raise CommandError(str(error)) from None
    _store(ctx, week, net)
    prefix = f"[{net}] " if net else ""
    return [f"{prefix}removed one-off {one_off}"]


@command(
    "schedule",
    "reset",
    "<network>",
    "drop a network's schedule override so it inherits the global schedule",
    types=(network,),
)
def reset(ctx: Context, net: str) -> list[str]:
    if not chat_store(ctx.store).delete_network_week(net):
        return [f"{net} already inherits the global schedule"]
    return [f"reset {net} schedule to inherit global"]
