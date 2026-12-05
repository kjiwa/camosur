"""Seen activity: `!seen <nick>` per-channel last-seen lookup."""

from brain import LOG, outbox
from brain.activity import CommandSpec, format_spec_help
from brain.lines import HUMAN_KINDS, epoch_of, sk_of
from brain.seen.generate import generate_seen_line
from brain.seen.lookup import SEEN_PREFIX, lookup, parse_seen
from brain.store import Store
from brain.transport import display_name as nick_of
from brain.transport import fold as casefold
from brain.turn.marks import mark_answered
from brain.turn.queue import queue
from brain.turn.session import Heard, Session
from shared.events import NOTICE

SEEN_PACE = outbox.Pace((1, 2), 50, 20, False)
SEEN_COOLDOWN_SECONDS = 15
MAX_QUEUED_SEENS = 5


def _seen_outbox_state(session: Session) -> tuple[int, float]:
    """Returns `(pending_count, latest_seen_epoch)` from durable outbox and recent events."""
    queued = [
        outbox.outbox_epoch(item["sk"])
        for item in session.queued
        if item.get("activity") == "seen"
    ]
    sent = [
        epoch_of(event["sk"])
        for event in session.recent
        if event.get("self") and event.get("activity") == "seen"
    ]
    return len(queued), max((*queued, *sent), default=0.0)


class Seen:
    commands: tuple[CommandSpec, ...] = (
        CommandSpec(
            ("!seen",),
            summary="check when someone was last seen in the channel",
            usage="!seen <nick>",
        ),
    )

    def __init__(self) -> None:
        self._help_sent: dict[tuple[str, str], float] = {}

    def reset(self) -> None:
        """Clears per-channel help rate-limit state (for tests)."""
        self._help_sent.clear()

    def claim(self, session: Session, heard: list[Heard]) -> list[Heard]:
        if session.is_dm:
            return []
        return [
            h
            for h in heard
            if h.event["kind"] in HUMAN_KINDS
            and SEEN_PREFIX.match(h.event.get("text", "").lstrip())
        ]

    def turn(self, session: Session, heard: list[Heard]) -> None:
        if not heard:
            return
        try:
            cooldown = SEEN_COOLDOWN_SECONDS
            queued = 0
            for h in heard:
                sender_nick = nick_of(h.event["source"])
                raw_nick = parse_seen(h.event.get("text", ""))
                if not raw_nick or raw_nick.lower() == "help":
                    help_key = (session.pk, casefold(sender_nick))
                    last_help = self._help_sent.get(help_key)
                    if last_help is not None and session.now - last_help < cooldown:
                        LOG.info(
                            "seen_help_dropped channel=%s reason=rate_limited",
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
                            activity="seen",
                        )
                    )
                    continue
                pending, last_at = _seen_outbox_state(session)
                if pending >= MAX_QUEUED_SEENS:
                    LOG.info(
                        "seen_dropped channel=%s reason=queue_full", session.target
                    )
                    break
                min_delay = (
                    max(0.0, last_at + cooldown - session.now) if last_at > 0 else 0.0
                )
                fact = lookup(session, sender_nick, raw_nick)
                line = generate_seen_line(session, h, fact, sender_nick)
                queue(
                    session,
                    session.target,
                    h.event.get("text", ""),
                    [line],
                    SEEN_PACE,
                    activity="seen",
                    min_delay=min_delay,
                )
                queued += 1
            LOG.info("seen heard=%d queued=%d", len(heard), queued)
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


SEEN = Seen()
