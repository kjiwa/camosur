"""whether the bot is here, and arriving or leaving on request"""

from datetime import UTC, datetime, timedelta

from camosur.brain.chat import presence
from camosur.brain.chat.schedule import Week
from camosur.brain.chat.store import chat_store
from camosur.brain.commands.parse import duration, network, text
from camosur.brain.commands.records import clock
from camosur.brain.commands.registry import CommandError, Context, command

DEFAULT_STAY = timedelta(minutes=15)
STAY_RANGE = (timedelta(minutes=5), timedelta(hours=4))


def _target_net(ctx: Context, raw_net: str | None = None) -> str:
    if raw_net is not None:
        return network(ctx, raw_net)
    return ctx.network or ctx.config.default_network


def presence_lines(ctx: Context, net: str | None = None) -> list[str]:
    """Where camosur is now on `net`, read from the stored presence and schedule."""
    target = _target_net(ctx, net)
    now = ctx.clock.replace(tzinfo=None)
    state = ctx.store.presence(target)
    week = chat_store(ctx.store).week(ctx.config.zone, target)
    if presence.is_here(state, now):
        until = datetime.fromisoformat(state["until"])
        line = f"here until {clock(until, now)}"
        end = presence.window_end(week, now)
        return [
            f"{line}; window ends {clock(end, now)}" if end and end != until else line
        ]
    rested = state.get("rested_until", "")
    resting_until = datetime.fromisoformat(rested) if rested else None
    if resting_until and now < resting_until and _rest_delays(week, now, resting_until):
        return [f"away, resting until {clock(resting_until, now)}"]
    open_until = presence.window_end(week, now)
    if open_until:
        return [
            f"away; window open until {clock(open_until, now)}, answers when addressed"
        ]
    upcoming = week.next_start(now)
    if upcoming is None:
        return ["away; no window scheduled"]
    return [f"away; next window {clock(upcoming, now)}"]


def _rest_delays(week: Week, now: datetime, resting_until: datetime) -> bool:
    """A rest matters only while a window is open or one opens before it ends."""
    if presence.window_end(week, now):
        return True
    upcoming = week.next_start(now)
    return upcoming is not None and upcoming < resting_until


@command(
    "presence",
    "show",
    "[network]",
    "here until, or away with the next window",
    types=(network,),
    default=True,
)
def show(ctx: Context, raw_net: str | None) -> list[str]:
    if raw_net is not None or len(ctx.config.networks) <= 1:
        return presence_lines(ctx, raw_net)
    return [f"{net}: {presence_lines(ctx, net)[0]}" for net in ctx.config.networks]


@command(
    "presence",
    "here",
    "[network] [duration]",
    "arrive now for 15m by default (5m to 4h), ignoring rest",
    types=(text, text),
)
def here(ctx: Context, first: str | None, second: str | None) -> list[str]:
    if first is not None and first in ctx.config.networks:
        net = first
        stay = duration(ctx, second) if second is not None else DEFAULT_STAY
    elif second is not None:
        raise CommandError("usage: presence here [network] [duration]")
    else:
        net = _target_net(ctx)
        stay = duration(ctx, first) if first is not None else DEFAULT_STAY
    low, high = STAY_RANGE
    if not low <= stay <= high:
        raise CommandError('stay is 5m to 4h; try "presence here 15m"')
    end = (ctx.clock.astimezone(UTC) + stay).astimezone(ctx.config.zone)
    local = ctx.clock.replace(tzinfo=None)
    cs = chat_store(ctx.store)
    owns_schedule = cs.has_network_week(net) or len(ctx.config.networks) == 1
    if owns_schedule:
        scope = net if cs.has_network_week(net) else None
        week = cs.week(ctx.config.zone, scope).with_extra(ctx.clock, end)
        cs.put_week(week, ctx.clock, network=scope)
        chained = presence.window_end(week, local) or end.replace(tzinfo=None)
    else:
        week = cs.week(ctx.config.zone, net)
        chained = presence.window_end(week, local)
        end_local = end.replace(tzinfo=None)
        until = max(end_local, chained) if chained else end_local
        fields = presence.here_fields(local, until)
        fields["window_end"] = (chained or until).isoformat()
        ctx.store.update_presence(net, fields, remove=("rested_until",))
        return presence_lines(ctx, net)
    fields = presence.here_fields(local, chained)
    ctx.store.update_presence(net, fields, remove=("rested_until",))
    return presence_lines(ctx, net)


@command(
    "presence",
    "away",
    "[network]",
    "leave now with no sign-off, end any one-off window and rest for an hour",
    types=(network,),
)
def away(ctx: Context, raw_net: str | None) -> list[str]:
    net = _target_net(ctx, raw_net)
    cs = chat_store(ctx.store)
    if cs.has_network_week(net):
        week = cs.week(ctx.config.zone, net).ending(ctx.clock)
        cs.put_week(week, ctx.clock, network=net)
    elif len(ctx.config.networks) == 1:
        week = cs.week(ctx.config.zone).ending(ctx.clock)
        cs.put_week(week, ctx.clock)
    rested = ctx.clock.replace(tzinfo=None) + presence.REST
    ctx.store.update_presence(net, {"here": False, "rested_until": rested.isoformat()})
    return presence_lines(ctx, net)
