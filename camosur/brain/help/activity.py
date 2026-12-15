"""Channel `!help` activity: lists public commands and delegates subcommand help."""

import dataclasses
import re

from camosur.brain import activities, identity, outbox
from camosur.brain.activity import CommandSpec, format_spec_help
from camosur.brain.lines import HUMAN_KINDS, sk_of
from camosur.brain.outbox import COMMAND_STEP
from camosur.brain.store import Store
from camosur.brain.turn.marks import mark_answered
from camosur.brain.turn.session import Heard, Session
from camosur.shared.events import NOTICE

HELP_PREFIX = re.compile(r"^!help(?:\s+|$)", re.IGNORECASE)


def _strip_help(text: str) -> str:
    return HELP_PREFIX.sub("", text.lstrip(), count=1).strip()


def _public_specs() -> list[CommandSpec]:
    return [
        spec
        for activity in activities.activities()
        for spec in getattr(activity, "commands", ())
        if not spec.hidden and spec.triggers
    ]


def _find_spec(name: str) -> CommandSpec | None:
    target = name.lstrip("!").lower()
    for spec in _public_specs():
        if any(t.lstrip("!").lower() == target for t in spec.triggers):
            return spec
    return None


def _sender_handle(session: Session, heard: Heard) -> str:
    if identity.is_owner(
        heard.event["source"], session.owner, account=heard.event.get("account")
    ):
        return session.owner.handle
    if heard.who.confidence == identity.CERTAIN:
        return heard.who.handle
    return "guest"


def _help_lines(session: Session, heard: Heard, body: str) -> list[str]:
    if not body:
        lines = [line for spec in _public_specs() for line in format_spec_help(spec)]
        lines.append('"!help <command>" shows details')
        return lines
    head, _, rest = body.partition(" ")
    spec = _find_spec(head)
    if spec is None:
        return [f'no command "{head}"; "!help" lists commands']
    if spec.registry is not None:
        from camosur.brain.commands import run_in

        config = dataclasses.replace(
            session.app.config, owner_handle=session.owner.handle
        )
        aware = session.local.replace(tzinfo=session.app.config.zone)
        query = f"help {rest}".strip() if rest.strip() else "help"
        return run_in(
            spec.registry,
            session.store,
            config,
            aware,
            query,
            _sender_handle(session, heard),
            channel_pk=session.pk,
            network=session.network,
        ).lines
    return format_spec_help(spec)


class Help:
    commands: tuple[CommandSpec, ...] = (
        CommandSpec(
            ("!help",),
            summary="list channel commands, or help for one command",
            usage="!help [command]",
        ),
    )

    def claim(self, session: Session, heard: list[Heard]) -> list[Heard]:
        if session.is_dm:
            return []
        return [
            h
            for h in heard
            if h.event["kind"] in HUMAN_KINDS
            and HELP_PREFIX.match(h.event.get("text", "").lstrip())
        ]

    def turn(self, session: Session, heard: list[Heard]) -> None:
        if not heard:
            return
        step = 0
        for h in heard:
            body = _strip_help(h.event.get("text", ""))
            lines = _help_lines(session, h, body)
            target = session.transport.display_name(h.event["source"])
            out = [outbox.Line(NOTICE, text) for text in lines]
            times = [COMMAND_STEP * (step + i) for i in range(len(out))]
            session.store.put_outbox(
                outbox.items(
                    session.network, target, out, times, session.now, activity="help"
                )
            )
            step += len(out)
        mark_answered(session, sk_of(heard[-1].event))

    def holds(self, session: Session) -> bool:
        return False

    def tick(self, session: Session) -> None:
        return None

    def forget(self, store: Store, handle: str) -> list[str]:
        return []

    def channel_note(self, session: Session) -> str:
        return ""


HELP = Help()
