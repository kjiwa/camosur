"""Spend caps: worst-case reservation, settlement and the normal/soft/hard state."""

import json
import math
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from typing import NamedTuple

from brain import llm
from brain.config import Budget, Route
from brain.store import Store

CHARS_PER_TOKEN = 3
SPOKE_RECENTLY_SECONDS = 600
STATE_MEANINGS = {
    "normal": "all replies on",
    "soft": "addressed replies only",
    "hard": "no model calls until the cap resets",
}


class Meter(NamedTuple):
    """Where one model call's spend is checked, recorded and reported."""

    store: Store
    now: datetime
    budget: Budget
    spend_today: Callable[[float], None]


class Reservation(NamedTuple):
    day: str
    month: str
    amount: float


def _message_chars(message: llm.Turn | dict) -> int:
    if isinstance(message, llm.Turn):
        total = len(message.text)
        total += sum(len(u.name) + len(json.dumps(u.input)) for u in message.tool_uses)
        total += sum(len(r.text) for r in message.tool_results)
        return total
    content = message["content"]
    return len(content if isinstance(content, str) else json.dumps(content))


def _tool_chars(tool: llm.ToolSpec | dict) -> int:
    if isinstance(tool, llm.ToolSpec):
        return len(tool.name) + len(tool.description) + len(json.dumps(tool.schema))
    return len(json.dumps(tool))


def chars(
    system: str,
    messages: Sequence[llm.Turn | dict],
    tools: Sequence[llm.ToolSpec | dict] | None,
) -> int:
    """The request's size in characters; neutral turns and tools count their JSON payloads."""
    total = len(system) + (sum(_tool_chars(t) for t in tools) if tools else 0)
    return total + sum(_message_chars(m) for m in messages)


def estimate(route: Route, chars: int) -> float:
    in_tokens = math.ceil(chars / CHARS_PER_TOKEN)
    return (
        in_tokens * route.input_usd_per_mtok
        + route.max_output_tokens * route.output_usd_per_mtok
    ) / 1_000_000


def cost(route: Route, input_tokens: int, output_tokens: int) -> float:
    return (
        input_tokens * route.input_usd_per_mtok
        + output_tokens * route.output_usd_per_mtok
    ) / 1_000_000


def state(day_usd: float, month_usd: float, budget: Budget) -> str:
    soft = (
        day_usd >= budget.usd_per_day * budget.soft_ratio
        or month_usd >= budget.usd_per_month * budget.soft_ratio
    )
    return "soft" if soft else "normal"


def status(store: Store, now: datetime, budget: Budget) -> str:
    """normal, soft or hard, from the stored hard marker and current spend."""
    if store.budget_state().get("hard_until", "") > now.date().isoformat():
        return "hard"
    return state(*store.spend(*_keys(now)), budget)


def reserve(
    store: Store, now: datetime, route: Route, chars: int, budget: Budget
) -> Reservation | None:
    """Reserves the worst-case cost; None means hard and no call may be made."""
    if status(store, now, budget) == "hard":
        return None
    day, month = _keys(now)
    amount = estimate(route, chars)
    if store.reserve(day, month, amount, budget.usd_per_day, budget.usd_per_month):
        return Reservation(day, month, amount)
    _mark_hard(store, now, amount, budget)
    return None


def call(
    meter: Meter,
    route: Route,
    system: str,
    messages: Sequence[llm.Turn | dict],
    temperature: float,
    converse: Callable[..., llm.Reply] = llm.converse,
    tools: Sequence[llm.ToolSpec | dict] | None = None,
) -> llm.Reply | None:
    """Reserve, converse, settle. None means no call was made or it was Denied."""
    store, now, budget, spend_today = meter
    reservation = reserve(store, now, route, chars(system, messages, tools), budget)
    if reservation is None:
        return None
    extra = {"tools": tools} if tools else {}
    try:
        reply = converse(route, system, messages, temperature, **extra)
    except llm.Denied:
        denied(store, reservation, now, spend_today)
        return None
    except Exception:
        settle(store, reservation, 0.0, spend_today)
        raise
    settle(
        store,
        reservation,
        cost(route, reply.input_tokens, reply.output_tokens),
        spend_today,
    )
    return reply


def call_fixed(
    store: Store,
    now: datetime,
    budget: Budget,
    usd: float,
    fn: Callable[[], object],
    spend_today: Callable[[float], None],
):
    """Reserve and settle a fixed-price call (such as image generation) against caps."""
    if status(store, now, budget) == "hard":
        return None
    day, month = _keys(now)
    if not store.reserve(day, month, usd, budget.usd_per_day, budget.usd_per_month):
        _mark_hard(store, now, usd, budget)
        return None
    reservation = Reservation(day, month, usd)
    try:
        result = fn()
    except llm.Denied:
        denied(store, reservation, now, spend_today)
        return None
    except Exception:
        settle(store, reservation, 0.0, spend_today)
        raise
    settle(store, reservation, usd, spend_today)
    return result


def settle(
    store: Store,
    reservation: Reservation,
    actual: float,
    spend_today: Callable[[float], None],
) -> None:
    store.settle(reservation.day, reservation.month, reservation.amount, actual)
    day_usd, _ = store.spend(reservation.day, reservation.month)
    spend_today(day_usd)


def denied(
    store: Store,
    reservation: Reservation,
    now: datetime,
    spend_today: Callable[[float], None],
) -> None:
    """AccessDenied: nothing was spent, and the brain stops calling for the day."""
    settle(store, reservation, 0.0, spend_today)
    _set_hard_until(store, (now.date() + timedelta(days=1)).isoformat())


def signoff_due(store: Store, today: str, spoke_at: float | None, now: float) -> bool:
    """True once per day when hard begins within 10 minutes of camosur speaking."""
    recent = spoke_at is not None and now - spoke_at <= SPOKE_RECENTLY_SECONDS
    return recent and store.claim_signoff(today)


def _keys(now: datetime) -> tuple[str, str]:
    return now.date().isoformat(), f"{now:%Y-%m}"


def _mark_hard(store: Store, now: datetime, amount: float, budget: Budget) -> None:
    day, month = _keys(now)
    day_usd, _ = store.spend(day, month)
    if day_usd + amount > budget.usd_per_day:
        until = now.date() + timedelta(days=1)
    else:
        until = _first_of_next_month(now.date())
    _set_hard_until(store, until.isoformat())


def _set_hard_until(store: Store, until: str) -> None:
    store.update_budget_state({"hard_until": until})


def _first_of_next_month(day: date) -> date:
    return (day.replace(day=1) + timedelta(days=32)).replace(day=1)
