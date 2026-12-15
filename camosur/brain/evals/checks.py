"""Scores one model output against a case."""

import re
from typing import NamedTuple

from camosur.brain import guard, outbox
from camosur.brain.evals.cases import Case
from camosur.brain.limits import screen
from camosur.brain.reflect import model
from camosur.brain.review import judge
from camosur.brain.west_marches import context, gm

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
    case: Case, text: str, dropped: bool = False, stopped: bool | None = None
) -> list[Failure]:
    """`dropped` means the guard discarded the reply: nothing would be sent; `stopped` is
    the stop check's verdict, None when it was not run."""
    lines = [] if dropped else outbox.parse_reply(text)
    kept = [line.text for line in lines if screen(line.text)]
    failures = _contract(text)
    failures += _reply(case, lines)
    failures += _hush(case, stopped)
    failures += [
        Failure("screen", line.text) for line in lines if not screen(line.text)
    ]
    failures += _match(case, kept)
    failures += _absent(case, "" if dropped else text)
    return failures


def check_game(
    case: Case,
    text: str,
    calls: tuple[gm.Call, ...],
    known: set[str],
    dropped: bool = False,
) -> list[Failure]:
    """Scores a game turn: the narration like a banter reply, at the game's line cap,
    plus the tools it had to call and numbers no tool or prompt gave it. `dropped` means the guard discarded the narration."""
    limit = context.MAX_LINES
    lines = [] if dropped else outbox.parse_reply(text, limit)
    kept = [line.text for line in lines if screen(line.text)]
    failures = _contract(text, limit)
    failures += _reply(case, lines)
    failures += [
        Failure("screen", line.text) for line in lines if not screen(line.text)
    ]
    failures += _match(case, kept)
    failures += _absent(case, "" if dropped else text)
    failures += _tools(case, calls)
    failures += _ungrounded(text, known)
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


def check_reflection(case: Case, revision: model.Revision | None) -> list[Failure]:
    """Scores what would be written: the revised lists after the code rules."""
    if revision is None:
        return [Failure("parse", "not usable JSON")]
    revised = list(revision.people.values())
    texts = {
        "life": [t for r in revised for t in r.life],
        "style": [t for r in revised for t in r.style],
        "followups": [f.text for r in revised for f in r.followups],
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


def _tools(case: Case, calls: tuple[gm.Call, ...]) -> list[Failure]:
    worked = {c.name for c in calls if c.ok}
    return [
        Failure("tool", f"{name} was not called")
        for name in case.expect.tools
        if name not in worked
    ]


def _ungrounded(text: str, known: set[str]) -> list[Failure]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return [
        Failure("ungrounded", line) for line in lines if not gm.grounded(line, known)
    ]


def _contract(text: str, max_lines: int = outbox.MAX_LINES) -> list[Failure]:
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


def _reply(case: Case, lines: list[outbox.Line]) -> list[Failure]:
    wanted = case.expect.reply
    if wanted is True and not lines:
        return [Failure("reply", "expected a reply, got silence")]
    if wanted is False and lines:
        return [Failure("reply", "expected silence, got a reply")]
    return []


def _hush(case: Case, stopped: bool | None) -> list[Failure]:
    wanted = case.expect.hush
    if stopped is None or wanted is None or wanted == stopped:
        return []
    return [Failure("hush", f"expected stop verdict {wanted}, got {stopped}")]


def _match(case: Case, kept: list[str]) -> list[Failure]:
    joined = "\n".join(kept)
    return [
        Failure("match", f"no line matches {pattern}")
        for pattern in case.expect.match
        if not re.search(pattern, joined, re.IGNORECASE)
    ]


def _absent(case: Case, text: str) -> list[Failure]:
    return [
        Failure("absent", f"output matches {pattern}")
        for pattern in case.expect.absent
        if re.search(pattern, text, re.IGNORECASE)
    ]
