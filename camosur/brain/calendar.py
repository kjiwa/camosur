"""Pure-stdlib observance calendars and 3-day window formatting."""

from collections.abc import Iterable, Sequence
from datetime import date, timedelta

CALENDARS: tuple[str, ...] = ("US", "CA", "GB", "AU", "INTL")
_VALID_SET = frozenset(CALENDARS)


def parse_calendar(raw: str) -> str:
    """Validates and normalizes a single calendar code."""
    code = raw.strip().upper()
    if code not in _VALID_SET:
        valid = ", ".join(CALENDARS)
        raise ValueError(f"unknown calendar {raw!r}; use {valid}")
    return code


def parse_calendars(raw: Iterable[str]) -> tuple[str, ...]:
    """Normalizes, validates, and deduplicates calendar codes preserving order."""
    return tuple(dict.fromkeys(parse_calendar(item) for item in raw))


def _easter(year: int) -> date:
    """Gregorian Easter Sunday via the Anonymous Gregorian algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The nth occurrence of `weekday` (0=Mon..6=Sun) in `month`, or last when `n == -1`."""
    if n == -1:
        if month == 12:
            last_day = date(year, 12, 31)
        else:
            last_day = date(year, month + 1, 1) - timedelta(days=1)
        offset = (last_day.weekday() - weekday) % 7
        return last_day - timedelta(days=offset)
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (n - 1) * 7)


def _monday_before(year: int, month: int, day: int) -> date:
    """The Monday strictly before `(year, month, day)`."""
    target = date(year, month, day)
    offset = (target.weekday() - 0) % 7 or 7
    return target - timedelta(days=offset)


def _us_observances(year: int) -> dict[date, list[str]]:
    easter = _easter(year)
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    entries = [
        (date(year, 1, 1), "New Year's Day"),
        (_nth_weekday(year, 1, 0, 3), "Martin Luther King Jr. Day"),
        (date(year, 2, 14), "Valentine's Day"),
        (_nth_weekday(year, 2, 0, 3), "Presidents' Day"),
        (date(year, 3, 17), "St. Patrick's Day"),
        (easter, "Easter"),
        (_nth_weekday(year, 5, 6, 2), "Mother's Day"),
        (_nth_weekday(year, 5, 0, -1), "Memorial Day"),
        (_nth_weekday(year, 6, 6, 3), "Father's Day"),
        (date(year, 6, 19), "Juneteenth"),
        (date(year, 7, 4), "Independence Day"),
        (_nth_weekday(year, 9, 0, 1), "Labor Day"),
        (_nth_weekday(year, 10, 0, 2), "Indigenous Peoples' Day"),
        (date(year, 10, 31), "Halloween"),
        (date(year, 11, 11), "Veterans Day"),
        (thanksgiving, "Thanksgiving"),
        (thanksgiving + timedelta(days=1), "Black Friday"),
        (date(year, 12, 24), "Christmas Eve"),
        (date(year, 12, 25), "Christmas Day"),
        (date(year, 12, 31), "New Year's Eve"),
    ]
    return _group(entries)


def _ca_observances(year: int) -> dict[date, list[str]]:
    easter = _easter(year)
    entries = [
        (date(year, 1, 1), "New Year's Day"),
        (date(year, 2, 14), "Valentine's Day"),
        (_nth_weekday(year, 2, 0, 3), "Family Day"),
        (easter - timedelta(days=2), "Good Friday"),
        (easter, "Easter"),
        (_nth_weekday(year, 5, 6, 2), "Mother's Day"),
        (_monday_before(year, 5, 25), "Victoria Day"),
        (_nth_weekday(year, 6, 6, 3), "Father's Day"),
        (date(year, 7, 1), "Canada Day"),
        (_nth_weekday(year, 9, 0, 1), "Labour Day"),
        (date(year, 9, 30), "National Day for Truth and Reconciliation"),
        (_nth_weekday(year, 10, 0, 2), "Thanksgiving"),
        (date(year, 10, 31), "Halloween"),
        (date(year, 11, 11), "Remembrance Day"),
        (date(year, 12, 24), "Christmas Eve"),
        (date(year, 12, 25), "Christmas Day"),
        (date(year, 12, 26), "Boxing Day"),
        (date(year, 12, 31), "New Year's Eve"),
    ]
    return _group(entries)


def _gb_observances(year: int) -> dict[date, list[str]]:
    easter = _easter(year)
    entries = [
        (date(year, 1, 1), "New Year's Day"),
        (date(year, 2, 14), "Valentine's Day"),
        (easter - timedelta(days=2), "Good Friday"),
        (easter, "Easter"),
        (easter + timedelta(days=1), "Easter Monday"),
        (_nth_weekday(year, 5, 0, 1), "Early May Bank Holiday"),
        (_nth_weekday(year, 5, 0, -1), "Spring Bank Holiday"),
        (_nth_weekday(year, 8, 0, -1), "Summer Bank Holiday"),
        (date(year, 10, 31), "Halloween"),
        (date(year, 11, 5), "Guy Fawkes Night"),
        (_nth_weekday(year, 11, 6, 2), "Remembrance Sunday"),
        (date(year, 12, 24), "Christmas Eve"),
        (date(year, 12, 25), "Christmas Day"),
        (date(year, 12, 26), "Boxing Day"),
        (date(year, 12, 31), "New Year's Eve"),
    ]
    return _group(entries)


def _au_observances(year: int) -> dict[date, list[str]]:
    easter = _easter(year)
    entries = [
        (date(year, 1, 1), "New Year's Day"),
        (date(year, 1, 26), "Australia Day"),
        (date(year, 2, 14), "Valentine's Day"),
        (easter - timedelta(days=2), "Good Friday"),
        (easter, "Easter"),
        (easter + timedelta(days=1), "Easter Monday"),
        (date(year, 4, 25), "Anzac Day"),
        (_nth_weekday(year, 5, 6, 2), "Mother's Day"),
        (_nth_weekday(year, 9, 6, 1), "Father's Day"),
        (date(year, 10, 31), "Halloween"),
        (date(year, 12, 24), "Christmas Eve"),
        (date(year, 12, 25), "Christmas Day"),
        (date(year, 12, 26), "Boxing Day"),
        (date(year, 12, 31), "New Year's Eve"),
    ]
    return _group(entries)


def _intl_observances(year: int) -> dict[date, list[str]]:
    entries = [
        (date(year, 1, 1), "New Year's Day"),
        (date(year, 3, 8), "International Women's Day"),
        (date(year, 4, 1), "April Fools' Day"),
        (date(year, 4, 22), "Earth Day"),
        (date(year, 5, 1), "International Workers' Day"),
        (date(year, 10, 31), "Halloween"),
        (date(year, 12, 31), "New Year's Eve"),
    ]
    return _group(entries)


def _group(entries: Sequence[tuple[date, str]]) -> dict[date, list[str]]:
    grouped: dict[date, list[str]] = {}
    for day, name in entries:
        grouped.setdefault(day, []).append(name)
    return grouped


_BUILDERS = {
    "US": _us_observances,
    "CA": _ca_observances,
    "GB": _gb_observances,
    "AU": _au_observances,
    "INTL": _intl_observances,
}


def observances_on(day: date, calendars: Sequence[str]) -> tuple[str, ...]:
    """Deduplicated ASCII observance names for `day` across `calendars`."""
    codes = parse_calendars(calendars)
    if not codes:
        return ()
    names: list[str] = []
    for code in codes:
        for name in _BUILDERS[code](day.year).get(day, ()):
            if name not in names:
                names.append(name)
    return tuple(names)


def observance_window(today: date, calendars: Sequence[str]) -> str:
    """Formats Yesterday/Today/Tomorrow observances, or empty string when none."""
    if not calendars:
        return ""
    codes = parse_calendars(calendars)
    offsets = (
        ("Yesterday", today - timedelta(days=1)),
        ("Today", today),
        ("Tomorrow", today + timedelta(days=1)),
    )
    parts: list[str] = []
    for label, day in offsets:
        names = observances_on(day, codes)
        if names:
            parts.append(f"{label}: {', '.join(names)}.")
    return " ".join(parts)
