"""The weekly schedule and one-off windows: parsing, merging, display and the windows a date holds."""

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
GROUPS = {"daily": range(7), "weekdays": range(5), "weekends": range(5, 7)}
DAY_FORMS = "mon, mon-fri, sat,sun, daily, weekdays or weekends"
SPAN_FORM = "HH:MM-HH:MM"
DATE_FORMS = "YYYY-MM-DD, today, tomorrow or a day name"
NEXT_START_DAYS = 8
MINUTES_PER_DAY = 1440
SPAN = re.compile(r"(\d\d):(\d\d)-(\d\d):(\d\d)")
ISO_DATE = re.compile(r"\d{4}-\d\d-\d\d")
RUN_LENGTH = 3


class ScheduleError(ValueError):
    """Bad input; the message says what to use instead."""


@dataclass(frozen=True, order=True)
class Span:
    """A daily window. An end before the start runs past midnight."""

    start: time
    end: time

    @classmethod
    def parse(cls, text: str) -> "Span":
        match = SPAN.fullmatch(text)
        try:
            if not match:
                raise ValueError
            h1, m1, h2, m2 = map(int, match.groups())
            span = cls(time(h1, m1), time(h2, m2))
        except ValueError:
            raise ScheduleError(
                f'bad window "{text}"; use {SPAN_FORM}, 24-hour'
            ) from None
        if span.start == span.end:
            raise ScheduleError(f'window "{text}" is empty; use {SPAN_FORM}')
        return span

    def __str__(self) -> str:
        return f"{self.start:%H:%M}-{self.end:%H:%M}"


@dataclass(frozen=True)
class OneOff:
    """A single window with an id; its times are aware, in the configured zone."""

    id: int
    start: datetime
    end: datetime


def parse_days(text: str) -> tuple[int, ...]:
    """Weekday indexes, Monday first, for `mon`, `mon-fri`, `sat,sun`, `daily` and the like."""
    chosen: set[int] = set()
    for token in text.lower().split(","):
        indexes = _day_token(token)
        if indexes is None:
            raise ScheduleError(f'bad days "{text}"; use {DAY_FORMS}')
        chosen.update(indexes)
    return tuple(sorted(chosen))


def _day_token(token: str) -> range | None:
    if token in GROUPS:
        return GROUPS[token]
    first, dash, last = token.partition("-")
    if first not in DAYS or (dash and last not in DAYS):
        return None
    start = DAYS.index(first)
    stop = DAYS.index(last) if dash else start
    return range(start, stop + 1) if start <= stop else None


def parse_date(text: str, today: date) -> date:
    """A date, `today`, `tomorrow`, or the next day with that name."""
    word = text.lower()
    if word == "today":
        return today
    if word == "tomorrow":
        return today + timedelta(days=1)
    if word in DAYS:
        return today + timedelta(days=(DAYS.index(word) - today.weekday()) % 7 or 7)
    try:
        if ISO_DATE.fullmatch(text):
            return date.fromisoformat(text)
    except ValueError:
        pass
    raise ScheduleError(f'bad date "{text}"; use {DATE_FORMS}')


def _minutes(moment: time) -> int:
    return moment.hour * 60 + moment.minute


def _length(span: Span) -> int:
    length = _minutes(span.end) - _minutes(span.start)
    return length if length > 0 else length + MINUTES_PER_DAY


def merge(spans) -> tuple[Span, ...]:
    """Spans sorted, with overlapping and touching ones joined and none over a day long."""
    runs: list[list[int]] = []
    for span in sorted(spans):
        start = _minutes(span.start)
        end = start + _length(span)
        if runs and start <= runs[-1][1]:
            runs[-1][1] = max(runs[-1][1], end)
        else:
            runs.append([start, end])
    return tuple(
        _from_minutes(start, min(end, start + MINUTES_PER_DAY - 1))
        for start, end in runs
    )


def _from_minutes(start: int, end: int) -> Span:
    return Span(time(*divmod(start, 60)), time(*divmod(end % MINUTES_PER_DAY, 60)))


def on_date(day: date, span: Span, zone: ZoneInfo | None) -> tuple[datetime, datetime]:
    """The start and end of `span` on `day`, aware in `zone` or naive without one."""
    end_day = day if span.end > span.start else day + timedelta(days=1)
    return (
        datetime.combine(day, span.start, tzinfo=zone),
        datetime.combine(end_day, span.end, tzinfo=zone),
    )


@dataclass(frozen=True)
class Week:
    """Seven days of daily windows, Monday first, and the one-off windows."""

    days: tuple[tuple[Span, ...], ...] = ((),) * 7
    extra: tuple[OneOff, ...] = ()

    @classmethod
    def from_item(cls, item: dict, zone: ZoneInfo) -> "Week":
        """Reads the stored `SELF/SCHEDULE` item; a missing one is no windows."""
        stored = item.get("week", {})
        days = tuple(tuple(Span.parse(t) for t in stored.get(d, ())) for d in DAYS)
        extra = tuple(
            OneOff(
                int(e["id"]),
                datetime.fromisoformat(e["start"]).astimezone(zone),
                datetime.fromisoformat(e["end"]).astimezone(zone),
            )
            for e in item.get("extra", ())
        )
        return cls(days, extra)

    def to_item(self) -> dict:
        return {
            "week": {
                day: [str(span) for span in spans]
                for day, spans in zip(DAYS, self.days, strict=True)
            },
            "extra": [
                {"id": o.id, "start": o.start.isoformat(), "end": o.end.isoformat()}
                for o in self.extra
            ],
        }

    def with_days(self, indexes: tuple[int, ...], spans) -> "Week":
        """The week with exactly those days set to `spans`, merged."""
        merged = merge(spans)
        days = tuple(
            merged if i in indexes else existing for i, existing in enumerate(self.days)
        )
        return replace(self, days=days)

    def with_extra(self, start: datetime, end: datetime) -> "Week":
        number = max((o.id for o in self.extra), default=0) + 1
        added = sorted(
            (*self.extra, OneOff(number, start, end)), key=lambda o: (o.start, o.id)
        )
        return replace(self, extra=tuple(added))

    def without_extra(self, number: int) -> "Week":
        kept = tuple(o for o in self.extra if o.id != number)
        if len(kept) == len(self.extra):
            raise ScheduleError(f'no one-off window {number}; "schedule" lists ids')
        return replace(self, extra=kept)

    def pruned(self, now: datetime) -> "Week":
        """Without the one-offs that ended by `now`."""
        return replace(self, extra=tuple(o for o in self.extra if o.end > now))

    def ending(self, now: datetime) -> "Week":
        """With each one-off covering `now` cut short there, and gone if it had not begun."""
        cut = [replace(o, end=now) if o.start <= now < o.end else o for o in self.extra]
        return replace(self, extra=tuple(o for o in cut if o.end > o.start))

    def windows(self, local_date: date) -> list[tuple[datetime, datetime]]:
        """Naive local windows starting on `local_date`, weekly and one-off, by start."""
        found = [
            on_date(local_date, span, None) for span in self.days[local_date.weekday()]
        ]
        found += [
            (o.start.replace(tzinfo=None), o.end.replace(tzinfo=None))
            for o in self.extra
            if o.start.date() == local_date
        ]
        return sorted(found)

    def next_start(self, now: datetime) -> datetime | None:
        """The earliest window start after the naive local `now`, within a week and a day."""
        starts = (
            start
            for offset in range(NEXT_START_DAYS)
            for start, _ in self.windows(now.date() + timedelta(offset))
            if start > now
        )
        return min(starts, default=None)


def collapse(week: Week) -> list[str]:
    """One line per set of identical days, e.g. `mon-fri 07:30-08:15 12:10-13:00`."""
    groups: dict[tuple[Span, ...], list[int]] = {}
    for index, spans in enumerate(week.days):
        if spans:
            groups.setdefault(spans, []).append(index)
    return [
        f"{_label(indexes)} {' '.join(map(str, spans))}"
        for spans, indexes in groups.items()
    ]


def _label(indexes: list[int]) -> str:
    if len(indexes) == len(DAYS):
        return "daily"
    runs: list[list[int]] = []
    for index in indexes:
        if runs and index == runs[-1][-1] + 1:
            runs[-1].append(index)
        else:
            runs.append([index])
    return ",".join(_run(run) for run in runs)


def _run(run: list[int]) -> str:
    if len(run) >= RUN_LENGTH:
        return f"{DAYS[run[0]]}-{DAYS[run[-1]]}"
    return ",".join(DAYS[i] for i in run)
