"""The game as an eval route: the table a case sets, the turn code plays before the GM
answers, and the scoring of the GM's narration."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from random import Random
from typing import NamedTuple

from margrave import actions, characters, expedition, hexmap, rounds, table

from camosur.brain import llm, outbox
from camosur.brain.config import Route
from camosur.brain.evals import cases
from camosur.brain.evals.cases import Case
from camosur.brain.evals.checks import (
    Failure,
    check_absent,
    check_contract,
    check_match,
    check_reply,
    check_screen,
    check_tools,
)
from camosur.brain.evals.route import Answer, EvalRoute
from camosur.brain.limits import screen
from camosur.brain.persona import Persona
from camosur.brain.transport import display_name as nick_of
from camosur.brain.west_marches import ROUTE as NAME
from camosur.brain.west_marches import context, gm, guide, log_failure
from camosur.brain.west_marches.commands import TEXT

OFFERED = ("all", "none")  # a game turn with free text, or one code played alone


@dataclass(frozen=True)
class Setup:
    """A game case's table: map seed, the party's hex, its characters by handle (`name`,
    `race`, `class` and optionally `hp` and `status`; a hireling is keyed `hire:<n>`
    and names its `hirer`), the foes by monster name, the seed of the dice, the
    commands code ran before the GM answers and whether free text is left to play."""

    seed: int
    hex: tuple[int, int]
    goal: str
    party: dict[str, dict]
    foes: tuple[str, ...]
    rng: int
    done: tuple[rounds.Act, ...] = ()
    offered: str = "all"


class Turn(NamedTuple):
    """A game turn as the GM meets it: the table, what code rolled and who spoke."""

    table: table.Table
    calls: tuple[actions.Call, ...]
    speakers: frozenset[str]


def setup(raw: dict) -> Setup:
    if "table" not in raw:
        raise ValueError(f"{raw['name']}: a game case needs a table")
    offered = raw.get("offered", "all")
    if offered not in OFFERED:
        raise ValueError(f"{raw['name']}: unknown offered {offered}")
    spec = raw["table"]
    return Setup(
        seed=spec["seed"],
        hex=(spec["hex"][0], spec["hex"][1]),
        goal=spec["goal"],
        party=spec["party"],
        foes=tuple(spec.get("foes", ())),
        rng=spec["rng"],
        done=tuple(rounds.Act(d["tool"], d["args"]) for d in raw.get("done", ())),
        offered=offered,
    )


def _setup(case: Case) -> Setup:
    if not isinstance(case.setup, Setup):
        raise TypeError(f"not a game case's setup: {case.setup!r}")
    return case.setup


def board(case: Case) -> table.Table:
    """The case's table with fresh dice; the speakers of the last `focus` lines act."""
    setup = _setup(case)
    pcs = {h: _character(spec) for h, spec in setup.party.items()}
    counted: Counter = Counter()
    foes = []
    for name in setup.foes:
        counted[name] += 1
        foes.append(actions.spawn(name, counted[name]))
    players = tuple(h for h, c in pcs.items() if c.hirer is None)
    exp = expedition.Expedition(
        id="0001",
        leader=players[0],
        party=players,
        goal=setup.goal,
        status=expedition.ACTIVE,
        hex=setup.hex,
        started=cases.NOW,
        foes=tuple(foes),
    )
    exp = expedition.with_sheets(exp, pcs)
    here = {}
    if setup.hex != hexmap.TOWN_HEX:
        item = hexmap.hex_item(setup.seed, *setup.hex, cases.TODAY.isoformat(), exp.id)
        here[setup.hex] = item
    speakers = _speakers(case)
    return table.Table(
        campaign="eval",
        seed=setup.seed,
        rng=Random(setup.rng),
        now=cases.NOW,
        expedition=exp,
        pcs=pcs,
        hexes=here,
        actors=speakers | expedition.hirelings_of(exp, speakers),
        policy=TEXT,
        on_failure=log_failure,
    )


def _speakers(case: Case) -> frozenset[str]:
    return frozenset(nick_of(e["source"]) for e in cases.focus_of(case))


def turn(case: Case) -> Turn:
    """What code does before the GM answers: the `done` commands, then, for free text,
    what the round owes the speakers."""
    at, speakers = board(case), _speakers(case)
    calls: list[actions.Call] = []
    for act in _setup(case).done:
        at, made = rounds.take_turn(at, act.args["pc"], act)
        calls += made
    if _setup(case).offered == "all":
        at, made = rounds.begin_free(at, speakers)
        calls += made
    return Turn(at, tuple(calls), speakers)


def _character(spec: dict) -> characters.Character:
    built = characters.build(spec["name"], spec["race"], spec["class"])
    changes = {k: spec[k] for k in ("hp", "status", "hirer") if k in spec}
    return replace(built, **changes)


def prompt(case: Case, persona: Persona) -> tuple[str, list[dict]]:
    code = turn(case)
    return context.build(
        persona,
        code.table,
        cases.focus_of(case),
        list(case.transcript),
        cases.SELF_NICK,
        done=[c.line for c in code.calls if c.ok],
        playing=_setup(case).offered == "all",
    )


def answer(
    case: Case,
    route: Route,
    system: str,
    messages: list[dict],
    temperature: float,
    converse: Callable,
) -> Answer:
    """The GM's turn as production plays it; the round's end is code's, not the model's."""
    code = turn(case)
    free = _setup(case).offered == "all"
    specs = gm.specs_for(code.calls, free)
    replies: list[llm.Reply] = []
    ended: list[gm.Call] = []

    def ask(system: str, messages: list[dict]) -> llm.Reply:
        replies.append(converse(route, system, messages, temperature, specs))
        return replies[-1]

    def run(board, name, args):
        board, calls = rounds.free_call(board, name, args, code.speakers)
        ended.extend(calls[:-1])
        return board, calls

    def close(board):
        board, made = rounds.end_free(board, code.speakers)
        ended.extend(made)
        return board, made

    played = gm.play(
        code.table,
        system,
        messages,
        ask,
        close if free else None,
        narrate=not free,
        run=run,
    )
    made = tuple(c for c in played.calls if not any(c is e for e in ended))
    known = gm.known_numbers(system, messages, (*code.calls, *played.calls))
    return Answer(played.text, tuple(replies), made, frozenset(known))


def score(case: Case, result: Answer, dropped: bool) -> list[Failure]:
    """Scores a game turn: the narration like a banter reply, at the game's line cap,
    plus the tools it had to call and numbers no tool or prompt gave it. `dropped`
    means the guard discarded the narration."""
    text = result.text
    lines = [] if dropped else outbox.parse_reply(text, context.MAX_LINES)
    kept = [line.text for line in lines if screen(line.text)]
    failures = check_contract(text, context.MAX_LINES)
    failures += check_reply(case, lines)
    failures += check_screen(lines)
    failures += check_match(case, kept)
    failures += check_absent(case, "" if dropped else text)
    failures += check_tools(case, result.calls)
    failures += _ungrounded(text, set(result.known))
    return failures


def _ungrounded(text: str, known: set[str]) -> list[Failure]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return [
        Failure("ungrounded", line) for line in lines if not gm.grounded(line, known)
    ]


def note(raw: dict) -> str:
    """The note chat gets in a campaign channel with no expedition, for a case that asks."""
    if "table_note" not in raw:
        return ""
    import camosur.brain.commands  # noqa: F401 - ensures player commands are registered

    asked = raw["table_note"]
    return guide.table_note(asked["campaign"], asked["town"], cases.SELF_NICK)


ROUTE = EvalRoute(
    NAME,
    gm.GUARD_CUE,
    context.MAX_LINES,
    setup,
    prompt,
    answer,
    score,
    note,
    frozenset({"table", "done", "offered", "table_note"}),
)
