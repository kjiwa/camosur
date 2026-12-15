from datetime import datetime, time
from zoneinfo import ZoneInfo

from camosur.brain.lines import local_time
from camosur.brain.timers import (
    REFLECT_AT,
    TICK_SECONDS,
    reflection_due,
    reflection_slot,
)

ZONE = ZoneInfo("America/Los_Angeles")


def local(*args):
    return datetime(*args)


def test_constants():
    assert TICK_SECONDS == 300
    assert REFLECT_AT == time(4, 30)


def test_slot_is_the_latest_0430_at_or_before_now():
    assert reflection_slot(local(2026, 11, 20, 4, 29)) == local(2026, 11, 19, 4, 30)
    assert reflection_slot(local(2026, 11, 20, 4, 30)) == local(2026, 11, 20, 4, 30)
    assert reflection_slot(local(2026, 11, 20, 23, 0)) == local(2026, 11, 20, 4, 30)


def test_slot_holds_across_a_dst_change_in_the_config_zone():
    config = type("C", (), {"zone": ZONE})()
    before = datetime(2026, 11, 1, 11, 29, tzinfo=ZoneInfo("UTC")).timestamp()
    at = datetime(2026, 11, 1, 12, 30, tzinfo=ZoneInfo("UTC")).timestamp()
    assert reflection_slot(local_time(config, before)) == local(2026, 10, 31, 4, 30)
    assert reflection_slot(local_time(config, at)) == local(2026, 11, 1, 4, 30)


def test_due_when_never_reflected_or_a_night_was_missed():
    now = local(2026, 11, 20, 9, 0)
    assert reflection_due({}, now)
    assert reflection_due({"reflected_night": "2026-11-18"}, now)


def test_not_due_once_the_slot_night_is_recorded():
    now = local(2026, 11, 20, 9, 0)
    assert not reflection_due({"reflected_night": "2026-11-20"}, now)
    assert not reflection_due(
        {"reflected_night": "2026-11-20"}, local(2026, 11, 21, 4, 29)
    )


def test_custom_reflection_time():
    at = time(6, 15)
    assert reflection_slot(local(2026, 11, 20, 6, 14), at=at) == local(
        2026, 11, 19, 6, 15
    )
    assert reflection_slot(local(2026, 11, 20, 6, 15), at=at) == local(
        2026, 11, 20, 6, 15
    )
    assert reflection_due(
        {"reflected_night": "2026-11-19"}, local(2026, 11, 20, 6, 15), at=at
    )
    assert not reflection_due(
        {"reflected_night": "2026-11-19"}, local(2026, 11, 20, 6, 14), at=at
    )
