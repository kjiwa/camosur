import random
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from camosur.brain.chat import presence, schedule
from camosur.brain.chat.schedule import DAYS, OneOff, ScheduleError, Span, Week

ZONE = ZoneInfo("America/Los_Angeles")
SATURDAY = date(2026, 11, 7)


def spans(*texts):
    return tuple(Span.parse(t) for t in texts)


def week_of(**by_group):
    week = Week()
    for group, texts in by_group.items():
        week = week.with_days(
            schedule.parse_days(group.replace("_", ",")), spans(*texts)
        )
    return week


def test_span_parses_and_prints_hh_mm():
    assert Span.parse("07:30-08:15") == Span(time(7, 30), time(8, 15))
    assert str(Span.parse("21:00-01:30")) == "21:00-01:30"


@pytest.mark.parametrize(
    "text",
    ["", "7:30-8:15", "07:30", "07:30-25:00", "07:30-07:30", "a-b", "07:30-08:15x"],
)
def test_a_bad_span_is_refused_with_the_form_to_use(text):
    with pytest.raises(ScheduleError, match="HH:MM-HH:MM"):
        Span.parse(text)


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("mon", ["mon"]),
        ("MON-fri", ["mon", "tue", "wed", "thu", "fri"]),
        ("sat,sun", ["sat", "sun"]),
        ("sun,mon", ["mon", "sun"]),
        ("daily", list(DAYS)),
        ("weekdays", ["mon", "tue", "wed", "thu", "fri"]),
        ("weekends", ["sat", "sun"]),
        ("mon-wed,fri,wed", ["mon", "tue", "wed", "fri"]),
        ("weekdays,sat", ["mon", "tue", "wed", "thu", "fri", "sat"]),
    ],
)
def test_parse_days_names_each_day_once_in_week_order(text, names):
    assert [DAYS[i] for i in schedule.parse_days(text)] == names


@pytest.mark.parametrize(
    "text", ["", "funday", "fri-mon", "mon-", "mon,,tue", "mon-fri-sun"]
)
def test_a_bad_day_list_is_refused_with_the_forms_to_use(text):
    with pytest.raises(ScheduleError, match="mon-fri"):
        schedule.parse_days(text)


def test_merge_joins_overlapping_and_touching_spans_in_order():
    assert schedule.merge(spans("12:00-13:00", "07:30-08:15", "08:00-09:00")) == spans(
        "07:30-09:00", "12:00-13:00"
    )
    assert schedule.merge(spans("07:00-08:00", "08:00-09:00")) == spans("07:00-09:00")
    assert schedule.merge(spans("07:00-10:00", "08:00-09:00")) == spans("07:00-10:00")


def test_merge_keeps_a_past_midnight_span_whole_and_absorbs_what_it_covers():
    assert schedule.merge(spans("21:00-01:30", "23:00-23:45")) == spans("21:00-01:30")
    assert schedule.merge(spans("21:00-01:30", "23:00-02:00")) == spans("21:00-02:00")
    assert schedule.merge(spans("21:00-01:30", "10:00-11:00")) == spans(
        "10:00-11:00", "21:00-01:30"
    )


def test_merge_never_yields_a_span_longer_than_a_day():
    (merged,) = schedule.merge(spans("00:00-23:59", "23:00-02:00"))
    assert merged == Span.parse("00:00-23:59")


def test_merge_is_idempotent_and_leaves_no_overlap():
    rng = random.Random(3)
    for _ in range(200):
        raw = []
        while len(raw) < rng.randint(1, 6):
            start, end = rng.randrange(1440), rng.randrange(1440)
            if start != end:
                raw.append(Span(time(*divmod(start, 60)), time(*divmod(end, 60))))
        once = schedule.merge(raw)
        assert schedule.merge(once) == once
        ordered = list(once)
        assert ordered == sorted(ordered)
        minutes = [(s.start.hour * 60 + s.start.minute, _end(s)) for s in ordered]
        for (_, end), (start, _) in zip(minutes, minutes[1:], strict=False):
            assert end < start
        for start, end in minutes:
            assert end - start < 1440


def _end(span):
    start = span.start.hour * 60 + span.start.minute
    end = span.end.hour * 60 + span.end.minute
    return end if end > start else end + 1440


def test_assigning_a_group_overwrites_exactly_those_days():
    week = week_of(daily=["09:00-10:00"])
    week = week.with_days(schedule.parse_days("sat,sun"), spans("21:00-01:30"))
    week = week.with_days(schedule.parse_days("mon-fri"), spans("07:30-08:15"))
    week = week.with_days(schedule.parse_days("wed"), ())

    assert week.days[0] == spans("07:30-08:15")
    assert week.days[2] == ()
    assert week.days[5] == week.days[6] == spans("21:00-01:30")


def test_collapse_shows_identical_days_together():
    week = week_of(
        mon_tue_wed_thu_fri=["07:30-08:15", "12:10-13:00", "19:30-23:45"],
        sat_sun=["10:00-13:00", "21:00-01:30"],
    )
    assert schedule.collapse(week) == [
        "mon-fri 07:30-08:15 12:10-13:00 19:30-23:45",
        "sat,sun 10:00-13:00 21:00-01:30",
    ]


def test_collapse_names_runs_and_lists_and_skips_empty_days():
    week = week_of(
        mon_tue_thu=["09:00-10:00"], sat=["09:00-10:00"], fri=["11:00-12:00"]
    )
    assert schedule.collapse(week) == [
        "mon,tue,thu,sat 09:00-10:00",
        "fri 11:00-12:00",
    ]
    assert schedule.collapse(week_of(daily=["09:00-10:00"])) == ["daily 09:00-10:00"]
    assert schedule.collapse(Week()) == []


def test_collapse_round_trips_through_set():
    week = week_of(mon_tue_wed=["09:00-10:00"], thu_sat=["10:00-11:30", "20:00-02:00"])
    rebuilt = Week()
    for line in schedule.collapse(week):
        days, _, rest = line.partition(" ")
        rebuilt = rebuilt.with_days(schedule.parse_days(days), spans(*rest.split()))
    assert rebuilt == week


def test_windows_cross_midnight_and_belong_to_their_start_day():
    week = week_of(sat_sun=["10:00-13:00", "21:00-01:30"])
    assert week.windows(SATURDAY) == [
        (datetime(2026, 11, 7, 10), datetime(2026, 11, 7, 13)),
        (datetime(2026, 11, 7, 21), datetime(2026, 11, 8, 1, 30)),
    ]
    assert week.windows(date(2026, 11, 6)) == []


def test_item_round_trip_keeps_all_seven_days_and_the_one_offs():
    start = datetime(2026, 11, 20, 20, tzinfo=ZONE)
    week = week_of(sat=["10:00-13:00"]).with_extra(start, start + timedelta(minutes=15))
    item = week.to_item()

    assert list(item["week"]) == list(DAYS)
    assert item["week"]["sat"] == ["10:00-13:00"]
    assert item["week"]["mon"] == []
    assert item["extra"] == [
        {
            "id": 1,
            "start": "2026-11-20T20:00:00-08:00",
            "end": "2026-11-20T20:15:00-08:00",
        }
    ]
    assert Week.from_item(item, ZONE) == week


def test_a_missing_item_is_an_empty_week_and_no_windows():
    week = Week.from_item({}, ZONE)

    assert week == Week()
    assert week.windows(SATURDAY) == []
    assert presence.window_end(week, datetime(2026, 11, 7, 12)) is None
    assert week.next_start(datetime(2026, 11, 7, 12)) is None


def test_one_offs_are_ids_that_do_not_repeat_among_the_live_ones():
    at = datetime(2026, 11, 20, 20, tzinfo=ZONE)
    week = Week().with_extra(at, at + timedelta(hours=1))
    week = week.with_extra(at + timedelta(days=1), at + timedelta(days=1, hours=1))
    assert [o.id for o in week.extra] == [1, 2]
    week = week.without_extra(1).with_extra(
        at + timedelta(days=2), at + timedelta(days=2, hours=1)
    )
    assert [o.id for o in week.extra] == [2, 3]
    with pytest.raises(ScheduleError, match="schedule"):
        week.without_extra(9)


def test_pruning_drops_only_the_expired_one_offs():
    at = datetime(2026, 11, 20, 20, tzinfo=ZONE)
    week = Week().with_extra(at, at + timedelta(hours=1))
    week = week.with_extra(at + timedelta(hours=3), at + timedelta(hours=4))

    assert week.pruned(at + timedelta(minutes=30)) == week
    assert [o.id for o in week.pruned(at + timedelta(hours=1)).extra] == [2]
    assert week.pruned(at + timedelta(hours=5)).extra == ()


def test_a_one_off_ends_where_it_covers_now_and_vanishes_when_it_never_began():
    at = datetime(2026, 11, 20, 20, tzinfo=ZONE)
    week = Week().with_extra(at - timedelta(minutes=10), at + timedelta(hours=1))
    week = week.with_extra(at, at + timedelta(hours=2))
    week = week.with_extra(at + timedelta(hours=3), at + timedelta(hours=4))

    ended = week.ending(at)

    assert [(o.id, o.end) for o in ended.extra] == [
        (1, at),
        (3, at + timedelta(hours=4)),
    ]


def test_one_off_windows_join_the_weekly_ones_and_the_latest_end_wins():
    week = week_of(fri=["19:00-21:00"])
    start = datetime(2026, 11, 20, 20, tzinfo=ZONE)
    week = week.with_extra(start, start + timedelta(hours=2))

    assert week.windows(date(2026, 11, 20)) == [
        (datetime(2026, 11, 20, 19), datetime(2026, 11, 20, 21)),
        (datetime(2026, 11, 20, 20), datetime(2026, 11, 20, 22)),
    ]
    assert presence.window_end(week, datetime(2026, 11, 20, 20, 30)) == datetime(
        2026, 11, 20, 22
    )


def test_a_one_off_in_another_offset_reads_as_local_wall_time():
    spring = OneOff(
        1,
        datetime(2026, 3, 8, 1, 30, tzinfo=ZONE),
        datetime(2026, 3, 8, 3, 30, tzinfo=ZONE),
    )
    item = Week(extra=(spring,)).to_item()
    assert item["extra"][0]["start"].endswith("-08:00")
    assert item["extra"][0]["end"].endswith("-07:00")
    utc = {
        **item["extra"][0],
        "start": "2026-03-08T09:30:00+00:00",
        "end": "2026-03-08T10:30:00+00:00",
    }
    week = Week.from_item({"extra": [utc]}, ZONE)

    assert week.windows(date(2026, 3, 8)) == [
        (datetime(2026, 3, 8, 1, 30), datetime(2026, 3, 8, 3, 30))
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-11-25", date(2026, 11, 25)),
        ("today", date(2026, 11, 20)),
        ("tomorrow", date(2026, 11, 21)),
        ("sat", date(2026, 11, 21)),
        ("fri", date(2026, 11, 27)),
        ("Thu", date(2026, 11, 26)),
    ],
)
def test_parse_date_takes_dates_today_tomorrow_and_the_next_day_name(text, expected):
    assert schedule.parse_date(text, date(2026, 11, 20)) == expected


@pytest.mark.parametrize("text", ["", "2026-13-01", "11/25", "someday", "weekdays"])
def test_a_bad_date_is_refused_with_the_forms_to_use(text):
    with pytest.raises(ScheduleError, match="YYYY-MM-DD"):
        schedule.parse_date(text, date(2026, 11, 20))


def test_next_start_looks_eight_days_ahead_and_is_the_earliest_start_after_now():
    week = week_of(mon=["09:00-10:00"], sat=["10:00-13:00"])
    friday = datetime(2026, 11, 20, 12)

    assert week.next_start(friday) == datetime(2026, 11, 21, 10)
    assert week.next_start(datetime(2026, 11, 21, 10)) == datetime(2026, 11, 23, 9)
    assert week_of(sat=["10:00-11:00"]).next_start(datetime(2026, 11, 21, 11)) == (
        datetime(2026, 11, 28, 10)
    )
    start = datetime(2026, 11, 20, 18, tzinfo=ZONE)
    extra = week.with_extra(start, start + timedelta(minutes=15))
    assert extra.next_start(friday) == datetime(2026, 11, 20, 18)
