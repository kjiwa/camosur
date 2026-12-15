from datetime import datetime

import pytest

from camosur.brain import budget, llm
from camosur.brain.config import Budget, Route

ROUTE = Route("m", True, 1000, 1.0, 4.0)
CAPS = Budget(usd_per_day=0.02, usd_per_month=1.0, soft_ratio=0.8, lines_per_hour=10)
CHARS = 3000
RESERVED = 0.005
ACTUAL = 0.004
NOON = datetime(2026, 11, 20, 12)


def ignore(usd):
    return None


def call(store, now, caps=CAPS):
    reservation = budget.reserve(store, now, ROUTE, CHARS, caps)
    if reservation:
        budget.settle(store, reservation, ACTUAL, ignore)
    return reservation


def test_estimate_and_cost():
    assert budget.estimate(ROUTE, 3000) == pytest.approx(RESERVED)
    assert budget.estimate(ROUTE, 3001) > budget.estimate(ROUTE, 3000)
    assert budget.cost(ROUTE, 1000, 500) == pytest.approx(0.003)


def test_state_thresholds():
    assert budget.state(0.0, 0.0, CAPS) == "normal"
    assert budget.state(0.0159, 0.0, CAPS) == "normal"
    assert budget.state(0.016, 0.0, CAPS) == "soft"
    assert budget.state(0.0, 0.8, CAPS) == "soft"


def test_a_day_runs_normal_then_soft_then_hard_with_one_signoff(store, clock):
    states = []
    for _ in range(4):
        states.append(budget.status(store, NOON, CAPS))
        assert call(store, NOON)
    states.append(budget.status(store, NOON, CAPS))
    assert states == ["normal"] * 4 + ["soft"]

    assert call(store, NOON) is None
    assert budget.status(store, NOON, CAPS) == "hard"
    assert store.spend("2026-11-20", "2026-11")[0] == pytest.approx(0.016)

    assert call(store, NOON) is None
    spoke = clock.now - 60
    assert budget.signoff_due(store, "2026-11-20", spoke, clock.now)
    assert not budget.signoff_due(store, "2026-11-20", spoke, clock.now)
    assert store.budget_state()["signed_off"] == "2026-11-20"


def test_no_signoff_unless_camosur_spoke_in_the_last_ten_minutes(store, clock):
    assert not budget.signoff_due(store, "2026-11-20", None, clock.now)
    assert not budget.signoff_due(store, "2026-11-20", clock.now - 601, clock.now)
    assert "signed_off" not in store.budget_state()


def test_signoff_is_allowed_again_the_next_day(store, clock):
    spoke = clock.now - 10
    assert budget.signoff_due(store, "2026-11-20", spoke, clock.now)
    assert budget.signoff_due(store, "2026-11-21", spoke, clock.now)


def test_local_midnight_ends_a_day_hard(store):
    for _ in range(5):
        call(store, NOON)
    assert budget.status(store, NOON, CAPS) == "hard"
    next_day = datetime(2026, 11, 21, 0, 5)
    assert budget.status(store, next_day, CAPS) == "normal"
    assert call(store, next_day)


def test_resume_lifts_hard_but_the_next_reserve_marks_it_again_at_the_cap(store):
    for _ in range(5):
        call(store, NOON)
    assert budget.status(store, NOON, CAPS) == "hard"
    budget.resume(store)
    assert "hard_until" not in store.budget_state()
    assert budget.status(store, NOON, CAPS) == "soft"
    assert call(store, NOON) is None
    assert budget.status(store, NOON, CAPS) == "hard"


def test_resume_with_the_caps_clear_leaves_normal_and_other_state_alone(store):
    store.update_budget_state({"hard_until": "2026-11-21", "signed_off": "2026-11-20"})
    budget.resume(store)
    assert budget.status(store, NOON, CAPS) == "normal"
    assert store.budget_state()["signed_off"] == "2026-11-20"


def test_month_cap_hard_lasts_until_the_first(store):
    caps = Budget(
        usd_per_day=1.0, usd_per_month=0.02, soft_ratio=0.8, lines_per_hour=10
    )
    for _ in range(4):
        assert call(store, NOON, caps)
    assert call(store, NOON, caps) is None
    assert store.budget_state()["hard_until"] == "2026-12-01"
    assert budget.status(store, datetime(2026, 11, 30, 23), caps) == "hard"
    assert budget.status(store, datetime(2026, 12, 1, 0, 1), caps) == "normal"


def test_month_rollover_starts_new_counters(store):
    for _ in range(4):
        call(store, datetime(2026, 11, 30, 12))
    december = datetime(2026, 12, 1, 12)
    assert budget.status(store, december, CAPS) == "normal"
    assert call(store, december)
    assert store.spend("2026-12-01", "2026-12") == pytest.approx((0.004, 0.004))
    assert store.spend("2026-11-30", "2026-11")[1] == pytest.approx(0.016)


def test_a_december_reservation_does_not_touch_november(store):
    call(store, datetime(2026, 12, 31, 12))
    assert store.spend("2026-12-31", "2026-12")[1] == pytest.approx(0.004)
    assert budget.status(store, datetime(2027, 1, 1, 9), CAPS) == "normal"


def test_only_one_concurrent_reservation_fits(store):
    caps = Budget(
        usd_per_day=0.007, usd_per_month=1.0, soft_ratio=0.8, lines_per_hour=10
    )
    first = budget.reserve(store, NOON, ROUTE, CHARS, caps)
    second = budget.reserve(store, NOON, ROUTE, CHARS, caps)
    assert first is not None
    assert second is None
    assert store.spend("2026-11-20", "2026-11")[0] == pytest.approx(RESERVED)


def test_a_reservation_over_the_cap_alone_is_hard(store):
    caps = Budget(
        usd_per_day=0.001, usd_per_month=1.0, soft_ratio=0.8, lines_per_hour=10
    )
    assert budget.reserve(store, NOON, ROUTE, CHARS, caps) is None
    assert budget.status(store, NOON, caps) == "hard"


def test_settle_replaces_the_reservation_with_actual(store):
    reservation = budget.reserve(store, NOON, ROUTE, CHARS, CAPS)
    budget.settle(store, reservation, 0.001, ignore)
    assert store.spend("2026-11-20", "2026-11") == pytest.approx((0.001, 0.001))


def test_access_denied_settles_to_zero_and_is_hard(store):
    reservation = budget.reserve(store, NOON, ROUTE, CHARS, CAPS)
    budget.denied(store, reservation, NOON, ignore)
    assert store.spend("2026-11-20", "2026-11") == (0.0, 0.0)
    assert budget.status(store, NOON, CAPS) == "hard"
    assert budget.reserve(store, NOON, ROUTE, CHARS, CAPS) is None
    assert budget.status(store, datetime(2026, 11, 21, 0, 1), CAPS) == "normal"


def test_settle_reports_the_days_spend_to_the_metric_callback(store):
    spent = []
    reservation = budget.reserve(store, NOON, ROUTE, CHARS, CAPS)
    budget.settle(store, reservation, ACTUAL, spent.append)
    assert spent == [pytest.approx(ACTUAL)]


def test_a_denied_call_reports_the_days_spend_too(store):
    spent = []
    reservation = budget.reserve(store, NOON, ROUTE, CHARS, CAPS)
    budget.denied(store, reservation, NOON, spent.append)
    assert spent == [0.0]


def test_hard_marker_and_signoff_do_not_clobber_other_state_fields(store, monkeypatch):
    store.update_pk_state("CHAN#efnet##a", {"answered": "EV#1"})
    monkeypatch.setattr(store, "budget_state", dict)
    reservation = budget.reserve(store, NOON, ROUTE, CHARS, CAPS)
    budget.denied(store, reservation, NOON, ignore)
    assert budget.signoff_due(store, "2026-11-20", 100.0, 101.0) is True
    assert store.pk_state("CHAN#efnet##a")["answered"] == "EV#1"
    stored = store.db.get("SELF", "BUDGET")
    assert stored["hard_until"] == "2026-11-21"
    assert stored["signed_off"] == "2026-11-20"


def converse_stub(reply=None, error=None):
    seen = []

    def converse(route, system, messages, temperature, tools=None):
        seen.append((temperature, tools))
        if error:
            raise error
        return reply

    return converse, seen


def run_call(store, converse, caps=CAPS, messages=None, tools=None):
    return budget.call(
        budget.Meter(store, NOON, caps, ignore),
        ROUTE,
        "sys",
        messages or [{"role": "user", "content": "yo"}],
        0.0,
        converse,
        tools,
    )


def test_call_settles_actual_cost_and_passes_the_temperature(store):
    reply = llm.Reply("hi", 1000, 500, "end_turn")
    converse, seen = converse_stub(reply)

    assert run_call(store, converse) == reply
    assert seen == [(0.0, None)]
    assert store.spend("2026-11-20", "2026-11")[0] == pytest.approx(0.003)


def test_call_returns_none_without_calling_when_hard(store):
    converse, seen = converse_stub()

    assert run_call(store, converse, Budget(0.000001, 1.0, 0.8, 10)) is None
    assert seen == []


def test_call_denied_returns_none_and_is_hard(store):
    converse, _ = converse_stub(error=llm.Denied())

    assert run_call(store, converse) is None
    assert budget.status(store, NOON, CAPS) == "hard"
    assert store.spend("2026-11-20", "2026-11")[0] == 0


def test_call_error_settles_zero_and_reraises(store):
    converse, _ = converse_stub(error=RuntimeError("throttled"))

    with pytest.raises(RuntimeError):
        run_call(store, converse)
    assert store.spend("2026-11-20", "2026-11")[0] == 0


def test_call_passes_tools_to_converse_and_counts_them(store):
    tools = [{"toolSpec": {"name": "roll", "description": "x" * 900}}]
    converse, seen = converse_stub(llm.Reply("hi", 10, 5, "end_turn"))

    run_call(store, converse, tools=tools)

    assert seen == [(0.0, tools)]
    assert budget.chars("sys", [], tools) > 900


def test_chars_counts_block_content_as_json():
    blocks = [{"text": "a" * 100}]
    assert budget.chars("", [{"role": "user", "content": blocks}], None) > 100
    assert budget.chars("s", [{"role": "user", "content": "abc"}], None) == 4


def test_chars_counts_neutral_turns_and_tool_specs():
    tools = [llm.ToolSpec("roll", "x" * 200, {"type": "object"})]
    turns = [
        llm.Turn("assistant", "hi", (llm.ToolUse("t1", "roll", {"dice": "1d20"}),)),
        llm.Turn("user", "", tool_results=(llm.ToolResult("t1", "roll", "14", True),)),
    ]
    assert budget.chars("sys", turns, tools) > 220
