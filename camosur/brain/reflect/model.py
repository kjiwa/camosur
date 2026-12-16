"""What a night of reflection reads and decides: speakers, revisions, the night itself."""

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import NamedTuple

from camosur.brain import identity
from camosur.brain.app import App
from camosur.brain.biography import Fact, Proposal
from camosur.brain.config import Owner
from camosur.brain.lines import effective_nicks
from camosur.shared.keys import CHAN_PREFIX, split_pk

MAX_MOMENTS = 5  # the cap on style and life notes per person per channel


class Person(NamedTuple):
    """A speaker with what is stored for them: style, and this channel's life, follow-ups and
    moments."""

    nick: str
    confidence: str
    style: list[str]
    life: list[str]
    followups: list[str]
    moments: tuple[str, ...] = ()


class Followup(NamedTuple):
    text: str
    due: str


@dataclass(frozen=True)
class MomentProposal:
    text: str = ""
    evidence: tuple[str, ...] = ()
    again: int | None = (
        None  # the stored moment, numbered from 1 as the prompt shows it
    )


class Revised(NamedTuple):
    style: list[str]
    life: list[str]
    followups: list[Followup]
    evidence: tuple[str, ...] = ()


class Revision(NamedTuple):
    people: dict[str, Revised]
    dropped: int
    room_note: str | None = None


class Memory(NamedTuple):
    """What a night adds to the persona's facts and, by nick, to its shared moments."""

    facts: tuple[Proposal, ...] = ()
    facts_dropped: int = 0
    moments: dict[str, tuple[MomentProposal, ...]] = {}
    moments_dropped: int = 0


class Speaker(NamedTuple):
    handle: str
    person: Person
    notes: dict[str, list[dict]]
    followups: list[dict]


@dataclass
class Night:
    app: App
    pk: str
    local: datetime
    lines: list[dict]
    masks: dict[str, list[str]]
    seens: dict[str, dict]
    speakers: list[Speaker]
    chat_lines: list[dict] = field(default_factory=list)
    room_note: str = ""
    active_nick: str | None = None
    own: list[dict] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)

    @property
    def conversation(self) -> list[dict]:
        return sorted([*self.lines, *self.own], key=lambda e: e["sk"])

    @property
    def nicks(self) -> tuple[str, ...]:
        return effective_nicks(
            self.app.config.nicks_for(self.network), self.active_nick
        )

    @property
    def nick(self) -> str:
        return self.nicks[0]

    @property
    def network(self) -> str:
        return split_pk(self.pk)[0]

    @property
    def owner(self) -> Owner:
        return identity.effective_owner(
            self.app.config,
            self.app.store.runtime(),
            self.app.store.auth(self.network),
            self.network,
        )

    @property
    def channel(self) -> str:
        return self.pk.removeprefix(CHAN_PREFIX)

    @property
    def today(self) -> date:
        return self.local.date()

    @property
    def people(self) -> list[Person]:
        return [s.person for s in self.speakers]

    def resolve(self, prefix: str, account: str | None = None) -> identity.Identity:
        app = self.app
        return identity.resolve(
            prefix,
            self.owner,
            self.masks,
            self.seens,
            app.store.clock(),
            self.network,
            account=account,
        )
