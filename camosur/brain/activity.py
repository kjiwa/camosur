"""The seam between the serving loop and what camosur does in a channel."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from camosur.brain import outbox
from camosur.brain.store import Store
from camosur.brain.turn.session import Heard, Session

if TYPE_CHECKING:
    from camosur.brain.commands.registry import CommandRegistry


@dataclass(frozen=True)
class Output:
    """How an activity's replies are produced and checked: model route, the most lines
    sent, whether narration lines go out, the guard's rules for the reply and the pace its
    lines are typed at. When `fresh` is set, a drafted line camosur already said in the
    transcript is not sent. `opener` marks lines that start a conversation."""

    route: str
    max_lines: int
    narration: bool
    cue: str
    pace: outbox.Pace
    activity: str = ""
    retry: bool = False
    fresh: bool = False
    opener: bool = False


@dataclass(frozen=True)
class CommandSpec:
    """Public or hidden chat trigger prefixes claimed by an activity."""

    triggers: tuple[str, ...]
    hidden: bool = False
    summary: str = ""
    usage: str = ""
    registry: "CommandRegistry | None" = None


def format_spec_help(spec: CommandSpec) -> list[str]:
    """Single-line usage and summary for a channel command spec."""
    label = spec.usage or spec.triggers[0]
    return [f"{label}: {spec.summary}"] if spec.summary else [label]


class Activity(Protocol):
    commands: tuple[CommandSpec, ...]

    def claim(self, session: Session, heard: list[Heard]) -> list[Heard]:
        """The lines this activity takes from the unclaimed `heard`."""
        ...

    def turn(self, session: Session, heard: list[Heard]) -> None:
        """Acts on the claimed lines and logs its own turn line."""
        ...

    def holds(self, session: Session) -> bool:
        """True while this activity keeps camosur in the channel."""
        ...

    def tick(self, session: Session) -> None:
        """Periodic work, run under the channel's lock."""
        ...

    def forget(self, store: Store, handle: str) -> list[str]:
        """Deletes what this activity stores about the person; one line per thing it
        deleted that the owner would not expect, empty when there was none."""
        ...

    def channel_note(self, session: Session) -> str:
        """Optional context note for chat in this channel when this activity is idle."""
        ...

    # Optional hooks an activity may also define (checked via getattr):
    # - register_owner_commands(self, registry: CommandRegistry) -> None
    # - pre_tick(self, app: App, pks: list[str]) -> None
    # - status_lines(self, ctx: Context) -> list[str]
    # - presence_section(self, store: Store, config: Config, now: float, local: datetime) -> dict
    # - channel_summary(self, item: dict, config: Config | None = None) -> str
    # - channel_value(self, item: dict, config: Config | None = None) -> str
    # - status_summary(self, item: dict) -> str
    # - publish_maps(self, app: App, state: dict[str, str]) -> None, which writes the
    #   public pages it serves under `map/` in the configured `out`
    # - routes: dict[str, RouteShape], the model routes it adds to the host's
    # - eval_route: "module:ROUTE" of its `EvalRoute`, loaded only when evals run
