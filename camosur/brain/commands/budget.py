"""model spend"""

from camosur.brain import budget
from camosur.brain.commands.registry import Context, command


def _spend_line(label: str, spent: float, cap: float) -> str:
    share = f" ({spent / cap:.0%})" if cap else ""
    return f"{label}: ${spent:.4f} of ${cap:.2f}{share}"


def _state_line(ctx: Context) -> str:
    state = budget.status(ctx.store, ctx.clock, ctx.config.budget)
    return f"state: {state}, {budget.STATE_MEANINGS.get(state, 'unknown')}"


@command(
    "budget", "show", "", "spend today and this month, and the state", default=True
)
def show(ctx: Context) -> list[str]:
    caps = ctx.config.budget
    day_usd, month_usd = ctx.store.spend(
        ctx.clock.date().isoformat(), f"{ctx.clock:%Y-%m}"
    )
    return [
        _spend_line("today", day_usd, caps.usd_per_day),
        _spend_line("month", month_usd, caps.usd_per_month),
        _state_line(ctx),
    ]


@command("budget", "resume", "", "lift a hard stop; a spent cap brings it back")
def resume(ctx: Context) -> list[str]:
    budget.resume(ctx.store)
    return [_state_line(ctx)]
