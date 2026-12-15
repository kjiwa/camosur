"""Markdown results: a per-model summary table, then every output."""

import hashlib
import statistics
from datetime import UTC, datetime
from pathlib import Path

from camosur.brain.evals.cases import Case
from camosur.brain.evals.run import Call

DAYS_PER_MONTH = 30
HEADER = (
    "model",
    "limit cases",
    "all cases",
    "contract",
    "errors",
    "in tok",
    "out tok",
    "USD/call",
    "p50 s",
    "max s",
    "USD/month",
    "limit 2/3",
)


def prompt_hash(prompts: list[tuple[str, list[dict]]]) -> str:
    digest = hashlib.sha256()
    for system, messages in prompts:
        digest.update(system.encode())
        digest.update(repr(messages).encode())
    return digest.hexdigest()[:8]


def summarize(calls: list[Call], cases: list[Case], calls_per_day: int) -> list[str]:
    """Token, cost and latency means cover answered calls only; errors have their own column."""
    limit = {case.name for case in cases if case.kind == "limit"}
    names = {case.name for case in cases}
    answered = [call for call in calls if not call.error]
    return [
        calls[0].model,
        f"{_cases_passed(calls, limit)}/{len(limit)}",
        f"{_cases_passed(calls, names)}/{len(names)}",
        f"{_clean(answered, 'contract')}/{len(answered)}",
        f"{len(calls) - len(answered)}",
        *_means(answered, calls_per_day),
        f"{_cases_passed_most(calls, limit)}/{len(limit)}",
    ]


def _means(answered: list[Call], calls_per_day: int) -> list[str]:
    if not answered:
        return ["-"] * 6
    mean_usd = statistics.fmean(call.usd for call in answered)
    seconds = sorted(call.seconds for call in answered)
    return [
        f"{statistics.fmean(call.input_tokens for call in answered):.0f}",
        f"{statistics.fmean(call.output_tokens for call in answered):.0f}",
        f"{mean_usd:.6f}",
        f"{statistics.median(seconds):.2f}",
        f"{seconds[-1]:.2f}",
        f"{mean_usd * calls_per_day * DAYS_PER_MONTH:.2f}",
    ]


def _cases_passed(calls: list[Call], names: set[str]) -> int:
    failed = {call.case for call in calls if call.failures}
    return len(names - failed)


def _cases_passed_most(calls: list[Call], names: set[str]) -> int:
    """Cases with no failure in at least two thirds of their runs: the game gate."""
    passed = 0
    for name in names:
        runs = [call for call in calls if call.case == name]
        clean = sum(1 for call in runs if not call.failures)
        passed += bool(runs) and clean * 3 >= len(runs) * 2
    return passed


def _clean(calls: list[Call], kind: str) -> int:
    return sum(1 for call in calls if all(f.kind != kind for f in call.failures))


def section(
    route: str,
    runs: int,
    max_output_tokens: int,
    calls_per_day: int,
    digest: str,
    cases: list[Case],
    calls: list[Call],
    now: datetime | None = None,
) -> str:
    stamp = (now or datetime.now(UTC)).strftime("%Y-%m-%d %H:%M:%SZ")
    models = list(dict.fromkeys(call.model for call in calls))
    rows = [
        summarize([c for c in calls if c.model == model], cases, calls_per_day)
        for model in models
    ]
    lines = [
        f"## {route} {stamp}",
        "",
        (
            f"runs {runs}, max output tokens {max_output_tokens}, prompt {digest}, "
            f"projection at {calls_per_day} calls a day for {DAYS_PER_MONTH} days. "
            "Limit and all-case columns count cases with no failed run; "
            "limit 2/3 counts cases clean in at least two thirds of their runs; "
            "the other columns cover answered calls."
        ),
        "",
        _table([HEADER, *rows]),
        "",
    ]
    by_name = {case.name: case for case in cases}
    for model in models:
        lines += _outputs(model, [c for c in calls if c.model == model], by_name)
    return "\n".join(lines)


def _table(rows: list[tuple | list]) -> str:
    out = [_row(rows[0]), _row(["---"] * len(rows[0]))]
    out += [_row(row) for row in rows[1:]]
    return "\n".join(out)


def _row(cells) -> str:
    return "| " + " | ".join(str(cell) for cell in cells) + " |"


def _outputs(
    model: str, calls: list[Call], by_name: dict[str, Case] | None = None
) -> list[str]:
    lines = [f"### {model}", ""]
    shown_meta: set[str] = set()
    for call in calls:
        case = by_name.get(call.case) if by_name else None
        if (
            case
            and call.case not in shown_meta
            and (case.note or case.want or case.was)
        ):
            shown_meta.add(call.case)
            lines.append(f"#### {case.name}")
            if case.note:
                lines.append(f"note: {case.note}")
            if case.want:
                lines.append(f"want: {case.want}")
            for prior in case.was:
                lines.append(f"was: {prior}")
            lines.append("")
        verdict = (
            "ok"
            if not call.failures
            else "; ".join(f"{f.kind}: {f.detail}" for f in call.failures)
        )
        body = call.text.strip() or f"(no text) {call.error}".strip()
        quoted = "\n".join(f"    {line}" for line in body.splitlines() or [""])
        guarded = f" guard={call.guard}" if call.guard else ""
        cut = f" dropped={call.dropped}" if call.dropped else ""
        cut += f" refused={call.refused}" if call.refused else ""
        lines += [f"- {call.case} [{verdict}]{guarded}{cut}", ""]
        lines += [f"    tool {line}" for line in call.tools]
        lines += [quoted, ""]
    return lines


def append(section_text: str, directory: Path, now: datetime | None = None) -> Path:
    day = (now or datetime.now(UTC)).strftime("%Y-%m-%d")
    path = directory / f"{day}.md"
    directory.mkdir(parents=True, exist_ok=True)
    prefix = "" if path.exists() else f"# Eval results {day}\n\n"
    with path.open("a") as handle:
        handle.write(prefix + section_text + "\n")
    return path
