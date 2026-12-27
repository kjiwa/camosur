"""A channel command answered with one paced, guarded LLM line."""

import re
from collections.abc import Callable

from camosur.brain import LOG, budget, context, guard, outbox
from camosur.brain.activity import CommandSpec, format_spec_help
from camosur.brain.limits import LIMITS, screen
from camosur.brain.lines import HUMAN_KINDS, epoch_of, nicks_in, sk_of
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

PACE = outbox.Pace((1, 2), 50, 20, False)
COOLDOWN_SECONDS = 15
MAX_QUEUED = 5


def persona_system(session: Session, rules: str) -> str:
    """The system prompt of a command camosur answers in its own voice."""
    persona = session.app.persona
    return "\n\n".join(
        [
            context.identity(persona, session.nick),
            "Typing: " + persona.typing,
            LIMITS,
            rules,
        ]
    )


def generate_line(
    session: Session,
    heard: Heard,
    *,
    name: str,
    system: str,
    user: str,
    temperature: float,
    parse: Callable[[str, tuple[str, ...]], outbox.Line | None],
    guard_cue: str,
    guard_route: str = guard.ROUTE,
    fallback: outbox.Line,
    extra_nicks: tuple[str, ...] = (),
    nick_case: bool = True,
) -> outbox.Line:
    """Calls the banter model and the guard for one line, falling back on failure.

    `guard_route` names the route whose model judges the line. `nick_case` off
    leaves a word that is also someone's nick as the model cased it, for a line that
    names nobody."""
    messages = [{"role": "user", "content": user}]
    try:
        result = budget.call(
            session.meter,
            session.app.config.routes["banter"],
            system,
            messages,
            temperature,
        )
    except Exception:  # noqa: BLE001 - fall back to the static line on model error
        LOG.warning("%s_llm result=error", name, exc_info=True)
        return fallback
    if result is None:
        return fallback
    line = parse(result.text, session.nicks)
    if line is None or not line.text:
        return fallback
    transcript = transcript_for(session, heard.event)
    people = build_people(session, transcript)
    if nick_case:
        known_nicks = (
            nicks_in(transcript)
            | {p.nick for p in people}
            | set(session.nicks)
            | set(extra_nicks)
        )
        line = outbox.Line(line.kind, outbox.restore_nick_case(line.text, known_nicks))
    if not screen(line.text):
        return fallback
    scene = Scene(session.target, heard.event, transcript, people)
    kept = guarded(session, [line], scene, guard_cue, guard_route)
    return kept[0] if kept else fallback


class OneLineActivity:
    """Claims its command in channels and queues one paced line per request.

    A subclass sets `name`, which labels outbox items and log lines, `commands` and
    `prefix`, and defines `wants_help` and `line`."""

    name: str
    commands: tuple[CommandSpec, ...]
    prefix: re.Pattern[str]

    def __init__(self) -> None:
        self._help_sent: dict[tuple[str, str], float] = {}

    def reset(self) -> None:
        """Clears per-channel help rate-limit state (for tests)."""
        self._help_sent.clear()

    def wants_help(self, text: str) -> bool:
        """True when the command line asks for usage and not for a line."""
        raise NotImplementedError

    def line(self, session: Session, heard: Heard) -> outbox.Line:
        """The line answering one command."""
        raise NotImplementedError

    def cooldown(self, session: Session) -> float:
        """Seconds between this command's lines in a channel; 0 turns pacing off."""
        return COOLDOWN_SECONDS

    def _outbox_state(self, session: Session) -> tuple[int, float]:
        """Returns `(pending_count, latest_epoch)` from durable outbox and recent events."""
        queued = [
            outbox.outbox_epoch(item["sk"])
            for item in session.queued
            if item.get("activity") == self.name
        ]
        sent = [
            epoch_of(event["sk"])
            for event in session.recent
            if event.get("self") and event.get("activity") == self.name
        ]
        return len(queued), max((*queued, *sent), default=0.0)

    def claim(self, session: Session, heard: list[Heard]) -> list[Heard]:
        if session.is_dm:
            return []
        return [
            h
            for h in heard
            if h.event["kind"] in HUMAN_KINDS
            and self.prefix.match(h.event.get("text", "").lstrip())
        ]

    def _send_help(self, session: Session, sender_nick: str, cooldown: float) -> None:
        help_key = (session.pk, casefold(sender_nick))
        last_help = self._help_sent.get(help_key)
        if (
            cooldown > 0
            and last_help is not None
            and session.now - last_help < cooldown
        ):
            LOG.info(
                "%s_help_dropped channel=%s reason=rate_limited",
                self.name,
                session.target,
            )
            return
        self._help_sent[help_key] = session.now
        lines = [
            outbox.Line(NOTICE, text) for text in format_spec_help(self.commands[0])
        ]
        session.store.put_outbox(
            outbox.items(
                session.network,
                sender_nick,
                lines,
                [0.0],
                session.now,
                activity=self.name,
            )
        )

    def turn(self, session: Session, heard: list[Heard]) -> None:
        if not heard:
            return
        try:
            cooldown = self.cooldown(session)
            queued = 0
            for h in heard:
                text = h.event.get("text", "")
                if self.wants_help(text):
                    self._send_help(session, nick_of(h.event["source"]), cooldown)
                    continue
                pending, last_at = self._outbox_state(session)
                if cooldown > 0 and pending >= MAX_QUEUED:
                    LOG.info(
                        "%s_dropped channel=%s reason=queue_full",
                        self.name,
                        session.target,
                    )
                    break
                min_delay = (
                    max(0.0, last_at + cooldown - session.now)
                    if cooldown > 0 and last_at > 0
                    else 0.0
                )
                queue(
                    session,
                    session.target,
                    text,
                    [self.line(session, h)],
                    PACE,
                    activity=self.name,
                    min_delay=min_delay,
                )
                queued += 1
            LOG.info("%s heard=%d queued=%d", self.name, len(heard), queued)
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
