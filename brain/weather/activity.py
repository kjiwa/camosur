"""Weather activity: `!weather <location>` current conditions via Open-Meteo."""

from brain import LOG, outbox
from brain.activity import CommandSpec, format_spec_help
from brain.lines import HUMAN_KINDS, epoch_of, sk_of
from brain.store import Store
from brain.transport import display_name as nick_of
from brain.transport import fold as casefold
from brain.turn.marks import mark_answered
from brain.turn.queue import queue
from brain.turn.session import Heard, Session
from brain.weather.client import WEATHER_PREFIX, lookup, parse_weather
from brain.weather.generate import generate_weather_line
from shared.events import NOTICE

WEATHER_PACE = outbox.Pace((1, 2), 50, 20, False)
WEATHER_COOLDOWN_SECONDS = 15
MAX_QUEUED_WEATHER = 5


def _weather_outbox_state(session: Session) -> tuple[int, float]:
    """Returns `(pending_count, latest_weather_epoch)` from durable outbox and recent events."""
    queued = [
        outbox.outbox_epoch(item["sk"])
        for item in session.queued
        if item.get("activity") == "weather"
    ]
    sent = [
        epoch_of(event["sk"])
        for event in session.recent
        if event.get("self") and event.get("activity") == "weather"
    ]
    return len(queued), max((*queued, *sent), default=0.0)


class Weather:
    commands: tuple[CommandSpec, ...] = (
        CommandSpec(
            ("!weather",),
            summary="check current weather for a location",
            usage="!weather <location>",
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
            and WEATHER_PREFIX.match(h.event.get("text", "").lstrip())
        ]

    def turn(self, session: Session, heard: list[Heard]) -> None:
        if not heard:
            return
        try:
            cooldown = WEATHER_COOLDOWN_SECONDS
            queued = 0
            for h in heard:
                sender_nick = nick_of(h.event["source"])
                query = parse_weather(h.event.get("text", ""))
                if not query or query.lower() == "help":
                    help_key = (session.pk, casefold(sender_nick))
                    last_help = self._help_sent.get(help_key)
                    if last_help is not None and session.now - last_help < cooldown:
                        LOG.info(
                            "weather_help_dropped channel=%s reason=rate_limited",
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
                            activity="weather",
                        )
                    )
                    continue
                pending, last_at = _weather_outbox_state(session)
                if pending >= MAX_QUEUED_WEATHER:
                    LOG.info(
                        "weather_dropped channel=%s reason=queue_full", session.target
                    )
                    break
                min_delay = (
                    max(0.0, last_at + cooldown - session.now) if last_at > 0 else 0.0
                )
                fact = lookup(query, proxy=session.app.weather_proxy)
                line = generate_weather_line(session, h, fact, sender_nick)
                queue(
                    session,
                    session.target,
                    h.event.get("text", ""),
                    [line],
                    WEATHER_PACE,
                    activity="weather",
                    min_delay=min_delay,
                )
                queued += 1
            LOG.info("weather heard=%d queued=%d", len(heard), queued)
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


WEATHER = Weather()
