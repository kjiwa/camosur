"""The command registry: `CommandRegistry`, `@command` registration, context, lookup."""

import sys
import textwrap
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from random import Random
from typing import NamedTuple

from camosur.brain.config import Config
from camosur.brain.links import Links
from camosur.brain.store import Store
from camosur.brain.transport import IRC, TransportProfile

OWNER = "owner"
PLAYER = "player"
BOTH = "both"


class CommandError(Exception):
    """One reply line naming the problem and the next command."""


class Post(NamedTuple):
    """Lines a command posts to a channel as PRIVMSGs."""

    target: str
    lines: list[str]
    activity: str | None = None
    network: str = ""


class Reply(NamedTuple):
    """Command output when a handler both replies to the sender and posts to channels."""

    lines: list[str]
    posts: tuple[Post, ...] = ()


class Context(NamedTuple):
    store: Store
    config: Config
    clock: datetime
    links: Links
    sender: str
    channel_pk: str | None = None
    network: str = ""
    transport: TransportProfile = IRC
    rng: Random | None = None


Converter = Callable[[Context, str], object]


MAX_LINE = 400


def ascii_lines(line: str) -> list[str]:
    clean = "".join(c if " " <= c <= "~" else "?" for c in line)
    return textwrap.wrap(
        clean, MAX_LINE, break_on_hyphens=False, replace_whitespace=False
    )


@dataclass(frozen=True)
class Command:
    noun: str
    verb: str
    args: tuple[str, ...]
    summary: str
    run: Callable[..., list[str]]
    types: tuple[Converter, ...]
    default: bool
    audience: str = OWNER
    hidden: bool = False
    aliases: tuple[str, ...] = ()
    owner_only: bool = False

    @property
    def usage(self) -> str:
        return " ".join(part for part in (self.noun, self.verb, *self.args) if part)


@dataclass(frozen=True)
class Traits:
    """What few commands set; each field is the `Command` field of that name,
    `section` groups the noun in `help`, `about` is the noun's `help` line when its
    module holds several nouns, and `label` is the name `help` lists the noun by."""

    aliases: tuple[str, ...] = ()
    hidden: bool = False
    owner_only: bool = False
    section: str = ""
    about: str = ""
    label: str = ""


NO_TRAITS = Traits()


def _split(text: str) -> tuple[str, str]:
    head, _, rest = text.strip().partition(" ")
    return head.lower(), rest.strip()


def listed(command: Command, audience: str) -> bool:
    """Whether `help` shows the command to the audience."""
    return not command.hidden and runnable(command, audience)


def runnable(command: Command, audience: str) -> bool:
    """The owner runs everything; a player runs only what is meant for players."""
    return audience == OWNER or command.audience != OWNER


def display_summary(command: Command) -> str:
    """Summary with `[owner]` tag when restricted to the owner."""
    return f"{command.summary} [owner]" if command.owner_only else command.summary


class CommandRegistry:
    """A self-contained command namespace, optionally prefixed with an activity's trigger."""

    def __init__(self, prefix: str = ""):
        self.prefix = prefix.strip()
        self.commands: list[Command] = []
        self.nouns: dict[str, str] = {}
        self.sections: dict[str, str] = {}
        self.labels: dict[str, str] = {}
        self._registered: set[str] = set()

    def register_once(self, key: str, register: Callable[[], None]) -> None:
        """Runs `register` the first time this registry sees `key`."""
        if key in self._registered:
            return
        self._registered.add(key)
        register()

    def help_cmd(self) -> str:
        return f"{self.prefix} help".strip()

    def usage_of(self, command: Command) -> str:
        return f"{self.prefix} {command.usage}".strip()

    def set_section(self, noun: str, section: str) -> None:
        self.sections[noun] = section

    def command(
        self,
        noun: str,
        verb: str,
        args: str,
        summary: str,
        types: tuple[Converter, ...] = (),
        default: bool = False,
        audience: str = OWNER,
        traits: Traits = NO_TRAITS,
    ):
        """Registers the handler; `types` holds one converter per entry of `args`."""
        names = tuple(args.split())
        if len(types) != len(names):
            raise ValueError(
                f"{noun} {verb}: {len(names)} arguments, {len(types)} types"
            )
        normalized_aliases = tuple(
            dict.fromkeys(a.strip().lower() for a in traits.aliases if a.strip())
        )

        def register(run: Callable[..., list[str]]):
            self.commands.append(
                Command(
                    noun,
                    verb,
                    names,
                    summary,
                    run,
                    types,
                    default,
                    audience,
                    hidden=traits.hidden,
                    aliases=normalized_aliases,
                    owner_only=traits.owner_only,
                )
            )
            doc = traits.about or sys.modules[run.__module__].__doc__
            if doc:
                self.nouns.setdefault(noun, doc.strip())
            if traits.section:
                self.sections.setdefault(noun, traits.section)
            if traits.label:
                self.labels.setdefault(noun, traits.label)
            return run

        return register

    def for_noun(self, noun: str, audience: str = OWNER) -> list[Command]:
        return [
            c
            for c in self.commands
            if (c.noun == noun or (not c.verb and noun in c.aliases))
            and runnable(c, audience)
        ]

    def has_noun(self, noun: str) -> bool:
        return any(
            c.noun == noun or (not c.verb and noun in c.aliases) for c in self.commands
        )

    def lookup(self, text: str, audience: str = OWNER) -> tuple[Command, str]:
        """The command `text` names for the audience, and the text after it."""
        noun, rest = _split(text)
        commands = self.for_noun(noun, audience)
        if not commands:
            raise CommandError(f'no command "{noun}"; "{self.help_cmd()}" lists nouns')
        named = [c for c in commands if c.verb]
        fallback = next((c for c in commands if not c.verb), None)
        if not named:
            return commands[0], rest
        verb, tail = _split(rest)
        if not verb:
            return self._default(noun, commands), ""
        for cmd in named:
            if cmd.verb == verb or verb in cmd.aliases:
                return cmd, tail
        if fallback is not None:
            return fallback, rest
        raise CommandError(
            f'no verb "{verb}" for {noun}; "{self.help_cmd()} {noun}" lists verbs'
        )

    def _default(self, noun: str, commands: list[Command]) -> Command:
        cmd = next((c for c in commands if c.default), None)
        if cmd is None:
            raise CommandError(
                f'{noun} needs a verb; "{self.help_cmd()} {noun}" lists verbs'
            )
        return cmd


OWNER_REGISTRY = CommandRegistry()
command = OWNER_REGISTRY.command
