"""Presence: sessions inside the schedule windows, as a pure step function.

Glossary:
- window: a span of the schedule (weekly or one-off) in which camosur may arrive.
- session: one stay, from arrival to the end of the chain of overlapping or touching
  windows it joins, or later when `extend` stretches it.
- rest: after `presence away`, no new session for an hour.
- here: a session is on; `until` has not passed.
- away: no session. Inside a window, away still answers when addressed.

The step functions take and return state as stored: naive local isoformat strings, which
the status page reads. `PresenceState` is the typed view of those strings.
"""

import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from camosur.brain.chat.schedule import Week

TICK_ARRIVE_P = 0.5
LEAVE_ANNOUNCE_P = 0.5
REST = timedelta(minutes=60)
STAY = timedelta(minutes=10)
MAX_CHAIN_DAYS = 8
TIME_FIELDS = ("until", "window_end", "rested_until", "since")


@dataclass(frozen=True)
class PresenceState:
    """The stored presence fields, with times as datetimes in the configured zone."""

    here: bool | None = None
    until: datetime | None = None
    window_end: datetime | None = None
    rested_until: datetime | None = None
    since: datetime | None = None

    @classmethod
    def from_item(cls, item: dict, zone: ZoneInfo) -> "PresenceState":
        """Reads each stored naive local string as wall time in `zone`."""
        times = {
            k: datetime.fromisoformat(item[k]).replace(tzinfo=zone)
            for k in TIME_FIELDS
            if k in item
        }
        return cls(here=item.get("here"), **times)

    def to_item(self, zone: ZoneInfo) -> dict:
        """The stored form: each time as the naive local string it was read from."""
        item = {} if self.here is None else {"here": self.here}
        for name in TIME_FIELDS:
            value = getattr(self, name)
            if value is not None:
                item[name] = value.astimezone(zone).replace(tzinfo=None).isoformat()
        return item


def window_end(week: Week, now: datetime) -> datetime | None:
    """The end of the chain of overlapping or touching windows covering `now`."""
    first_day = now.date() - timedelta(days=1)
    ends = [
        end
        for day in (first_day, now.date())
        for start, end in week.windows(day)
        if start <= now < end
    ]
    if not ends:
        return None
    end = max(ends)
    horizon = now.date() + timedelta(days=MAX_CHAIN_DAYS)
    while True:
        grew = False
        day = first_day
        last_day = min(end.date(), horizon)
        while day <= last_day:
            for start, stop in week.windows(day):
                if start <= end < stop:
                    end = stop
                    grew = True
            day += timedelta(days=1)
        if not grew or end.date() > horizon:
            return end


def is_here(state: dict, now: datetime) -> bool:
    return bool(state.get("here")) and now < _time(state["until"])


def step(
    state: dict, now: datetime, week: Week, rng: random.Random
) -> tuple[dict, str | None]:
    """Returns the new state and None, "arrive", "extend", "leave" or "announce"."""
    if state.get("here"):
        if now < _time(state["until"]):
            return state, None
        end = window_end(week, now)
        if end is not None and end > now:
            return {
                **state,
                "until": end.isoformat(),
                "window_end": end.isoformat(),
            }, "extend"
        return _leave(state, rng)
    return _arrive(state, now, week, rng)


def _arrive(state, now, week, rng):
    end = window_end(week, now)
    if not _may_arrive(state, now, end) or rng.random() >= TICK_ARRIVE_P:
        return state, None
    return _begin(state, now, end), "arrive"


def summon(state: dict, now: datetime, week: Week) -> dict | None:
    """The state after arriving now, with no roll; None outside a window or while resting."""
    end = window_end(week, now)
    return _begin(state, now, end) if _may_arrive(state, now, end) else None


def extend(state: dict, now: datetime) -> dict:
    """The state with `until` at least STAY past `now`, beyond the window end if needed."""
    wanted = now + STAY
    if not state.get("here") or _time(state["until"]) >= wanted:
        return state
    return {**state, "until": wanted.isoformat()}


def here_fields(now: datetime, end: datetime) -> dict:
    """The fields for arriving now until `end`, window or not; the caller clears `rested_until`."""
    return {
        "here": True,
        "until": end.isoformat(),
        "window_end": end.isoformat(),
        "since": now.isoformat(),
    }


def _may_arrive(state, now, end):
    rested = state.get("rested_until")
    return end is not None and not (rested and now < _time(rested))


def _begin(state, now, end):
    return {**state, **here_fields(now, end)}


def _leave(state, rng):
    announce = rng.random() < LEAVE_ANNOUNCE_P
    return {**state, "here": False}, "announce" if announce else "leave"


def _time(text: str) -> datetime:
    return datetime.fromisoformat(text)
