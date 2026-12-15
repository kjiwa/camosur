import random
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from camosur.brain.chat import presence, schedule
from camosur.brain.chat.schedule import Week

TICK = timedelta(minutes=5)
START = datetime(2026, 11, 2)


def simulate(week, days=14, seed=7, start=START):
    rng = random.Random(seed)
    state: dict = {}
    now = start
    events = []
    while now < start + timedelta(days=days):
        before = presence.is_here(state, now)
        state, transition = presence.step(state, now, week, rng)
        events.append((now, before, state, transition))
        now += TICK
    return events


def test_windows_cross_midnight_and_split_by_start_day(week):
    saturday = week.windows(date(2026, 11, 7))
    assert saturday[-1] == (datetime(2026, 11, 7, 21), datetime(2026, 11, 8, 1, 30))
    friday = week.windows(date(2026, 11, 6))
    assert friday[0][0] == datetime(2026, 11, 6, 7, 30)
    assert all(end > start for start, end in friday + saturday)


def test_a_window_across_midnight_covers_the_next_morning(week):
    assert presence.window_end(week, datetime(2026, 11, 8, 0, 30)) == datetime(
        2026, 11, 8, 1, 30
    )
    assert presence.window_end(week, datetime(2026, 11, 8, 1, 30)) is None
    assert presence.window_end(week, datetime(2026, 11, 7, 15)) is None


def test_always_away_outside_the_windows(week):
    events = simulate(week)
    for now, _, state, _ in events:
        if presence.window_end(week, now) is None:
            assert not presence.is_here(state, now)


def test_sessions_never_overlap_and_end_at_their_window_end(week):
    events = simulate(week)
    arrivals = [(now, state) for now, _, state, t in events if t == "arrive"]
    assert len(arrivals) > 30
    previous_end = START
    for now, state in arrivals:
        until = datetime.fromisoformat(state["until"])
        assert now >= previous_end
        assert until == datetime.fromisoformat(state["window_end"])
        previous_end = until


def test_arrival_requires_a_window_and_is_never_while_here(week):
    for now, before, _, transition in simulate(week):
        if transition == "arrive":
            assert not before
            assert presence.window_end(week, now) is not None


def test_a_leave_sets_no_rest(week):
    leaves = [state for *_, state, t in simulate(week) if t in ("leave", "announce")]
    assert leaves
    assert all("rested_until" not in state for state in leaves)


def test_presence_away_rests_an_hour_and_blocks_a_summon(week):
    now = datetime(2026, 11, 7, 10, 30)
    state = {"here": False, "rested_until": (now + presence.REST).isoformat()}
    assert presence.REST == timedelta(minutes=60)
    assert presence.summon(state, now, week) is None
    assert presence.summon(state, now + presence.REST, week) is not None


def test_a_summon_after_a_window_end_leave_in_the_next_window_works(week):
    state = {
        "here": True,
        "until": "2026-11-02T08:15:00",
        "window_end": "2026-11-02T08:15:00",
    }
    left, _ = presence.step(state, datetime(2026, 11, 2, 8, 15), week, random.Random(1))
    next_window = datetime(2026, 11, 7, 10, 30)
    arrived = presence.summon(left, next_window, week)
    assert arrived["here"]
    assert arrived["until"] == arrived["window_end"]


def test_leaves_are_announced_about_half_the_time(week):
    kinds = [t for *_, t in simulate(week, days=60) if t in ("leave", "announce")]
    assert {"leave", "announce"} <= set(kinds)
    assert 0.3 < kinds.count("announce") / len(kinds) < 0.7


def test_is_here_expires_at_until():
    state = {"here": True, "until": "2026-11-02T08:00:00"}
    assert presence.is_here(state, datetime(2026, 11, 2, 7, 59))
    assert not presence.is_here(state, datetime(2026, 11, 2, 8, 0))
    assert not presence.is_here({}, datetime(2026, 11, 2, 8, 0))


def test_a_session_past_its_end_leaves_without_a_rest(week):
    state = {
        "here": True,
        "until": "2026-11-02T08:15:00",
        "window_end": "2026-11-02T08:15:00",
    }
    new, transition = presence.step(
        state, datetime(2026, 11, 2, 8, 15), week, random.Random(1)
    )
    assert transition in ("leave", "announce")
    assert not new["here"]
    assert "rested_until" not in new


def test_extend_keeps_a_session_at_least_ten_minutes_past_now_beyond_the_window():
    state = {
        "here": True,
        "until": "2026-11-02T08:00:00",
        "window_end": "2026-11-02T08:05:00",
    }
    now = datetime(2026, 11, 2, 7, 58)
    new = presence.extend(state, now)
    assert new["until"] == "2026-11-02T08:08:00"
    assert new["window_end"] == state["window_end"]
    assert presence.extend(new, datetime(2026, 11, 2, 7, 50)) is new


def test_extend_never_shortens_and_ignores_an_away_state():
    state = {"here": True, "until": "2026-11-02T09:00:00", "window_end": "x"}
    assert presence.extend(state, datetime(2026, 11, 2, 8, 0)) is state
    away = {"here": False, "until": "2026-11-02T07:00:00"}
    assert presence.extend(away, datetime(2026, 11, 2, 8, 0)) == away
    assert presence.extend({}, datetime(2026, 11, 2, 8, 0)) == {}


def test_a_session_stretched_past_the_window_end_leaves_without_a_rest():
    state = presence.extend(
        {
            "here": True,
            "until": "2026-11-02T08:00:00",
            "window_end": "2026-11-02T08:05:00",
        },
        datetime(2026, 11, 2, 7, 58),
    )
    new, _ = presence.step(state, datetime(2026, 11, 2, 8, 8), Week(), random.Random(1))
    assert not new["here"]
    assert "rested_until" not in new


def test_a_session_records_when_it_began(week):
    now = datetime(2026, 11, 7, 10, 30)
    state = presence.summon({}, now, week)

    assert state["since"] == now.isoformat()
    assert presence.extend(state, state_end(state))["since"] == now.isoformat()


def state_end(state):
    return datetime.fromisoformat(state["until"])


ZONE = ZoneInfo("America/Los_Angeles")
STORED = [
    {"here": True, "until": "2026-11-20T21:00:00", "window_end": "2026-11-20T23:45:00"},
    {
        "here": False,
        "rested_until": "2026-11-20T20:30:00.250000",
        "since": "2026-11-20T19:30:12.500000",
    },
    {"here": True, "until": "2026-03-08T02:30:00", "since": "2026-03-08T01:45:00"},
    {"here": True, "until": "2026-11-01T01:30:00", "window_end": "2026-11-01T01:59:59"},
    {},
]


@pytest.mark.parametrize("item", STORED)
def test_presence_state_serialises_to_the_stored_naive_strings(item):
    state = presence.PresenceState.from_item(item, ZONE)

    assert state.to_item(ZONE) == item
    assert list(state.to_item(ZONE)) == [
        k for k in ("here", "until", "window_end", "rested_until", "since") if k in item
    ]


def test_presence_state_times_are_local_and_aware():
    state = presence.PresenceState.from_item(STORED[0], ZONE)

    assert state.until == datetime(2026, 11, 20, 21, tzinfo=ZONE)
    assert state.until.utcoffset() == timedelta(hours=-8)
    assert state.rested_until is None


def test_presence_state_keeps_wall_time_across_the_daylight_saving_changes():
    gap = presence.PresenceState.from_item(STORED[2], ZONE)
    fold = presence.PresenceState.from_item(STORED[3], ZONE)

    assert gap.until.isoformat().startswith("2026-03-08T02:30:00")
    assert fold.until.hour == 1 and fold.until.minute == 30


LA = ZoneInfo("America/Los_Angeles")


def stored_week(days, extra=()):
    return Week.from_item({"week": days, "extra": list(extra)}, LA)


def one_off(number, start, end):
    return {"id": number, "start": start, "end": end}


def simulated_week(week, start, days=7):
    events = simulate(week, days=days, start=start)
    for now, _, state, _ in events:
        assert (presence.window_end(week, now) is not None) or not presence.is_here(
            state, now
        )
    return events


def test_a_week_across_the_spring_change_follows_the_naive_local_windows():
    week = stored_week(
        {"sat": ["21:00-01:30"], "sun": ["22:00-23:00"], "mon": ["08:00-09:00"]},
        [one_off(1, "2026-03-08T01:30:00-08:00", "2026-03-08T03:30:00-07:00")],
    )
    assert week.windows(date(2026, 3, 8)) == [
        (datetime(2026, 3, 8, 1, 30), datetime(2026, 3, 8, 3, 30)),
        (datetime(2026, 3, 8, 22), datetime(2026, 3, 8, 23)),
    ]

    events = simulated_week(week, datetime(2026, 3, 5))
    arrivals = [now for now, _, _, t in events if t == "arrive"]
    assert any(
        datetime(2026, 3, 8, 1, 30) <= now < datetime(2026, 3, 8, 3, 30)
        and presence.is_here(state, now)
        for now, _, state, _ in events
    )
    assert any(a.date() == date(2026, 3, 9) for a in arrivals)
    assert not any(
        datetime(2026, 3, 8, 3, 30) <= a < datetime(2026, 3, 8, 22) for a in arrivals
    )


def test_a_week_across_the_fall_change_follows_the_naive_local_windows():
    week = stored_week(
        {"sat": ["21:00-01:30"], "sun": ["09:00-10:00"]},
        [one_off(1, "2026-11-01T01:15:00-07:00", "2026-11-01T01:45:00-08:00")],
    )
    assert week.windows(date(2026, 11, 1))[0] == (
        datetime(2026, 11, 1, 1, 15),
        datetime(2026, 11, 1, 1, 45),
    )
    events = simulated_week(week, datetime(2026, 10, 29))
    assert any(
        t == "arrive" and now.date() == date(2026, 10, 31) for now, _, _, t in events
    )
    assert any(
        t == "arrive" and now.date() == date(2026, 11, 1) for now, _, _, t in events
    )


def test_overlapping_spans_merge_so_a_session_never_straddles_a_gap():
    week = stored_week({"mon": ["09:00-10:00"]}).with_days(
        (0,),
        tuple(map(schedule.Span.parse, ["09:00-10:00", "09:45-11:00", "12:00-12:30"])),
    )
    assert week.days[0] == tuple(
        map(schedule.Span.parse, ["09:00-11:00", "12:00-12:30"])
    )
    for _, _, state, t in simulated_week(week, datetime(2026, 11, 2), days=3):
        if t == "arrive":
            assert datetime.fromisoformat(state["window_end"]) in (
                datetime(2026, 11, 2, 11),
                datetime(2026, 11, 2, 12, 30),
            )


def test_a_past_midnight_span_keeps_a_session_running_into_the_next_day():
    week = stored_week({"fri": ["23:00-01:00"]})
    events = simulated_week(week, datetime(2026, 11, 6), days=2)
    arrivals = [(now, s) for now, _, s, t in events if t == "arrive"]
    assert arrivals
    assert all(
        datetime(2026, 11, 6, 23) <= now < datetime(2026, 11, 7, 1)
        for now, _ in arrivals
    )
    assert any(
        now.date() == date(2026, 11, 7) and presence.is_here(state, now)
        for now, _, state, _ in events
    )
    assert all(s["window_end"] == "2026-11-07T01:00:00" for _, s in arrivals)


def test_an_expired_one_off_opens_nothing_and_is_pruned_on_write():
    week = stored_week(
        {}, [one_off(1, "2026-11-03T09:00:00-08:00", "2026-11-03T10:00:00-08:00")]
    )
    now = datetime(2026, 11, 4, 9, 30, tzinfo=LA)

    assert not any(
        t == "arrive" for *_, t in simulate(week, days=2, start=datetime(2026, 11, 4))
    )
    assert week.pruned(now).extra == ()
    assert week.to_item()["extra"]


def test_a_one_off_opens_a_window_on_an_otherwise_silent_week():
    week = stored_week(
        {}, [one_off(1, "2026-11-04T09:00:00-08:00", "2026-11-04T10:00:00-08:00")]
    )
    arrivals = [
        (now, s)
        for now, _, s, t in simulate(week, days=3, start=datetime(2026, 11, 3))
        if t == "arrive"
    ]
    assert arrivals
    assert all(
        datetime(2026, 11, 4, 9) <= now < datetime(2026, 11, 4, 10)
        for now, _ in arrivals
    )


@pytest.mark.parametrize(
    ("name", "days", "extra", "now", "until", "step_now", "expected_end"),
    [
        (
            "one-off into weekly",
            {"tue": ["19:30-23:45"]},
            [one_off(1, "2026-11-24T18:38:00-08:00", "2026-11-24T19:38:00-08:00")],
            datetime(2026, 11, 24, 18, 38),
            datetime(2026, 11, 24, 19, 38),
            datetime(2026, 11, 24, 19, 39),
            datetime(2026, 11, 24, 23, 45),
        ),
        (
            "weekly into one-off",
            {"tue": ["19:30-21:00"]},
            [one_off(1, "2026-11-24T20:30:00-08:00", "2026-11-24T22:30:00-08:00")],
            datetime(2026, 11, 24, 19, 35),
            datetime(2026, 11, 24, 21, 0),
            datetime(2026, 11, 24, 21, 0),
            datetime(2026, 11, 24, 22, 30),
        ),
        (
            "touching spans",
            {"tue": ["19:30-21:00"]},
            [one_off(1, "2026-11-24T18:30:00-08:00", "2026-11-24T19:30:00-08:00")],
            datetime(2026, 11, 24, 18, 30),
            datetime(2026, 11, 24, 19, 30),
            datetime(2026, 11, 24, 19, 30),
            datetime(2026, 11, 24, 21, 0),
        ),
        (
            "past midnight",
            {"fri": ["23:00-01:00"], "sat": ["00:30-03:00"]},
            [],
            datetime(2026, 11, 20, 23, 15),
            datetime(2026, 11, 21, 1, 0),
            datetime(2026, 11, 21, 1, 0),
            datetime(2026, 11, 21, 3, 0),
        ),
        (
            "extend into later window",
            {"tue": ["18:00-19:00", "19:05-20:00"]},
            [],
            datetime(2026, 11, 24, 19, 8),
            datetime(2026, 11, 24, 19, 8),
            datetime(2026, 11, 24, 19, 8),
            datetime(2026, 11, 24, 20, 0),
        ),
        (
            "schedule added mid-session",
            {"tue": ["18:00-19:30"]},
            [one_off(1, "2026-11-24T19:15:00-08:00", "2026-11-24T21:30:00-08:00")],
            datetime(2026, 11, 24, 19, 0),
            datetime(2026, 11, 24, 19, 30),
            datetime(2026, 11, 24, 19, 30),
            datetime(2026, 11, 24, 21, 30),
        ),
    ],
)
def test_chained_windows_extend_window_end_and_step_never_leaves(
    name, days, extra, now, until, step_now, expected_end
):
    week = stored_week(days, extra)
    assert presence.window_end(week, now) == expected_end, name
    state = presence.here_fields(now, until)
    new, transition = presence.step(state, step_now, week, random.Random(0))
    assert transition == "extend", name
    assert new["here"] is True, name
    assert new["until"] == expected_end.isoformat(), name
    assert new["window_end"] == expected_end.isoformat(), name
    assert new["since"] == now.isoformat(), name
