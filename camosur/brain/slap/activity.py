"""Slap activity: `!slap <nick>` and `!slap <nick> with <item>`."""

from collections import deque

from camosur.brain import outbox
from camosur.brain.activity import CommandSpec
from camosur.brain.limits import screen
from camosur.brain.lines import is_own
from camosur.brain.one_line import OneLineActivity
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
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold
from camosur.brain.turn.session import Heard, Session
from camosur.shared.events import ACT, SAY

RECENT_SLAP_LIMIT = 6


class Slap(OneLineActivity):
    name = "slap"
    prefix = SLAP_PREFIX
    commands: tuple[CommandSpec, ...] = (
        CommandSpec(
            ("!slap",),
            summary="playfully slap someone in the channel",
            usage="!slap <nick> [with <item>]",
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self._recent_slaps: dict[str, deque[str]] = {}

    def reset(self) -> None:
        """Clears per-channel recent-slap state (for tests)."""
        super().reset()
        self._recent_slaps.clear()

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

    def cooldown(self, session: Session) -> float:
        return session.app.config.slap.cooldown_seconds

    def wants_help(self, text: str) -> bool:
        raw_nick, _ = parse_slap(text)
        return not raw_nick or raw_nick.lower() == "help"

    def line(self, session: Session, heard: Heard) -> outbox.Line:
        line = self._slap_line(session, heard)
        self._recent_slaps.setdefault(session.pk, deque(maxlen=8)).append(line.text)
        return line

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


SLAP = Slap()
