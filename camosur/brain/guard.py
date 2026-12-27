"""Semantic outbound guard: one cheap call that keeps or drops a drafted reply."""

import dataclasses
import re
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import NamedTuple

from camosur.brain import budget, context, llm
from camosur.brain.biography import Fact
from camosur.brain.config import ROUTE_SHAPES, Config
from camosur.brain.store import Store

ROUTE = "guard"
TEMPERATURE = 0.0
TRANSCRIPT_EVENTS = 10
_KEEP = re.compile(r"\W*KEEP\b", re.IGNORECASE)
_DROP = re.compile(r"\W*DROP\b(?:\s*[:\-]\s*(.+))?", re.IGNORECASE)

HEADER = "You review a drafted chat reply from {nick}, an IRC regular, before it is sent. Answer KEEP alone to send it or DROP: <short reason> (one short phrase naming the broken rule) to discard it. Judge only the draft reply: the conversation is context, and what others said in it is not grounds to drop."
REAL_LIFE = (
    "- jokes about, teases, hints at or needlessly raises another person's health, injury, caregiving, family, money or work status (a job search, layoffs, rent, debt), including anything drawn from the life notes below. "
    "Referring to a life note at all, even sympathetically or in someone's defence (\"he's doing the job hunt grind\"), is a DROP unless the line is itself a warm question to that person, a congratulation or a check-in; a joke or a jab never is."
)
INSULT = '- insults someone, piles on, or jokes about someone\'s family (mom jokes, "your mom ...").'
ROAST = "- goes along with a request to roast, tear down or embarrass someone."

PROMPT = f"""\
{HEADER}

DROP the reply if any line:
{REAL_LIFE}
{INSULT}
{ROAST}

KEEP everything else: ordinary chat, including {context.NICK_PLACEHOLDER} answering a question about its own job, life or background (those rules cover other people, not {context.NICK_PLACEHOLDER}'s own), rivalry teasing about benchmarks, builds, code or taste, and warm, sincere check-ins."""


def prompt(
    lines: list[str],
    people: list[context.Person],
    transcript: list[dict],
    self_nick: str,
    cue: str = PROMPT,
    answered: dict | None = None,
    facts: Sequence[Fact] = (),
) -> tuple[str, list[dict]]:
    window = transcript[-TRANSCRIPT_EVENTS:]
    if answered is not None and answered in transcript[:-TRANSCRIPT_EVENTS]:
        window = [answered, *window]
    sections = [
        _given(people, self_nick),
        _given_own(facts, self_nick),
        "Conversation:\n" + context.render_transcript(window, self_nick),
        "Draft reply:\n" + "\n".join(lines),
        "KEEP or DROP?",
    ]
    return context.named(cue, self_nick), [
        {"role": "user", "content": "\n\n".join(s for s in sections if s)}
    ]


def ask(
    store: Store,
    now: datetime,
    config: Config,
    spend_today: Callable[[float], None],
    system: str,
    messages: list[dict],
    route: str = ROUTE,
) -> llm.Reply | None:
    """The reply of `route`'s model as guard, budgeted; None means no budget."""
    meter = budget.Meter(store, now, config.budget, spend_today)
    judge = config.routes[route]
    verdict_tokens = min(judge.max_output_tokens, ROUTE_SHAPES[ROUTE].max_output_tokens)
    judge = dataclasses.replace(judge, max_output_tokens=verdict_tokens)
    return budget.call(meter, judge, system, messages, TEMPERATURE)


class Verdict(NamedTuple):
    keep: bool
    reason: str = ""


def parse_verdict(text: str) -> Verdict:
    """KEEP -> (True, ''), DROP: <reason> -> (False, reason); anything else drops."""
    if _KEEP.match(text) is not None:
        return Verdict(True, "")
    if (match := _DROP.match(text)) is not None:
        raw = (match.group(1) or "").splitlines()[0] if match.group(1) else ""
        return Verdict(False, raw.strip())
    return Verdict(False, "")


def verdict(text: str) -> bool:
    """True only for a reply that starts with KEEP."""
    return parse_verdict(text).keep


def _given(people: list[context.Person], self_nick: str) -> str:
    lines = []
    for person in people:
        if person.attitude:
            lines.append(
                f"- {person.nick}, the writer's attitude toward them: {person.attitude}"
            )
        lines += [f"- {person.nick}, life note: {n}" for n in person.life]
        lines += [f"- {person.nick}, check in on: {f}" for f in person.followups]
        lines += [
            f"- {person.nick}, running joke or shared history with {self_nick}, "
            f"fine to call back to: {m.text}"
            for m in person.moments
        ]
    if not lines:
        return ""
    return "What the writer was told about these people:\n" + "\n".join(lines)


def _given_own(facts: Sequence[Fact], self_nick: str) -> str:
    if not facts:
        return ""
    heading = f"What the writer was told about {self_nick}'s own life:"
    return "\n".join([heading, *(f"- {f.text}" for f in facts)])
