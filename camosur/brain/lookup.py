"""A channel command that looks a query up and answers it with one guarded LLM line."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from camosur.brain import guard, outbox
from camosur.brain.activity import CommandSpec
from camosur.brain.one_line import OneLineActivity, generate_line, persona_system
from camosur.brain.slap.parse import clean_reply
from camosur.brain.transport import display_name as nick_of
from camosur.brain.turn.session import Heard, Session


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


class LookupActivity(OneLineActivity):
    """Answers `spec`'s command with what its lookup found."""

    def __init__(self, spec: LookupSpec) -> None:
        super().__init__()
        self.spec = spec
        self.name = spec.name
        self.commands = (spec.command,)
        self.prefix = spec.prefix

    def wants_help(self, text: str) -> bool:
        query = self.spec.parse(text)
        return not query or query.lower() == "help"

    def line(self, session: Session, heard: Heard) -> outbox.Line:
        spec = self.spec
        sender_nick = nick_of(heard.event["source"])
        query = spec.parse(heard.event.get("text", ""))
        fact = spec.lookup(session, sender_nick, query)
        return generate_line(
            session,
            heard,
            name=spec.name,
            system=persona_system(session, spec.rules),
            user=(
                f"In {session.target}, {sender_nick} asked "
                f"{spec.command.triggers[0]} {fact.query}.\n\n"
                + spec.fact_block(fact, sender_nick, session.target)
            ),
            temperature=spec.temperature,
            parse=lambda raw, nicks: clean_reply(raw, nicks, allow_action=False),
            guard_cue=guard.PROMPT,
            fallback=spec.fallback(fact, session),
            extra_nicks=(sender_nick, *spec.known_nicks(fact)),
        )
