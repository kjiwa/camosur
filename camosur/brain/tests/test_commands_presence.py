from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from camosur.brain.chat.store import chat_store
from camosur.brain.commands import run
from camosur.brain.config import NetworkConfig
from camosur.brain.tests.commands_support import CONFIG, ask
from camosur.shared.keys import SCHEDULE_KEY

LA = ZoneInfo("America/Los_Angeles")


def at(hour, minute=0, day=20):
    return datetime(2026, 11, day, hour, minute, tzinfo=LA)


def state_of(store, network="efnet"):
    return store.presence(network)


def one_offs(store):
    return store.db.get(*SCHEDULE_KEY)["extra"]


def test_presence_reports_what_status_reports(store):
    for when in (at(20), at(14), at(8, 30), at(23, 30)):
        assert ask(store, "presence", when) == ask(store, "status", when)
    assert ask(store, "presence", at(14)) == ["away; next window 19:00"]
    assert ask(store, "presence show", at(14)) == ask(store, "presence", at(14))


def test_here_arrives_now_for_fifteen_minutes_and_adds_the_window(store):
    assert ask(store, "presence here", at(14)) == ["here until 14:15"]
    assert state_of(store) == {
        "here": True,
        "until": "2026-11-20T14:15:00",
        "window_end": "2026-11-20T14:15:00",
        "since": "2026-11-20T14:00:00",
    }
    assert one_offs(store) == [
        {
            "id": 1,
            "start": "2026-11-20T14:00:00-08:00",
            "end": "2026-11-20T14:15:00-08:00",
        }
    ]
    assert ask(store, "presence", at(14, 5)) == ["here until 14:15"]


def test_here_chains_into_an_overlapping_weekly_window(store):
    assert ask(store, "presence here 1h", at(18, 30)) == ["here until 23:00"]
    assert state_of(store)["until"] == "2026-11-20T23:00:00"
    assert state_of(store)["window_end"] == "2026-11-20T23:00:00"


def test_presence_shows_window_end_when_it_differs_from_until(store):
    store.update_presence(
        "efnet",
        {
            "here": True,
            "until": "2026-11-20T20:10:00",
            "window_end": "2026-11-20T23:00:00",
            "since": "2026-11-20T19:00:00",
        },
    )
    assert ask(store, "presence", at(20)) == ["here until 20:10; window ends 23:00"]


@pytest.mark.parametrize(
    ("stay", "until"),
    [("5m", "14:05"), ("90m", "15:30"), ("2h", "16:00"), ("4h", "18:00")],
)
def test_here_takes_a_duration(store, stay, until):
    assert ask(store, f"presence here {stay}", at(14))[0].startswith(
        f"here until {until}"
    )


@pytest.mark.parametrize("stay", ["4m", "241m", "5h", "0m"])
def test_here_refuses_a_stay_outside_five_minutes_to_four_hours(store, stay):
    assert ask(store, f"presence here {stay}", at(14)) == [
        'stay is 5m to 4h; try "presence here 15m"'
    ]
    assert state_of(store) == {}


@pytest.mark.parametrize("stay", ["soon", "15", "1.5h", "-5m", "15 m"])
def test_here_refuses_a_bad_duration(store, stay):
    (line,) = ask(store, f"presence here {stay}", at(14))

    assert line.startswith("bad duration") or line.startswith("usage:")


def test_here_ignores_rest_and_keeps_the_other_state(store):
    store.update_presence(
        "efnet",
        {
            "here": False,
            "rested_until": "2026-11-20T15:00:00",
        },
    )
    store.update_pk_state("PRIV#efnet#bob", {"answered": "x"})

    ask(store, "presence here 30m", at(14))

    state = store.presence("efnet")
    assert "rested_until" not in state
    assert state["here"] is True
    assert store.pk_state("PRIV#efnet#bob")["answered"] == "x"


def test_here_counts_real_time_across_the_spring_change(store):
    assert ask(store, "presence here 2h", at(0, 30, 8).replace(month=3)) == [
        "here until 03:30"
    ]
    assert store.presence("efnet")["until"] == "2026-03-08T03:30:00"
    assert one_offs(store)[0]["end"] == "2026-03-08T03:30:00-07:00"


def test_away_leaves_now_ends_the_one_off_and_rests_for_an_hour(store):
    ask(store, "presence here 1h", at(14))

    assert ask(store, "presence away", at(14, 20)) == ["away; next window 19:00"]

    state = store.presence("efnet")
    assert state["here"] is False
    assert state["rested_until"] == at(15, 20).replace(tzinfo=None).isoformat()
    assert one_offs(store) == []


def test_a_rest_that_ends_before_the_next_window_is_not_reported(store):
    ask(store, "presence here", at(16))
    assert ask(store, "presence away", at(16, 1)) == ["away; next window 19:00"]
    assert ask(store, "presence", at(16, 30)) == ["away; next window 19:00"]


def test_a_rest_that_covers_the_next_window_start_is_reported(store):
    ask(store, "presence here", at(18, 30))
    assert ask(store, "presence away", at(18, 40)) == ["away, resting until 19:40"]


def test_away_inside_a_weekly_window_stays_away_until_the_rest_ends(store):
    ask(store, "presence here", at(20))
    assert ask(store, "presence away", at(20, 5)) == ["away, resting until 21:05"]


def test_away_with_no_one_off_and_no_state_only_rests(store):
    assert ask(store, "presence away", at(14)) == ["away; next window 19:00"]
    assert state_of(store) == {
        "here": False,
        "rested_until": at(15).replace(tzinfo=None).isoformat(),
    }
    assert one_offs(store) == []


def test_a_one_off_that_has_not_begun_survives_away(store):
    ask(store, "schedule add today 16:00-17:00", at(14))
    ask(store, "presence away", at(14, 5))
    assert len(one_offs(store)) == 1


def test_presence_here_with_no_schedule_stored_still_works(store):
    result = run(store, CONFIG, at(14), "presence here")

    assert result.lines == ["here until 14:15"]


def test_multi_network_presence_show_here_and_away_are_isolated(store):
    multi = replace(
        CONFIG,
        networks={
            "efnet": NetworkConfig("efnet", ("camosur",), ("*!*o@h",)),
            "tilde": NetworkConfig("tilde", ("camosur",), ("*!*o@h",)),
        },
    )
    assert ask(store, "presence here tilde 30m", at(14), config=multi) == [
        "here until 14:30"
    ]
    assert state_of(store, "tilde")["here"] is True
    assert state_of(store, "efnet") == {}
    # Inheriting global schedule must not mutate SELF/SCHEDULE or create NET#tilde/SCHEDULE
    assert one_offs(store) == []
    assert not chat_store(store).has_network_week("tilde")
    assert ask(store, "presence show", at(14), config=multi) == [
        "efnet: away; next window 19:00",
        "tilde: here until 14:30",
    ]
    assert ask(store, "presence away tilde", at(14, 10), config=multi) == [
        "away; next window 19:00"
    ]
    assert state_of(store, "tilde")["here"] is False
