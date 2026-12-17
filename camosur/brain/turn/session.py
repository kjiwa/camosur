"""A turn's inputs: the app, the pk's recent lines, the stored state and who is who."""

from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from typing import NamedTuple

from camosur.brain import budget, identity
from camosur.brain.app import App
from camosur.brain.config import Owner
from camosur.brain.lines import HasSpoken, effective_nicks, local_time, spoken_from
from camosur.brain.regard import Stance
from camosur.brain.rhythm import Rhythm, rhythm_of
from camosur.brain.store import Store
from camosur.brain.transport import IRC, TransportProfile
from camosur.shared.keys import CHAN_PREFIX, PRIV_PREFIX, iso, split_pk

BACKLOG_SECONDS = 12 * 3600
TRANSCRIPT_SECONDS = BACKLOG_SECONDS
STREAM_EVENTS = 50
BACKLOG_EVENTS = 200


@dataclass
class Session:
    app: App
    pk: str
    now: float
    local: datetime
    runtime: dict
    auth: dict
    pk_state: dict
    masks: dict[str, list[str]]
    seens: dict[str, dict]
    recent: list[dict]
    notice: float = 0.0
    queued: list[dict] = field(default_factory=list)
    holder: str = ""
    held: bool = False
    transport: TransportProfile = IRC
    active_nick: str | None = None
    verdicts: dict[str, str] = field(default_factory=dict)
    stances: dict[str, Stance] = field(default_factory=dict)

    @property
    def store(self) -> Store:
        return self.app.store

    @cached_property
    def has_spoken(self) -> HasSpoken:
        store, pk = self.app.store, self.pk
        return spoken_from(lambda: store.first_lines(pk))

    @property
    def meter(self) -> budget.Meter:
        return budget.Meter(
            self.store, self.local, self.app.config.budget, self.app.spend_today
        )

    @property
    def owner(self) -> Owner:
        return identity.effective_owner(
            self.app.config, self.runtime, self.auth, self.network
        )

    @property
    def nicks(self) -> tuple[str, ...]:
        return effective_nicks(
            self.app.config.nicks_for(self.network), self.active_nick
        )

    @property
    def nick(self) -> str:
        return self.nicks[0]

    @property
    def ignore_prefixes(self) -> tuple[str, ...]:
        return self.app.config.ignore_prefixes_for(self.network)

    @property
    def today(self) -> str:
        return self.local.date().isoformat()

    @property
    def is_dm(self) -> bool:
        return self.pk.startswith(PRIV_PREFIX)

    @property
    def network(self) -> str:
        return split_pk(self.pk)[0]

    @property
    def target(self) -> str:
        """Where this pk's replies go: the channel name, or the nick for a private chat."""
        return split_pk(self.pk)[1]

    @property
    def channel(self) -> str:
        """The channel id, `<network>#<name>`: the tag on notes and follow-ups."""
        return self.pk.removeprefix(CHAN_PREFIX)

    @property
    def answered(self) -> str:
        return self.pk_state.get("answered", "")

    @property
    def rhythm(self) -> Rhythm:
        return rhythm_of(self.pk_state)

    @property
    def chattiness(self) -> int:
        if self.is_dm:
            return 0
        channel = self.store.channels(
            self.app.config.networks,
            default_for=self.app.config.default_chattiness_for,
        ).get(self.channel)
        return channel["chattiness"] if channel else 0


class Heard(NamedTuple):
    event: dict
    who: identity.Identity


def open_session(app: App, pk: str, window: int, limit: int) -> Session:
    store = app.store
    now = store.clock()
    network = split_pk(pk)[0]
    runtime = store.runtime()
    auth = store.auth(network)
    pk_state = store.pk_state(pk)
    masks, seens = identity.known_people(app, network, runtime=runtime, auth=auth)
    session = Session(
        app=app,
        pk=pk,
        now=now,
        local=local_time(app.config, now),
        runtime=runtime,
        auth=auth,
        pk_state=pk_state,
        masks=masks,
        seens=seens,
        recent=store.recent_events(pk, iso(now - window), limit),
        active_nick=store.active_nick(network),
    )
    session.queued = store.queued_outbox(session.network, session.target)
    return session


def budget_status(session: Session) -> str:
    return budget.status(session.store, session.local, session.app.config.budget)
