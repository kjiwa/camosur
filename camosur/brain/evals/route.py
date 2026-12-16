"""What an activity declares to put its own route through the evals."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from camosur.brain import llm

if TYPE_CHECKING:
    from camosur.brain.config import Route
    from camosur.brain.evals.cases import Case
    from camosur.brain.evals.checks import Failure
    from camosur.brain.persona import Persona


class Answer(NamedTuple):
    """The model's answer: its text, every model reply it took, and for a route with
    tools the calls it made (each with `name`, `ok` and `line`) and the figures its
    prompt and tools supplied."""

    text: str
    replies: tuple[llm.Reply, ...]
    calls: tuple = ()
    known: frozenset[str] = frozenset()


@dataclass(frozen=True)
class EvalRoute:
    """An activity's route as the evals run it, declared as the activity's `eval_route`.

    `setup` reads what the activity needs from a case's JSON and raises `ValueError`
    when it is missing; `prompt` builds the production prompt for the case; `answer`
    asks the model as production does; `score` returns the failures of an answer, which
    the guard dropped when `dropped`; `note` is the activity's note to chat in the
    channel the case describes, empty when its JSON asks for none; `keys` are the
    top-level case keys these read."""

    name: str
    guard_cue: str
    max_lines: int
    setup: Callable[[dict], object]
    prompt: Callable[["Case", "Persona"], tuple[str, list[dict]]]
    answer: Callable[["Case", "Route", str, list[dict], float, Callable], Answer]
    score: Callable[["Case", Answer, bool], list["Failure"]]
    note: Callable[[dict], str]
    keys: frozenset[str] = frozenset()
