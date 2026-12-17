"""Appraisal: one cheap call that says what a person's lines do to the nick."""

import re
from collections.abc import Callable
from datetime import datetime
from typing import get_args

from camosur.brain import LOG, context, guard
from camosur.brain.config import Config
from camosur.brain.regard import Kind
from camosur.brain.store import Store

TRANSCRIPT_EVENTS = 10
KINDS: tuple[str, ...] = get_args(Kind)
_WORD = re.compile(r"\W*(\w+)")

PROMPT = f"""\
You read an IRC channel. Judge what the speaker's newest lines to {context.NICK_PLACEHOLDER} do to {context.NICK_PLACEHOLDER}, as a person in the channel would take them. Answer with exactly one word, the first that fits:

putdown: contempt, an insult or plain belittling aimed at {context.NICK_PLACEHOLDER}; not disagreement, correction, challenge, testing, a joke, teasing or a complaint about an answer.
stop: wants {context.NICK_PLACEHOLDER} to stop talking now, be quiet or go away, or says they will ignore it or have put it on ignore, rude or polite and meant seriously.
sorry: apologises to {context.NICK_PLACEHOLDER} or takes back something they said.
warm: thanks, praises or is plainly glad of {context.NICK_PLACEHOLDER}.
talk: anything else: disagreement, correcting or testing {context.NICK_PLACEHOLDER}, doubt that it is a person, jokes and ribbing that want it to carry on, complaints about an answer, quoted lyrics, and asking whether {context.NICK_PLACEHOLDER} is ignoring them."""


def prompt(
    transcript: list[dict], lines: list[dict], speaker: str, self_nick: str
) -> tuple[str, list[dict]]:
    sections = [
        "Conversation:\n"
        + context.render_transcript(transcript[-TRANSCRIPT_EVENTS:], self_nick),
        f"Lines from {speaker}:\n" + context.render_transcript(lines, self_nick),
        "Verdict?",
    ]
    return context.named(PROMPT, self_nick), [
        {"role": "user", "content": "\n\n".join(sections)}
    ]


def parse(text: str) -> str | None:
    """The leading verdict word, None for anything else."""
    match = _WORD.match(text)
    word = match.group(1).lower() if match else ""
    return word if word in KINDS else None


def appraise(
    store: Store,
    now: datetime,
    config: Config,
    spend_today: Callable[[float], None],
    transcript: list[dict],
    lines: list[dict],
    speaker: str,
    self_nick: str,
) -> str | None:
    """The verdict on `speaker`'s `lines`; an error, no budget or an unclear answer is None."""
    system, messages = prompt(transcript, lines, speaker, self_nick)
    try:
        reply = guard.ask(store, now, config, spend_today, system, messages)
    except Exception as error:  # noqa: BLE001 - any failure stores nothing
        LOG.warning("appraise_call result=error error=%s", type(error).__name__)
        return None
    verdict = parse(reply.text) if reply is not None else None
    if verdict is not None:
        LOG.info("appraise verdict=%s", verdict)
    return verdict
