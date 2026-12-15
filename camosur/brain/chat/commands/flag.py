"""bookmark channel moments for eval samples"""

import re
from datetime import datetime, time, timedelta

from camosur.brain import context
from camosur.brain.commands.parse import known_channel, number, text
from camosur.brain.commands.registry import CommandError, Context, command
from camosur.brain.lines import HUMAN_KINDS, epoch_of, local_time
from camosur.brain.transport import fold as casefold
from camosur.shared.keys import chan_pk

CLOCK = re.compile(r"(\d\d):(\d\d)")
SCAN_LIMIT = 500


def _parse_clock(word: str) -> time | None:
    found = CLOCK.fullmatch(word)
    if not found:
        return None
    hour, minute = int(found[1]), int(found[2])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise CommandError(f'bad time "{word}"; use HH:MM, 24-hour')
    return time(hour, minute)


def _anchor_index(
    events: list[dict], ctx: Context, at: time | None
) -> tuple[int, datetime]:
    if not events:
        raise CommandError("no recent lines in that channel to flag")
    if at is None:
        idx = len(events) - 1
        return idx, local_time(ctx.config, epoch_of(events[idx]["sk"]))
    now_local = ctx.clock.replace(tzinfo=None)
    target = datetime.combine(now_local.date(), at)
    if target > now_local:
        target -= timedelta(days=1)
    cutoff = target + timedelta(seconds=59, microseconds=999999)
    for idx in range(len(events) - 1, -1, -1):
        moment = local_time(ctx.config, epoch_of(events[idx]["sk"]))
        if moment <= cutoff:
            return idx, moment
    raise CommandError(f"no line at or before {at:%H:%M} in recent history")


def _status(item: dict) -> str:
    return " ".join(filter(None, (item.get("status", "owner"), item.get("property"))))


@command("flag", "list", "", "saved flags", default=True)
def list_(ctx: Context) -> list[str]:
    saved = ctx.store.flags()
    if not saved:
        return ["no flags saved"]
    return [
        f"{item['id']}: {item['channel']} {item['time']} [{_status(item)}] -- {item['note']}"
        for item in saved
    ]


@command("flag", "rm", "<id>", "remove a saved flag", types=(number,))
def rm(ctx: Context, flag_id: int) -> list[str]:
    if not ctx.store.delete_flag(flag_id):
        raise CommandError(f'no flag {flag_id}; "flag list" shows them')
    return [f"removed flag {flag_id}"]


@command(
    "flag",
    "",
    "<#chan> [HH:MM] <note...>",
    "bookmark a line (optional HH:MM before note)",
    types=(known_channel, text, text),
)
def add(ctx: Context, channel: dict, first: str, rest: str | None) -> list[str]:
    at = _parse_clock(first)
    if at is not None:
        note = (rest or "").strip()
        if not note:
            raise CommandError("usage: flag <#chan> [HH:MM] <note...>")
    else:
        note = f"{first} {rest}".strip() if rest is not None else first.strip()
    pk = chan_pk(channel["network"], casefold(channel["name"]))
    events = [
        e
        for e in ctx.store.recent_events(pk, "", limit=SCAN_LIMIT)
        if e.get("kind") in HUMAN_KINDS
    ]
    idx, moment = _anchor_index(events, ctx, at)
    snapshot = events[max(0, idx + 1 - context.MAX_EVENTS) : idx + 1]
    flag_id = ctx.store.add_flag(
        channel["name"],
        events[idx]["sk"],
        note,
        moment.strftime("%Y-%m-%d %H:%M"),
        snapshot,
    )
    return [f"flagged {channel['name']} at {moment:%H:%M} as {flag_id}: {note}"]
