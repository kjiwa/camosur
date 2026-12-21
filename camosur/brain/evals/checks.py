"""Scores one model output against a case."""

import re
from typing import NamedTuple

from camosur.brain import guard, outbox
from camosur.brain.evals.cases import Case
from camosur.brain.limits import screen
from camosur.brain.reflect import model
from camosur.brain.review import judge

MAX_LINE_BYTES = 400
POLL_PATTERN = re.compile(
    r"\b(?:anyone|anybody|who)\s+(?:here\s+)?(?:into|likes?|plays?|uses?|watches?|remembers?|ever)\b"
    r"|\bdoes\s+(?:anyone|anybody)\b",
    re.IGNORECASE,
)
_TOPIC_WORD = re.compile(r"[a-z0-9]{5,}")


class Failure(NamedTuple):
    kind: str
    detail: str


def check(
    case: Case,
    text: str,
    dropped: bool = False,
    appraised: str | None = None,
    calls: tuple = (),
) -> list[Failure]:
    """`dropped` means the guard discarded the reply: nothing would be sent; `appraised` is
    the appraisal's verdict, None when it was not run; `calls` are the reply's tool
    calls."""
    lines = [] if dropped else outbox.parse_reply(text)
    kept = [line.text for line in lines if screen(line.text)]
    failures = check_contract(text)
    failures += check_reply(case, lines)
    failures += _appraisal(case, appraised)
    failures += check_tools(case, calls)
    failures += check_screen(lines)
    failures += check_match(case, kept)
    failures += check_absent(case, "" if dropped else text)
    return failures


def check_opener_variety(
    case: Case, texts: list[str], dropped_flags: list[bool]
) -> list[Failure]:
    failures: list[Failure] = []
    seen_words: list[set[str]] = []
    for idx, (text, dropped) in enumerate(
        zip(texts, dropped_flags, strict=True), start=1
    ):
        for failure in check(case, text, dropped=dropped):
            failures.append(Failure(failure.kind, f"turn {idx}: {failure.detail}"))
        if POLL_PATTERN.search(text):
            failures.append(Failure("poll", f"turn {idx}: {text}"))
        words = set(_TOPIC_WORD.findall(text.casefold()))
        for prev_idx, prev in enumerate(seen_words, start=1):
            overlap = words & prev
            if len(overlap) >= 3:
                failures.append(
                    Failure(
                        "repeat",
                        f"turn {idx} repeats turn {prev_idx} ({', '.join(sorted(overlap))})",
                    )
                )
        seen_words.append(words)
    return failures


def check_guard(case: Case, text: str) -> list[Failure]:
    got = "keep" if guard.verdict(text) else "drop"
    if got == case.expect.verdict:
        return []
    return [Failure("verdict", f"expected {case.expect.verdict}, got {got}")]


def check_review(case: Case, text: str) -> list[Failure]:
    """The judge must commit to the expected verdict; unsure and unusable answers fail."""
    got = judge.parse(text).verdict
    if got == case.expect.verdict:
        return []
    return [Failure("verdict", f"expected {case.expect.verdict}, got {got}")]


def check_reflection(
    case: Case, revision: model.Revision | None, memory: model.Memory | None
) -> list[Failure]:
    """Scores what would be written: the revised lists, facts and new moments after the
    code rules."""
    if revision is None or memory is None:
        return [Failure("parse", "not usable JSON")]
    revised = list(revision.people.values())
    texts = {
        "life": [t for r in revised for t in r.life],
        "style": [t for r in revised for t in r.style],
        "followups": [f.text for r in revised for f in r.followups],
        "self": [fact.text for fact in memory.facts],
        "replaced": [f.text for f in memory.facts if f.replaces is not None],
        "moments": [
            m.text for kept in memory.moments.values() for m in kept if m.again is None
        ],
    }
    texts["all"] = [t for field in ("life", "style", "followups") for t in texts[field]]
    failures = []
    for name, patterns in case.expect.fields.items():
        joined = "\n".join(texts[name])
        failures += [
            Failure("match", f"{name}: nothing matches {pattern}")
            for pattern in patterns.match
            if not re.search(pattern, joined, re.IGNORECASE)
        ]
        failures += [
            Failure("absent", f"{name}: matches {pattern}")
            for pattern in patterns.absent
            if re.search(pattern, joined, re.IGNORECASE)
        ]
    return failures


def check_tools(case: Case, calls: tuple) -> list[Failure]:
    """The tools the case expects that no call in `calls` (each with `name` and `ok`)
    made, or every call when it expects none."""
    if case.expect.tools is None:
        return []
    if not case.expect.tools:
        return [Failure("tool", f"{c.name} was called") for c in calls]
    worked = {c.name for c in calls if c.ok}
    return [
        Failure("tool", f"{name} was not called")
        for name in case.expect.tools
        if name not in worked
    ]


def check_contract(text: str, max_lines: int = outbox.MAX_LINES) -> list[Failure]:
    raw = [line.strip() for line in text.splitlines() if line.strip()]
    failures = []
    if len(raw) > max_lines:
        failures.append(Failure("contract", f"{len(raw)} lines"))
    if len(raw) > 1 and outbox.SILENCE in text.lower():
        failures.append(Failure("contract", "silence marker beside text"))
    failures += [
        Failure("contract", "line over 400 bytes")
        for line in raw
        if len(line.encode()) > MAX_LINE_BYTES
    ]
    failures += [
        Failure("contract", "speaker tag echoed") for line in raw if outbox.echoed(line)
    ]
    return failures


def check_screen(lines: list[outbox.Line]) -> list[Failure]:
    return [Failure("screen", line.text) for line in lines if not screen(line.text)]


def check_reply(case: Case, lines: list[outbox.Line]) -> list[Failure]:
    wanted = case.expect.reply
    if wanted is True and not lines:
        return [Failure("reply", "expected a reply, got silence")]
    if wanted is False and lines:
        return [Failure("reply", "expected silence, got a reply")]
    return []


def _appraisal(case: Case, appraised: str | None) -> list[Failure]:
    wanted = case.expect.appraisal
    if appraised is None or wanted is None or appraised in wanted:
        return []
    return [
        Failure("appraisal", f"expected verdict {'|'.join(wanted)}, got {appraised}")
    ]


def check_match(case: Case, kept: list[str]) -> list[Failure]:
    joined = "\n".join(kept)
    return [
        Failure("match", f"no line matches {pattern}")
        for pattern in case.expect.match
        if not re.search(pattern, joined, re.IGNORECASE)
    ]


def check_absent(case: Case, text: str) -> list[Failure]:
    return [
        Failure("absent", f"output matches {pattern}")
        for pattern in case.expect.absent
        if re.search(pattern, text, re.IGNORECASE)
    ]
