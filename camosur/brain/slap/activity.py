"""Slap activity: `!slap <nick>` and `!slap <nick> with <item>`."""

from collections import deque

from camosur.brain import LOG, outbox
from camosur.brain.activity import CommandSpec, format_spec_help
from camosur.brain.limits import screen
from camosur.brain.lines import HUMAN_KINDS, epoch_of, is_own, sk_of
from camosur.brain.slap.generate import (
    ACTION_RULES,
    CHAT_REPLY_RULES,
    SELF_SLAP_RULES,
    fallback_action,
    fallback_self_slap,
    generate_slap_line,
    slap_target_prompt,
)
from camosur.brain.slap.parse import (
    SLAP_PREFIX,
    TROUT_RE,
    clean_reply,
    find_member,
    parse_action_line,
    parse_slap,
)
from camosur.brain.store import Store
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold
from camosur.brain.turn.marks import mark_answered
from camosur.brain.turn.queue import queue
from camosur.brain.turn.session import Heard, Session
from camosur.shared.events import ACT, NOTICE, SAY

SLAP_PACE = outbox.Pace((1, 2), 50, 20, False)
RECENT_SLAP_LIMIT = 6
MAX_QUEUED_SLAPS = 5


def _slap_outbox_state(session: Session) -> tuple[int, float]:
    """Returns `(pending_count, latest_slap_epoch)` from durable outbox and recent events."""
    queued = [
        outbox.outbox_epoch(item["sk"])
        for item in session.queued
        if item.get("activity") == "slap"
    ]
    sent = [
        epoch_of(event["sk"])
        for event in session.recent
        if event.get("self") and event.get("activity") == "slap"
    ]
    return len(queued), max((*queued, *sent), default=0.0)


class Slap:
    commands: tuple[CommandSpec, ...] = (
        CommandSpec(
            ("!slap",),
            summary="playfully slap someone in the channel",
            usage="!slap <nick> [with <item>]",
        ),
    )

    def __init__(self) -> None:
        self._recent_slaps: dict[str, deque[str]] = {}
        self._help_sent: dict[tuple[str, str], float] = {}

    def reset(self) -> None:
        """Clears per-channel recent-slap state (for tests)."""
        self._recent_slaps.clear()
        self._help_sent.clear()

    def _recent_actions(self, session: Session) -> tuple[str, ...]:
        seen: list[str] = []
        for event in session.recent:
            if event.get("kind") == ACT and is_own(
                event, session.app.config, session.network, extra_nicks=session.nicks
            ):
                text = event.get("text", "").strip()
                if text and text not in seen:
                    seen.append(text)
        for text in self._recent_slaps.get(session.pk, ()):
            if text and text not in seen:
                seen.append(text)
        return tuple(seen[-RECENT_SLAP_LIMIT:])

    def claim(self, session: Session, heard: list[Heard]) -> list[Heard]:
        if session.is_dm:
            return []
        return [
            h
            for h in heard
            if h.event["kind"] in HUMAN_KINDS
            and SLAP_PREFIX.match(h.event.get("text", "").lstrip())
        ]

    def turn(self, session: Session, heard: list[Heard]) -> None:
        if not heard:
            return
        try:
            cooldown = session.app.config.slap.cooldown_seconds
            queued = 0
            for h in heard:
                raw_nick, _ = parse_slap(h.event.get("text", ""))
                if not raw_nick or raw_nick.lower() == "help":
                    sender_nick = nick_of(h.event["source"])
                    help_key = (session.pk, casefold(sender_nick))
                    last_help = self._help_sent.get(help_key)
                    if (
                        cooldown > 0
                        and last_help is not None
                        and session.now - last_help < cooldown
                    ):
                        LOG.info(
                            "slap_help_dropped channel=%s reason=rate_limited",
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
                            activity="slap",
                        )
                    )
                    continue
                pending, last_at = _slap_outbox_state(session)
                if cooldown > 0 and pending >= MAX_QUEUED_SLAPS:
                    LOG.info(
                        "slap_dropped channel=%s reason=queue_full", session.target
                    )
                    break
                min_delay = (
                    max(0.0, last_at + cooldown - session.now)
                    if cooldown > 0 and last_at > 0
                    else 0.0
                )
                line = self._slap_line(session, h)
                queue(
                    session,
                    session.target,
                    h.event.get("text", ""),
                    [line],
                    SLAP_PACE,
                    activity="slap",
                    min_delay=min_delay,
                )
                queued += 1
                self._recent_slaps.setdefault(session.pk, deque(maxlen=8)).append(
                    line.text
                )
            LOG.info("slap heard=%d queued=%d", len(heard), queued)
        finally:
            mark_answered(session, sk_of(heard[-1].event))

    def _slap_line(self, session: Session, heard: Heard) -> outbox.Line:
        sender_nick = nick_of(heard.event["source"])
        raw_nick, prop = parse_slap(heard.event.get("text", ""))
        recent = self._recent_actions(session)
        folded_target = casefold(raw_nick)
        if folded_target in {casefold(n) for n in session.nicks}:
            prop_note = f" using {prop}" if prop else ""
            return generate_slap_line(
                session,
                heard,
                SELF_SLAP_RULES,
                (
                    f"In {session.target}, {sender_nick} tried to make you slap yourself{prop_note}. "
                    f"Refuse or dodge playfully."
                ),
                lambda raw, nicks: clean_reply(raw, nicks, allow_action=True),
                fallback_self_slap(sender_nick, session.app.rng),
                recent,
                (sender_nick,),
            )
        display_nick = find_member(session.store.members(session.pk), raw_nick)
        if display_nick is None and folded_target == casefold(sender_nick):
            display_nick = sender_nick
        if display_nick is None:
            fallback_text = f"{raw_nick} isn't in {session.target}."
            if not screen(fallback_text):
                fallback_text = f"Nobody by that nick is in {session.target}."
            return generate_slap_line(
                session,
                heard,
                CHAT_REPLY_RULES,
                (
                    f"In {session.target}, {sender_nick} tried to slap {raw_nick}, "
                    f"who isn't in {session.target}. Write a short playful quip noting they aren't here."
                ),
                lambda raw, nicks: clean_reply(raw, nicks, allow_action=False),
                outbox.Line(SAY, fallback_text),
                recent,
                (sender_nick,),
            )
        if (prop and TROUT_RE.fullmatch(prop)) or (
            not prop
            and session.app.config.slap.trout_chance > 0
            and session.app.rng.random() < session.app.config.slap.trout_chance
        ):
            return outbox.Line(
                ACT, f"slaps {display_nick} around a bit with a large trout"
            )
        return generate_slap_line(
            session,
            heard,
            ACTION_RULES,
            slap_target_prompt(session, sender_nick, display_nick, prop),
            parse_action_line,
            fallback_action(display_nick, session.app.rng),
            recent,
            (sender_nick, display_nick),
        )

    def holds(self, session: Session) -> bool:
        return False

    def tick(self, session: Session) -> None:
        return None

    def forget(self, store: Store, handle: str) -> list[str]:
        return []

    def channel_note(self, session: Session) -> str:
        return ""


SLAP = Slap()
