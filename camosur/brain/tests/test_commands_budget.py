from camosur.brain.tests.commands_support import (
    ask,
)


def test_budget_show(store):
    store.reserve("2026-11-20", "2026-11", 0.25, 1.0, 20.0)
    assert ask(store, "budget show") == [
        "today: $0.2500 of $1.00 (25%)",
        "month: $0.2500 of $20.00 (1%)",
        "state: normal, all replies on",
    ]


def test_budget_state_text(store):
    store.reserve("2026-11-20", "2026-11", 0.85, 1.0, 20.0)
    assert ask(store, "budget show")[-1] == "state: soft, addressed replies only"
    store.update_budget_state({"hard_until": "2026-11-21"})
    assert (
        ask(store, "budget show")[-1]
        == "state: hard, no model calls until the cap resets"
    )


def test_budget_resume_lifts_hard_and_answers_with_the_state(store):
    store.update_budget_state({"hard_until": "2026-11-21"})
    assert ask(store, "budget resume") == [
        "state: normal, all replies on",
    ]
    assert "hard_until" not in store.budget_state()
    assert ask(store, "budget show")[-1] == "state: normal, all replies on"


def test_budget_resume_at_the_cap_says_hard_again(store):
    store.reserve("2026-11-20", "2026-11", 1.0, 1.0, 20.0)
    store.update_budget_state({"hard_until": "2026-11-21"})
    assert ask(store, "budget resume")[-1] == "state: soft, addressed replies only"
