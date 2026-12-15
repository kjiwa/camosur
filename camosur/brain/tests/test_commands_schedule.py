from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from camosur.brain.chat.store import chat_store
from camosur.brain.commands import run
from camosur.brain.tests.commands_support import CONFIG, LOCAL, ask
from camosur.shared.keys import SCHEDULE_KEY

LA = ZoneInfo("America/Los_Angeles")
WEEK_LINES = ["mon-fri 09:00-12:00 19:00-23:00", "sat,sun 10:00-14:00"]


def stored(store):
    return store.db.get(*SCHEDULE_KEY)


def test_schedule_shows_the_week_by_identical_days_and_the_next_window(store):
    assert ask(store, "schedule") == [*WEEK_LINES, "next window Sat 10:00"]
    assert ask(store, "schedule show") == ask(store, "schedule")


def test_with_nothing_stored_nothing_is_scheduled(store):
    assert run(store, CONFIG, LOCAL, "schedule").lines == [
        "no windows scheduled",
        "no window scheduled",
    ]


def test_set_replaces_exactly_those_days_and_merges_overlaps(store):
    reply = ask(store, "schedule set sat,sun 10:30-12:00 10:00-11:00 21:00-01:30")

    assert reply == [
        "mon-fri 09:00-12:00 19:00-23:00",
        "sat,sun 10:00-12:00 21:00-01:30",
    ]
    assert stored(store)["week"]["fri"] == ["09:00-12:00", "19:00-23:00"]
    assert stored(store)["week"]["sat"] == ["10:00-12:00", "21:00-01:30"]


def test_set_on_a_range_splits_the_collapsed_week(store):
    ask(store, "schedule")
    assert ask(store, "schedule set wed 08:00-09:00") == [
        "mon,tue,thu,fri 09:00-12:00 19:00-23:00",
        "wed 08:00-09:00",
        "sat,sun 10:00-14:00",
    ]
    assert ask(store, "schedule set daily 07:00-08:00") == ["daily 07:00-08:00"]


def test_clear_removes_those_days(store):
    assert ask(store, "schedule clear weekdays") == ["sat,sun 10:00-14:00"]
    assert ask(store, "schedule clear daily") == ["no windows scheduled"]
    assert stored(store)["week"]["mon"] == []


def test_add_stores_a_one_off_with_an_offset_and_lists_it_with_its_id(store):
    assert ask(store, "schedule add tomorrow 10:00-11:30") == [
        "added one-off 1: Sat 2026-11-21 10:00-11:30"
    ]
    assert ask(store, "schedule add 2026-11-22 21:00-01:00")[0].startswith(
        "added one-off 2"
    )
    assert stored(store)["extra"][0] == {
        "id": 1,
        "start": "2026-11-21T10:00:00-08:00",
        "end": "2026-11-21T11:30:00-08:00",
    }
    assert ask(store, "schedule")[2:] == [
        "one-off 1: Sat 2026-11-21 10:00-11:30",
        "one-off 2: Sun 2026-11-22 21:00-01:00",
        "next window Sat 10:00",
    ]


def test_add_takes_a_day_name_as_the_next_one(store):
    assert ask(store, "schedule add fri 10:00-11:00") == [
        "added one-off 1: Fri 2026-11-27 10:00-11:00"
    ]


def test_a_window_already_over_is_refused(store):
    assert ask(store, "schedule add today 08:00-09:00") == [
        'that window is over; "schedule add" takes a later date or time'
    ]
    assert "extra" not in stored(store) or stored(store)["extra"] == []


def test_rm_removes_a_one_off_and_names_the_listing_when_it_is_unknown(store):
    ask(store, "schedule add tomorrow 10:00-11:30")
    assert ask(store, "schedule rm 1") == ["removed one-off 1"]
    assert stored(store)["extra"] == []
    assert ask(store, "schedule rm 1") == ['no one-off window 1; "schedule" lists ids']
    assert ask(store, "schedule rm x") == ['bad id "x"; ids are numbers']


def test_a_write_prunes_the_one_offs_that_ended(store):
    ask(store, "schedule add tomorrow 10:00-11:30")
    later = datetime(2026, 11, 22, 8, tzinfo=LA)

    assert run(store, CONFIG, later, "schedule set mon 08:00-09:00").ok
    assert stored(store)["extra"] == []


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (
            "schedule set funday 09:00-10:00",
            'bad days "funday"; use mon, mon-fri, sat,sun, daily, weekdays or weekends',
        ),
        ("schedule set mon 9-10", 'bad window "9-10"; use HH:MM-HH:MM, 24-hour'),
        (
            "schedule set mon 09:00-09:00",
            'window "09:00-09:00" is empty; use HH:MM-HH:MM',
        ),
        ("schedule set mon", "usage: schedule set [network] <days> <HH:MM-HH:MM>..."),
        ("schedule clear", "usage: schedule clear [network] <days>"),
        (
            "schedule add someday 09:00-10:00",
            'bad date "someday"; use YYYY-MM-DD, today, tomorrow or a day name',
        ),
        ("schedule add tomorrow", "usage: schedule add [network] <date> <HH:MM-HH:MM>"),
    ],
)
def test_errors_name_the_form_to_use(store, text, error):
    (line,) = ask(store, text)

    assert line.startswith(error)
    assert line == error or line.endswith('"help schedule" shows the forms')


def test_per_network_schedule_override_and_reset(store):
    from dataclasses import replace

    from camosur.brain.config import NetworkConfig
    from camosur.brain.tests.commands_support import CONFIG

    multi = replace(
        CONFIG,
        networks={
            "efnet": NetworkConfig("efnet", ("camosur",), ("*!*o@h",)),
            "tilde": NetworkConfig("tilde", ("camosur",), ("*!*o@h",)),
        },
    )
    assert (
        ask(store, "schedule show tilde", config=multi)[-1]
        == "(tilde inherits global schedule)"
    )
    reply = ask(store, "schedule set tilde mon 10:00-11:00", config=multi)
    assert reply[0] == "[tilde] mon 10:00-11:00"
    assert chat_store(store).has_network_week("tilde")
    assert not chat_store(store).has_network_week("efnet")
    assert ask(store, "schedule reset tilde", config=multi) == [
        "reset tilde schedule to inherit global"
    ]
    assert not chat_store(store).has_network_week("tilde")
    assert ask(store, "schedule reset tilde", config=multi) == [
        "tilde already inherits the global schedule"
    ]
