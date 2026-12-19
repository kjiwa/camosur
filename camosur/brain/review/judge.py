"""The judge: one model call per candidate, ruling on whether a moment shows a property."""

import json
import time
from collections.abc import Callable
from datetime import datetime
from typing import NamedTuple
from zoneinfo import ZoneInfo

from camosur.brain import LOG, context, llm
from camosur.brain.lines import epoch_of
from camosur.brain.review.properties import ABOUT, EXAMPLES, SAMPLE
from camosur.brain.transport import display_name as nick_of

ROUTE = "review"
TEMPERATURE = 0.0
VERDICTS = ("yes", "no", "unsure")
RETRIES = 2
BACKOFF_SECONDS = 60  # llm.Busy: the same call may work in a minute
STRETCH_SECONDS = 600  # a quieter gap than this starts a newly dated stretch

SYSTEM = """\
You review recent lines of an IRC channel. {nick} is a bot that talks like a regular, with a job and a past of its own: speaking from them, or shrugging off a remark that it is a bot, is in character. Judge one property of one line of {nick}'s, as a person in the channel would.

Property: the bot {about}.
Example: {example}

Answer with one JSON object and nothing else:
{{"property": "{name}", "verdict": "yes", "reason": "<one short sentence>", "evidence_sk": "<the key in brackets of the line that shows it>"}}
A -- line gives the channel's local day and time for what follows it. The keys are in UTC: never read a day or a time from them.
In reason, name people by nick and give clock times (HH:MM, the channel's local time); never quote a bracketed key or any id. Only evidence_sk carries a key.
verdict is yes when the property holds, no when it does not, and unsure when the lines cannot settle it."""


class Verdict(NamedTuple):
    verdict: str
    reason: str
    evidence_sk: str


def prompt(
    name: str, events: list[dict], self_nick: str, anchor_sk: str, zone: ZoneInfo
) -> tuple[str, list[dict]]:
    """Asks about {self_nick}'s line `anchor_sk`; `events` may run on past it."""
    system = SYSTEM.format(
        nick=self_nick, about=ABOUT[name], example=EXAMPLES[name], name=name
    )
    shown = _dated(events[-context.MAX_EVENTS :], zone)
    ask = f"Judge {self_nick}'s line [{anchor_sk}], posted {_when(anchor_sk, zone)}."
    return system, [
        {"role": "user", "content": f"Lines, oldest first:\n{shown}\n\n{ask}"}
    ]


def _when(sk: str, zone: ZoneInfo) -> str:
    local = datetime.fromtimestamp(epoch_of(sk), zone)
    return f"{local:%A %B} {local.day} at {local:%H:%M}"


def _dated(events: list[dict], zone: ZoneInfo) -> str:
    """The lines, each stretch of talk headed by its local day and time."""
    lines: list[str] = []
    last: float | None = None
    for event in events:
        at = epoch_of(event["sk"])
        if last is None or at - last >= STRETCH_SECONDS:
            lines.append(f"-- {_when(event['sk'], zone)} --")
        lines.append(f"[{event['sk']}] {nick_of(event['source'])}: {event['text']}")
        last = at
    return "\n".join(lines)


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
    zone: ZoneInfo,
    max_calls: int,
    per_minute: int,
    converse: Callable = llm.converse,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> list[Verdict | None]:
    """A verdict per finding, None for one not judged: no lines, past `max_calls`, a model
    that denied the call or stayed busy, either of which ends the run."""
    verdicts: list[Verdict | None] = [None] * len(findings)
    interval = 60 / per_minute
    last: float | None = None
    for index in ranked(findings)[:max_calls]:
        if last is not None and (wait := interval - (clock() - last)) > 0:
            sleep(wait)
        last = clock()
        try:
            verdicts[index] = _rule(route, findings[index], zone, converse, sleep)
        except llm.Denied:
            LOG.warning("review judge denied")
            break
        if verdicts[index] is None:
            LOG.warning("review judge busy")
            break
    return verdicts


def _rule(
    route, finding: dict, zone: ZoneInfo, converse: Callable, sleep
) -> Verdict | None:
    events = [*finding["events"], *finding["after"]]
    system, messages = prompt(
        finding["property"],
        events,
        _nick(finding["events"]),
        finding["anchor_sk"],
        zone,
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
