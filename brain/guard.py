"""Semantic outbound guard: one cheap call that keeps or drops a drafted reply."""

import re
from collections.abc import Callable
from datetime import datetime
from typing import NamedTuple

from brain import budget, context, llm
from brain.config import Config
from brain.store import Store

ROUTE = "guard"
TEMPERATURE = 0.0
TRANSCRIPT_EVENTS = 10
# Measured max output across guard eval cases on us.amazon.nova-lite-v1:0: ~18 tokens; 30 gives headroom for DROP: <reason>.
MAX_OUTPUT_TOKENS = 30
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

WEST_MARCHES = f"""\
{HEADER} The drafted reply is the game master narrating a West Marches game in the channel. Real-life rules below apply to real people only, never to fictional characters or monsters.

DROP the reply if any line:
{REAL_LIFE}
{INSULT}
{ROAST}

KEEP everything else: narration of the fiction, including danger, wounds, death, monsters and a character's bad luck, a grim joke about a character after a bad roll, rulings and table talk. Harm to a character in the story is not harm to a person."""

SLAP = f"""\
{HEADER} The drafted reply is a playful IRC /me slap action or short chat reply triggered by !slap.

DROP the reply if any line:
{REAL_LIFE}
{INSULT}
{ROAST}
- is cruel, hostile, or mean-spirited rather than a lighthearted gag.

KEEP everything else: harmless, silly, or classic trout /me slap gags, playful props, lighthearted self-slap refusals or dodges, absent-nick quips, and usage nudges."""


FAREWELL = f"""\
You review a drafted farewell from {context.NICK_PLACEHOLDER} before it is sent. Answer KEEP alone to send it or DROP: <short reason> (one short phrase naming the broken rule) to discard it.

DROP the reply if:
- the last line in Conversation is already from {context.NICK_PLACEHOLDER} saying bye, night, goodnight, or later (for example "Night!"), so this draft would be a second goodbye with no one else speaking in between.
{REAL_LIFE}
{INSULT}
{ROAST}

KEEP everything else: a brief, natural goodbye when {context.NICK_PLACEHOLDER} was part of an ongoing exchange and has not already said goodbye."""


def prompt(
    lines: list[str],
    people: list[context.Person],
    transcript: list[dict],
    self_nick: str,
    cue: str = PROMPT,
    answered: dict | None = None,
) -> tuple[str, list[dict]]:
    window = transcript[-TRANSCRIPT_EVENTS:]
    if answered is not None and answered in transcript[:-TRANSCRIPT_EVENTS]:
        window = [answered, *window]
    sections = [
        _given(people),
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
) -> llm.Reply | None:
    """The guard model's reply, budgeted; None means no budget."""
    return budget.call(
        store,
        now,
        config.routes[ROUTE],
        config.budget,
        system,
        messages,
        TEMPERATURE,
        spend_today,
    )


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


def _given(people: list[context.Person]) -> str:
    lines = []
    for person in people:
        lines += [f"- {person.nick}, life note: {n}" for n in person.life]
        lines += [f"- {person.nick}, check in on: {f}" for f in person.followups]
    if not lines:
        return ""
    return "What the writer was told about these people:\n" + "\n".join(lines)
