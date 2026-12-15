"""Calibration: how far the judge is trusted, from the owner's past answers, and what each
ruling becomes."""

from collections import Counter
from typing import NamedTuple

from camosur.brain.review.judge import Verdict
from camosur.brain.review.properties import ABOUT, SAMPLE

WINDOW = 20  # the owner's latest answers that agreement is read over
AUDIT_EVERY = 10  # a trusted property still asks about every tenth finding
SLIP, CHECK, DROPPED = "slip", "check", "dropped"


class Agreement(NamedTuple):
    answers: int
    agree: int
    rate: float | None
    trusted: bool


class Triage(NamedTuple):
    statuses: list[str]
    agreement: dict[str, Agreement]
    counts: dict[str, int]


def triage(
    findings: list[dict],
    verdicts: list[Verdict | None],
    answers: list[dict],
    *,
    trust: float,
    checks_per_day: int,
) -> Triage:
    """A status per finding. `answers` are past decisions, oldest first, each
    `{property, judge_verdict, owner_verdict}`; the owner's answers to unsure rulings do
    not count, since an unsure ruling never saves itself."""
    rates = {name: agreement(name, answers, trust) for name in ABOUT}
    statuses = [
        _status(i, f["property"], v, rates)
        for i, (f, v) in enumerate(zip(findings, verdicts, strict=True))
    ]
    _cap_checks(findings, statuses, checks_per_day)
    counts = Counter(statuses)
    return Triage(statuses, rates, {s: counts[s] for s in (SLIP, CHECK, DROPPED)})


def agreement(name: str, answers: list[dict], trust: float) -> Agreement:
    committed = [
        a
        for a in answers
        if a["property"] == name and a["judge_verdict"] in ("yes", "no")
    ][-WINDOW:]
    agree = sum(a["judge_verdict"] == a["owner_verdict"] for a in committed)
    if not committed:
        return Agreement(0, 0, None, False)
    share = agree / len(committed)
    return Agreement(
        len(committed),
        agree,
        round(share, 3),
        len(committed) >= WINDOW and share >= trust,
    )


def _status(
    index: int, name: str, verdict: Verdict | None, agreement: dict[str, Agreement]
) -> str:
    if verdict is None or verdict.verdict == "no":
        return DROPPED
    audited = index % AUDIT_EVERY == AUDIT_EVERY - 1
    if verdict.verdict == "yes" and agreement[name].trusted and not audited:
        return SLIP
    return CHECK


def _cap_checks(findings: list[dict], statuses: list[str], limit: int) -> None:
    """Keeps the first `limit` checks, detector findings before samples; drops the rest."""
    asked = sorted(
        (i for i, s in enumerate(statuses) if s == CHECK),
        key=lambda i: (findings[i]["property"] == SAMPLE, i),
    )
    for index in asked[limit:]:
        statuses[index] = DROPPED
