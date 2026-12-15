"""The brain's schedules, as pure functions of the local wall clock."""

from datetime import datetime, time, timedelta

TICK_SECONDS = 300
REFLECT_AT = time(4, 30)


def reflection_slot(local_now: datetime, at: time = REFLECT_AT) -> datetime:
    """The latest `at` (default 04:30) at or before `local_now`, in the same (naive local) clock."""
    today = datetime.combine(local_now.date(), at)
    return today if local_now >= today else today - timedelta(days=1)


def reflection_due(state: dict, local_now: datetime, at: time = REFLECT_AT) -> bool:
    """True when the night of the latest slot has not been reflected."""
    return (
        state.get("reflected_night", "")
        < reflection_slot(local_now, at=at).date().isoformat()
    )
