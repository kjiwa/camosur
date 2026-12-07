"""The review's output: one versioned JSON document per run."""

import json
import random
from collections import Counter
from pathlib import Path
from typing import NamedTuple

from brain.context import MAX_EVENTS
from brain.lines import epoch_of
from brain.review import detect, sample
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
from brain.review.share import SHARE_SECONDS, room_share
from shared.keys import iso

SCHEMA = 1
DETECTORS = {
    ANSWERED_OTHER: detect.answered_other,
    UNHEARD_STREAK: detect.unheard_streak,
    TALKED_OVER: detect.talked_over,
    HUSH_IGNORED: detect.hush_ignored,
    REPEAT: detect.repeat,
}
PER = 100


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
    found = {w.channel: _hits(w, span, rng, samples) for w in windows}
    lines = {w.channel: _bot_lines(w, span) for w in windows}
    dropped = [h for h in detect.guard_drop(drops) if span.holds(h.anchor_sk)]
    counts = Counter(h.property for hits in found.values() for h in hits)
    counts[GUARD_DROP] = len(dropped)
    findings = [_finding(w, hit) for w in windows for hit in found[w.channel]] + [
        _finding(None, hit) for hit in dropped
    ]
    return {
        "schema": SCHEMA,
        "run": run,
        "window": {"since": iso(since), "until": iso(until)},
        "rubric": rubric_hash(),
        "judge": None,
        "channels": {
            w.channel: {
                "bot_lines": lines[w.channel],
                "share": room_share(_week(w, until))._asdict(),
                "rates": _rates(
                    Counter(h.property for h in found[w.channel]), lines[w.channel]
                ),
            }
            for w in windows
        },
        "rates": _rates(counts, sum(lines.values()), GUARD_DROP),
        "findings": findings,
        "proposals": [],
    }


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
    snapshot = [] if window is None else _snapshot(window, hit.anchor_sk)
    finding = {
        "property": hit.property,
        "channel": window.channel if window else "",
        "anchor_sk": hit.anchor_sk,
        "note": ABOUT[hit.property],
        "events": snapshot,
    }
    return {**finding, "draft": hit.draft} if hit.draft else finding


def _snapshot(window, anchor_sk: str) -> list[dict]:
    upto = [e for e in window.events if e["sk"] <= anchor_sk]
    return upto[-MAX_EVENTS:]


def write(out: str, document: dict) -> Path:
    """Writes `document` to <out>/<run>/artifact.json and returns that path."""
    path = Path(out) / document["run"] / "artifact.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n")
    return path
