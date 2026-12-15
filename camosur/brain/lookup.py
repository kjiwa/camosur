"""A channel command that looks a query up and answers it with one guarded LLM line."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from camosur.brain import LOG, budget, context, guard, outbox
from camosur.brain.activity import CommandSpec, format_spec_help
from camosur.brain.limits import LIMITS, screen
from camosur.brain.lines import HUMAN_KINDS, epoch_of, nicks_in, sk_of
from camosur.brain.slap.parse import clean_reply
from camosur.brain.store import Store
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold
from camosur.brain.turn.marks import mark_answered
from camosur.brain.turn.people import build_people
from camosur.brain.turn.queue import queue
from camosur.brain.turn.reply import Scene, guarded
from camosur.brain.turn.session import Heard, Session
from camosur.brain.turn.transcript import transcript_for
from camosur.shared.events import NOTICE

LOOKUP_PACE = outbox.Pace((1, 2), 50, 20, False)
LOOKUP_COOLDOWN_SECONDS = 15
MAX_QUEUED_LOOKUPS = 5


@dataclass(frozen=True)
class LookupSpec:
    """What differs between lookup commands. `name` labels outbox items and log lines;
    the fact `lookup` returns has a `query` attribute."""

    name: str
    command: CommandSpec
    prefix: re.Pattern[str]
    parse: Callable[[str], str]
    lookup: Callable[[Session, str, str], Any]
    rules: str
    temperature: float
    fact_block: Callable[[Any, str, str], str]
    fallback: Callable[[Any, Session], outbox.Line]
    known_nicks: Callable[[Any], tuple[str, ...]]


def generate_line(
    session: Session, heard: Heard, spec: LookupSpec, fact: Any
) -> outbox.Line:
    """Calls the banter model and guard for a lookup reply, falling back on failure."""
    app = session.app
    sender_nick = nick_of(heard.event["source"])
    fallback = spec.fallback(fact, session)
    system = "\n\n".join(
        [
            context.identity(app.persona, session.nick),
            "Typing: " + app.persona.typing,
            LIMITS,
            spec.rules,
        ]
    )
    user = (
        f"In {session.target}, {sender_nick} asked "
        f"{spec.command.triggers[0]} {fact.query}.\n\n"
        + spec.fact_block(fact, sender_nick, session.target)
    )
    messages = [{"role": "user", "content": user}]
    try:
        result = budget.call(
            session.meter,
            app.config.routes["banter"],
            system,
            messages,
            spec.temperature,
        )
    except Exception:  # noqa: BLE001 - fall back to deterministic reply on model error
        LOG.warning("%s_llm result=error", spec.name, exc_info=True)
        return fallback
    if result is None:
        return fallback
    line = clean_reply(result.text, session.nicks, allow_action=False)
    if line is None or not line.text:
        return fallback
    transcript = transcript_for(session, heard.event)
    people = build_people(session, transcript)
    known_nicks = (
        nicks_in(transcript)
        | {p.nick for p in people}
        | set(session.nicks)
        | {sender_nick, *spec.known_nicks(fact)}
    )
    line = outbox.Line(line.kind, outbox.restore_nick_case(line.text, known_nicks))
    if not screen(line.text):
        return fallback
    scene = Scene(session.target, heard.event, transcript, people)
    kept = guarded(session, [line], scene, guard.PROMPT)
    return kept[0] if kept else fallback


class LookupActivity:
    """Claims `spec`'s command in channels and queues one paced answer per line."""

    def __init__(self, spec: LookupSpec) -> None:
        self.spec = spec
        self.commands: tuple[CommandSpec, ...] = (spec.command,)
        self._help_sent: dict[tuple[str, str], float] = {}

    def reset(self) -> None:
        """Clears per-channel help rate-limit state (for tests)."""
        self._help_sent.clear()

    def _outbox_state(self, session: Session) -> tuple[int, float]:
        """Returns `(pending_count, latest_epoch)` from durable outbox and recent events."""
        queued = [
            outbox.outbox_epoch(item["sk"])
            for item in session.queued
            if item.get("activity") == self.spec.name
        ]
        sent = [
            epoch_of(event["sk"])
            for event in session.recent
            if event.get("self") and event.get("activity") == self.spec.name
        ]
        return len(queued), max((*queued, *sent), default=0.0)

    def claim(self, session: Session, heard: list[Heard]) -> list[Heard]:
        if session.is_dm:
            return []
        return [
            h
            for h in heard
            if h.event["kind"] in HUMAN_KINDS
            and self.spec.prefix.match(h.event.get("text", "").lstrip())
        ]

    def turn(self, session: Session, heard: list[Heard]) -> None:
        if not heard:
            return
        name = self.spec.name
        try:
            cooldown = LOOKUP_COOLDOWN_SECONDS
            queued = 0
            for h in heard:
                sender_nick = nick_of(h.event["source"])
                query = self.spec.parse(h.event.get("text", ""))
                if not query or query.lower() == "help":
                    help_key = (session.pk, casefold(sender_nick))
                    last_help = self._help_sent.get(help_key)
                    if last_help is not None and session.now - last_help < cooldown:
                        LOG.info(
                            "%s_help_dropped channel=%s reason=rate_limited",
                            name,
                            session.target,
                        )
                        continue
                    self._help_sent[help_key] = session.now
                    lines = [
                        outbox.Line(NOTICE, text)
                        for text in format_spec_help(self.commands[0])
                    ]
                    session.store.put_outbox(
                        outbox.items(
                            session.network,
                            sender_nick,
                            lines,
                            [0.0],
                            session.now,
                            activity=name,
                        )
                    )
                    continue
                pending, last_at = self._outbox_state(session)
                if pending >= MAX_QUEUED_LOOKUPS:
                    LOG.info(
                        "%s_dropped channel=%s reason=queue_full", name, session.target
                    )
                    break
                min_delay = (
                    max(0.0, last_at + cooldown - session.now) if last_at > 0 else 0.0
                )
                fact = self.spec.lookup(session, sender_nick, query)
                line = generate_line(session, h, self.spec, fact)
                queue(
                    session,
                    session.target,
                    h.event.get("text", ""),
                    [line],
                    LOOKUP_PACE,
                    activity=name,
                    min_delay=min_delay,
                )
                queued += 1
            LOG.info("%s heard=%d queued=%d", name, len(heard), queued)
        finally:
            mark_answered(session, sk_of(heard[-1].event))

    def holds(self, session: Session) -> bool:
        return False

    def tick(self, session: Session) -> None:
        return None

    def forget(self, store: Store, handle: str) -> list[str]:
        return []

    def channel_note(self, session: Session) -> str:
        return ""
