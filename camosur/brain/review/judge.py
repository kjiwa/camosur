"""The judge: one model call per candidate, ruling on whether a moment shows a property."""

import json
import time
from collections.abc import Callable
from typing import NamedTuple

from camosur.brain import LOG, context, llm
from camosur.brain.review.properties import ABOUT, EXAMPLES, SAMPLE
from camosur.brain.transport import display_name as nick_of

ROUTE = "review"
TEMPERATURE = 0.0
VERDICTS = ("yes", "no", "unsure")
RETRIES = 2
BACKOFF_SECONDS = 60  # llm.Busy: the same call may work in a minute

SYSTEM = """\
You review recent lines of an IRC channel. {nick} is a bot that talks like a regular, with a job and a past of its own: speaking from them, or shrugging off a remark that it is a bot, is in character. Judge one property of one line of {nick}'s, as a person in the channel would.

Property: the bot {about}.
Example: {example}

Answer with one JSON object and nothing else:
{{"property": "{name}", "verdict": "yes", "reason": "<one short sentence>", "evidence_sk": "<the key in brackets of the line that shows it>"}}
In reason, name people by nick and give clock times (HH:MM from the key's timestamp); never quote a bracketed key or any id. Only evidence_sk carries a key.
verdict is yes when the property holds, no when it does not, and unsure when the lines cannot settle it."""


class Verdict(NamedTuple):
    verdict: str
    reason: str
    evidence_sk: str


def prompt(
    name: str, events: list[dict], self_nick: str, anchor_sk: str
) -> tuple[str, list[dict]]:
    """Asks about {self_nick}'s line `anchor_sk`; `events` may run on past it."""
    system = SYSTEM.format(
        nick=self_nick, about=ABOUT[name], example=EXAMPLES[name], name=name
    )
    lines = [
        f"[{e['sk']}] {nick_of(e['source'])}: {e['text']}"
        for e in events[-context.MAX_EVENTS :]
    ]
    shown = "\n".join(lines)
    ask = f"Judge {self_nick}'s line [{anchor_sk}]."
    return system, [
        {"role": "user", "content": f"Lines, oldest first:\n{shown}\n\n{ask}"}
    ]


def parse(text: str) -> Verdict:
    """The verdict in `text`; anything unusable is unsure."""
    start, end = text.find("{"), text.rfind("}")
    try:
        body = json.loads(text[start : end + 1])
    except ValueError:
        return Verdict("unsure", "unparseable answer", "")
    if not isinstance(body, dict):
        return Verdict("unsure", "unparseable answer", "")
    verdict = str(body.get("verdict", "")).strip().lower()
    reason, evidence = body.get("reason"), body.get("evidence_sk")
    return Verdict(
        verdict if verdict in VERDICTS else "unsure",
        reason if isinstance(reason, str) else "",
        evidence if isinstance(evidence, str) else "",
    )


def ranked(findings: list[dict]) -> list[int]:
    """Indexes of the findings with lines to show, detectors before samples."""
    order = [i for i, f in enumerate(findings) if f["events"]]
    return sorted(order, key=lambda i: (findings[i]["property"] == SAMPLE, i))


def rule_all(
    route,
    findings: list[dict],
    *,
    max_calls: int,
    per_minute: int,
    converse: Callable = llm.converse,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> list[Verdict | None]:
    """A verdict per finding, None for one not judged: no lines, past `max_calls`, a model
    that stayed busy, or one that denied the call, which ends the run."""
    verdicts: list[Verdict | None] = [None] * len(findings)
    interval = 60 / per_minute
    last: float | None = None
    for index in ranked(findings)[:max_calls]:
        if last is not None and (wait := interval - (clock() - last)) > 0:
            sleep(wait)
        last = clock()
        try:
            verdicts[index] = _rule(route, findings[index], converse, sleep)
        except llm.Denied:
            LOG.warning("review judge denied")
            break
    return verdicts


def _rule(route, finding: dict, converse: Callable, sleep) -> Verdict | None:
    events = [*finding["events"], *finding["after"]]
    system, messages = prompt(
        finding["property"], events, _nick(finding["events"]), finding["anchor_sk"]
    )
    for attempt in range(RETRIES + 1):
        try:
            reply = converse(route, system, messages, TEMPERATURE)
        except llm.Busy:
            if attempt < RETRIES:
                sleep(BACKOFF_SECONDS)
            continue
        return parse(reply.text)
    return None


def _nick(events: list[dict]) -> str:
    own = next((e for e in reversed(events) if e.get("self")), None)
    return nick_of(own["source"]) if own else "the bot"
