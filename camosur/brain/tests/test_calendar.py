from datetime import date

import pytest

from camosur.brain.calendar import (
    CALENDARS,
    _easter,
    observance_window,
    observances_on,
    parse_calendar,
    parse_calendars,
)


def test_parse_calendar_and_dedup():
    assert parse_calendar(" us ") == "US"
    assert parse_calendars(["ca", "US", "ca", "intl"]) == ("CA", "US", "INTL")
    with pytest.raises(ValueError, match="unknown calendar"):
        parse_calendar("JP")


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (2024, date(2024, 3, 31)),
        (2025, date(2025, 4, 20)),
        (2026, date(2026, 4, 5)),
        (2027, date(2027, 3, 28)),
    ],
)
def test_easter_dates(year, expected):
    assert _easter(year) == expected


def test_observances_across_all_calendars():
    assert observances_on(date(2026, 11, 26), ["US"]) == ("Thanksgiving",)
    assert observances_on(date(2026, 10, 12), ["CA"]) == ("Thanksgiving",)
    assert observances_on(date(2026, 5, 18), ["CA"]) == ("Victoria Day",)
    assert observances_on(date(2026, 11, 5), ["GB"]) == ("Guy Fawkes Night",)
    assert observances_on(date(2026, 4, 25), ["AU"]) == ("Anzac Day",)
    assert observances_on(date(2026, 4, 22), ["INTL"]) == ("Earth Day",)


def test_observance_window_thanksgiving_to_black_friday():
    assert (
        observance_window(date(2026, 11, 27), ["US"])
        == "Yesterday: Thanksgiving. Today: Black Friday."
    )
    assert observance_window(date(2026, 11, 15), ["US"]) == ""
    assert observance_window(date(2026, 11, 27), []) == ""


def test_observance_window_year_boundary():
    assert (
        observance_window(date(2026, 12, 31), ["US"])
        == "Today: New Year's Eve. Tomorrow: New Year's Day."
    )
    assert (
        observance_window(date(2027, 1, 1), ["US"])
        == "Yesterday: New Year's Eve. Today: New Year's Day."
    )


def test_multi_calendar_deduplication_and_ascii():
    assert observances_on(date(2026, 10, 31), ["US", "CA", "GB", "AU", "INTL"]) == (
        "Halloween",
    )
    for cal in CALENDARS:
        for month in range(1, 13):
            for day in range(1, 29):
                for name in observances_on(date(2026, month, day), [cal]):
                    assert name.isascii()
