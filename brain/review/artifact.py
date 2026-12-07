"""The review's output: one versioned JSON document per run."""

import json
import random
import time
from collections import Counter
from pathlib import Path
from typing import NamedTuple

from brain.context import MAX_EVENTS
from brain.lines import epoch_of
from brain.review import calibrate, detect, sample
from brain.review.case import build_case
from brain.review.judge import Verdict
from brain.review.properties import (
    ABOUT,
    ANSWERED_OTHER,
    GUARD_DROP,
    HUSH_IGNORED,
    REPEAT,
    SAMPLE,
    TALKED_OVER,
    UNHEARD_STREAK,
    rubric_hash,
)
from brain.review.proposal import propose
from brain.review.share import SHARE_SECONDS, room_share
from shared.keys import iso

SCHEMA = 1
PREFIX = "review/"
OBJECT = "artifact.json"
REPORT = "report.html"
DETECTORS = {
    ANSWERED_OTHER: detect.answered_other,
    UNHEARD_STREAK: detect.unheard_streak,
    TALKED_OVER: detect.talked_over,
    HUSH_IGNORED: detect.hush_ignored,
    REPEAT: detect.repeat,
}
PER = 100
AFTER_LINES = 3  # enough to show whether a speaker carried on past the anchor


class Span(NamedTuple):
    since: float
    until: float

    def holds(self, sk: str) -> bool:
        return self.since <= epoch_of(sk) <= self.until


def build(
    windows: list[detect.Window],
    drops: list[dict],
    *,
    run: str,
    since: float,
    until: float,
    rng: random.Random,
    samples: int,
) -> dict:
    """The artifact of `run`: for each channel its bot lines, its week's share and its rates of
    each property per 100 bot lines, and every finding in [since, until], each with the lines
    up to it."""
    span = Span(since, until)
    found = {w.key: _hits(w, span, rng, samples) for w in windows}
    lines = {w.key: _bot_lines(w, span) for w in windows}
    dropped = [h for h in detect.guard_drop(drops) if span.holds(h.anchor_sk)]
    shares = {w.key: room_share(_week(w, until)) for w in windows}
    counts = Counter(h.property for hits in found.values() for h in hits)
    counts[GUARD_DROP] = len(dropped)
    findings = [_finding(w, hit) for w in windows for hit in found[w.key]] + [
        _finding(None, hit) for hit in dropped
    ]
    return {
        "schema": SCHEMA,
        "run": run,
        "window": {"since": iso(since), "until": iso(until)},
        "rubric": rubric_hash(),
        "judge": None,
        "channels": {
            w.key: {
                "bot_lines": lines[w.key],
                "share": shares[w.key]._asdict(),
                "rates": _rates(
                    Counter(h.property for h in found[w.key]), lines[w.key]
                ),
            }
            for w in windows
        },
        "rates": _rates(counts, sum(lines.values()), GUARD_DROP),
        "findings": findings,
        "proposals": propose(shares),
    }


def judged(
    document: dict,
    verdicts: list[Verdict | None],
    *,
    model_id: str,
    answers: list[dict],
    trust: float,
    checks_per_day: int,
) -> dict:
    """`document` with the judge's ruling on each finding, what it became (slip, check or
    dropped), the judge's agreement with the owner per property, and a corpus case per slip."""
    findings = document["findings"]
    result = calibrate.triage(
        findings, verdicts, answers, trust=trust, checks_per_day=checks_per_day
    )
    ruled = [
        _ruled(f, v, status)
        for f, v, status in zip(findings, verdicts, result.statuses, strict=True)
    ]
    cases = []
    for finding in ruled:
        if finding["status"] == calibrate.SLIP:
            finding["case"] = f"review-{document['run']}-{len(cases) + 1}"
            cases.append(build_case(finding, finding["case"]))
    return {
        **document,
        "judge": model_id,
        "findings": ruled,
        "agreement": {k: v._asdict() for k, v in result.agreement.items()},
        "counts": result.counts,
        "cases": cases,
    }


def _ruled(finding: dict, verdict: Verdict | None, status: str) -> dict:
    ruling = verdict._asdict() if verdict else {"verdict": None}
    return {**finding, **ruling, "status": status}


def _hits(window, span, rng, samples) -> list[detect.Hit]:
    hits = [
        h
        for find in DETECTORS.values()
        for h in find(window)
        if span.holds(h.anchor_sk)
    ]
    turns = [t for t in window.turns if span.holds(t["sk"])]
    for turn in sample.pick(turns, samples, rng):
        if reply := detect.first_reply(window, turn):
            hits.append(detect.Hit(SAMPLE, reply["sk"]))
    return sorted(hits, key=lambda h: h.anchor_sk)


def _bot_lines(window, span) -> int:
    return sum(1 for e in window.events if e.get("self") and span.holds(e["sk"]))


def _week(window, until) -> list[dict]:
    return [e for e in window.events if epoch_of(e["sk"]) >= until - SHARE_SECONDS]


def _rates(counts: Counter, bot_lines: int, *extra: str) -> dict[str, float]:
    names = [*DETECTORS, *extra]
    return {
        name: round(PER * counts[name] / bot_lines, 2) if bot_lines else 0.0
        for name in names
    }


def _finding(window, hit: detect.Hit) -> dict:
    """A flag-shaped record, so `build_case` reads it; a dropped draft has no channel or lines."""
    snapshot, after = ([], []) if window is None else _snapshot(window, hit.anchor_sk)
    finding = {
        "property": hit.property,
        "network": window.network if window else "",
        "channel": window.channel if window else "",
        "anchor_sk": hit.anchor_sk,
        "note": ABOUT[hit.property],
        "events": snapshot,
        "after": after,
    }
    return {**finding, "draft": hit.draft} if hit.draft else finding


def _snapshot(window, anchor_sk: str) -> tuple[list[dict], list[dict]]:
    """The lines up to the anchor, which `build_case` reads, and those just after it."""
    upto = [e for e in window.events if e["sk"] <= anchor_sk]
    later = [e for e in window.events if e["sk"] > anchor_sk]
    return upto[-MAX_EVENTS:], later[:AFTER_LINES]


def render(document: dict) -> str:
    return json.dumps(document, indent=2) + "\n"


def run_id(epoch: float) -> str:
    """The id of a run made at `epoch`: UTC to the minute, safe in an S3 key, and sorting by
    time among itself and the date-only ids earlier runs used."""
    return time.strftime("%Y-%m-%dT%H%MZ", time.gmtime(epoch))


def run_date(run: str) -> str:
    return run[:10]


def report_key(run: str) -> str:
    return f"{PREFIX}{run}/{REPORT}"


def write(out: str, document: dict) -> Path:
    """Writes `document` to <out>/<run>/artifact.json and returns that path."""
    path = Path(out) / document["run"] / OBJECT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(document))
    return path
