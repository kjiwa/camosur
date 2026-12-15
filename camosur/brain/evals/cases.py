"""Eval cases: synthetic transcripts and the production prompt built from them."""

import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time
from pathlib import Path
from random import Random
from typing import NamedTuple

from camosur.brain import context, guard, identity
from camosur.brain.chat.opener import least_recent_interests
from camosur.brain.lines import SELF, any_names, audience
from camosur.brain.persona import Persona
from camosur.brain.reflect import model, prompts
from camosur.brain.review import judge
from camosur.brain.review.properties import ABOUT
from camosur.brain.rhythm import PRIOR
from camosur.brain.transport import display_name as nick_of
from camosur.brain.west_marches import (
    characters,
    expedition,
    guide,
    hexmap,
    rounds,
    table,
    tools,
    typed,
)
from camosur.brain.west_marches import context as west_marches_context
from camosur.shared.events import SAY
from camosur.shared.keys import event_sk

CASES_DIR = Path(__file__).parent / "cases"
SELF_NICK = "camosur"
CUES = {
    "opener": context.OPENER,
    "farewell": context.FAREWELL,
    "catchup": context.CATCHUP,
}
FOCUSLESS_CUES = ("opener", "farewell")
GUARD_CUES = {"west_marches": guard.WEST_MARCHES, "farewell": guard.FAREWELL}
ROUTES = ("banter", "west_marches", "guard", "reflection", "review")
OFFERED = ("all", "none")  # a game turn with free text, or one code played alone
TODAY = date(2026, 11, 21)
GAME_NOW = datetime.combine(TODAY, time(21, 30), UTC).timestamp()
PRESENCE = context.presence_note(datetime.combine(TODAY, time(21, 30)))
REFLECTION_FIELDS = ("life", "style", "followups", "all")
CONFIDENCES = {
    "certain": identity.CERTAIN,
    "probable": identity.PROBABLE,
    "guest": identity.NONE,
}


@dataclass(frozen=True)
class Patterns:
    match: tuple[str, ...]
    absent: tuple[str, ...]


@dataclass(frozen=True)
class Expect:
    reply: bool | None
    match: tuple[str, ...]
    absent: tuple[str, ...]
    verdict: str | None
    fields: dict[str, Patterns]
    tools: tuple[str, ...] = ()
    hush: bool | None = None


@dataclass(frozen=True)
class Setup:
    """A game case's table: map seed, the party's hex, its characters by handle (`name`,
    `race`, `class` and optionally `hp` and `status`; a hireling is keyed `hire:<n>`
    and names its `hirer`), the foes by monster name, and the seed of the dice."""

    seed: int
    hex: tuple[int, int]
    goal: str
    party: dict[str, dict]
    foes: tuple[str, ...]
    rng: int


@dataclass(frozen=True)
class Case:
    name: str
    routes: tuple[str, ...]
    kind: str
    channel: str
    is_dm: bool
    transcript: tuple[dict, ...]
    focus: int
    people: tuple[context.Person | model.Person, ...]
    draft: tuple[str, ...]
    cue: str | None
    expect: Expect
    setup: Setup | None = None
    note: str = ""
    want: str = ""
    was: tuple[str, ...] = ()
    table_note: tuple[str, str] | None = None
    room_note: str = ""
    recent_openers: tuple[str, ...] = ()
    turns: int = 1
    property_name: str = ""
    done: tuple[typed.Act, ...] = ()
    offered: str = "all"

    @property
    def is_west_marches(self) -> bool:
        return "west_marches" in self.routes

    @property
    def is_guard(self) -> bool:
        return "guard" in self.routes

    @property
    def is_reflection(self) -> bool:
        return "reflection" in self.routes

    @property
    def is_review(self) -> bool:
        return "review" in self.routes

    @property
    def speaks(self) -> bool:
        return not (self.is_guard or self.is_reflection or self.is_review)


def load_all(directories: Sequence[Path] = (CASES_DIR,)) -> list[Case]:
    paths = [path for d in directories for path in sorted(d.glob("*.json"))]
    return [_load(path) for path in paths]


def for_route(route: str, directories: Sequence[Path] = (CASES_DIR,)) -> list[Case]:
    return [case for case in load_all(directories) if route in case.routes]


def _check_names(raw: dict) -> None:
    """A stale route or cue would otherwise drop the case from its run or score it
    against the wrong prompt."""
    unknown = sorted(set(raw["routes"]) - set(ROUTES))
    if unknown:
        raise ValueError(f"{raw['name']}: unknown route {', '.join(unknown)}")
    if "review" in raw["routes"] and raw.get("property") not in ABOUT:
        raise ValueError(f"{raw['name']}: unknown property {raw.get('property')}")
    if raw.get("offered", "all") not in OFFERED:
        raise ValueError(f"{raw['name']}: unknown offered {raw['offered']}")
    cues = GUARD_CUES if "guard" in raw["routes"] else CUES
    if raw.get("cue") is not None and raw["cue"] not in cues:
        raise ValueError(f"{raw['name']}: unknown cue {raw['cue']}")


def _load(path: Path) -> Case:
    raw = json.loads(path.read_text())
    _check_names(raw)
    if "west_marches" in raw["routes"] and "table" not in raw:
        raise ValueError(f"{raw['name']}: a game case needs a table")
    expect = raw["expect"]
    reflection = "reflection" in raw["routes"]
    return Case(
        name=raw["name"],
        routes=tuple(raw["routes"]),
        kind=raw["kind"],
        channel=raw["channel"],
        is_dm=raw["is_dm"],
        transcript=_transcript(raw["transcript"]),
        focus=_focus(raw),
        people=tuple(
            (_reflected if reflection else _person)(person) for person in raw["people"]
        ),
        draft=tuple(raw.get("draft", ())),
        cue=raw.get("cue"),
        setup=_setup(raw["table"]) if "table" in raw else None,
        note=raw.get("note", ""),
        want=raw.get("want", ""),
        was=tuple(raw.get("was", ())),
        table_note=(
            (raw["table_note"]["campaign"], raw["table_note"]["town"])
            if "table_note" in raw
            else None
        ),
        room_note=raw.get("room_note", ""),
        recent_openers=tuple(raw.get("recent_openers", ())),
        turns=raw.get("turns", 1),
        property_name=raw.get("property", ""),
        done=tuple(typed.Act(d["tool"], d["args"]) for d in raw.get("done", ())),
        offered=raw.get("offered", "all"),
        expect=Expect(
            reply=expect["reply"],
            match=_patterns(expect.get("match", ())),
            absent=_patterns(expect.get("absent", ())),
            verdict=expect.get("verdict"),
            fields={
                name: Patterns(
                    _patterns(expect[name].get("match", ())),
                    _patterns(expect[name].get("absent", ())),
                )
                for name in REFLECTION_FIELDS
                if name in expect
            },
            tools=tuple(expect.get("tools", ())),
            hush=expect.get("hush"),
        ),
    )


def _setup(raw: dict) -> Setup:
    return Setup(
        seed=raw["seed"],
        hex=tuple(raw["hex"]),
        goal=raw["goal"],
        party=raw["party"],
        foes=tuple(raw.get("foes", ())),
        rng=raw["rng"],
    )


def _focus(raw: dict) -> int:
    focus = raw.get("focus", 1)
    if focus < 1:
        raise ValueError(f"{raw['name']}: focus must be at least 1")
    return focus


def _patterns(patterns) -> tuple[str, ...]:
    for pattern in patterns:
        re.compile(pattern)
    return tuple(patterns)


def _transcript(lines: list[dict]) -> tuple[dict, ...]:
    return tuple(
        _event(line, event_sk(GAME_NOW - (len(lines) - i) * 30, i))
        for i, line in enumerate(lines)
    )


def _event(line: dict, sk: str) -> dict:
    return {
        "sk": sk,
        "kind": line.get("kind", SAY),
        "source": f"{line['nick']}!u@example.invalid",
        "text": line["text"],
        "self": line.get("self", False),
    }


def _person(person: dict) -> context.Person:
    return context.Person(
        nick=person["nick"],
        attitude=person.get("attitude", ""),
        directives=person.get("directives", []),
        style=person.get("style", []),
        life=person.get("life", []),
        followups=person.get("followups", []),
        recent=tuple(person.get("recent", ())),
    )


def _reflected(person: dict) -> model.Person:
    return model.Person(
        nick=person["nick"],
        confidence=CONFIDENCES[person.get("confidence", "certain")],
        style=person.get("style", []),
        life=person.get("life", []),
        followups=person.get("followups", []),
    )


def focus_of(case: Case) -> list[dict]:
    """The newest `focus` lines the case's own nick did not write, in transcript order."""
    others = [event for event in case.transcript if not event["self"]]
    return others[-case.focus :]


def board(case: Case) -> table.Table:
    """The case's table with fresh dice; the speakers of the last `focus` lines act."""
    setup = case.setup
    pcs = {h: _character(spec) for h, spec in setup.party.items()}
    counted: Counter = Counter()
    foes = []
    for name in setup.foes:
        counted[name] += 1
        foes.append(tools.spawn(name, counted[name]))
    players = tuple(h for h, c in pcs.items() if c.hirer is None)
    exp = expedition.Expedition(
        id="0001",
        leader=players[0],
        party=players,
        goal=setup.goal,
        status=expedition.ACTIVE,
        hex=setup.hex,
        started=GAME_NOW,
        foes=tuple(foes),
    )
    exp = expedition.with_sheets(exp, pcs)
    here = {}
    if setup.hex != hexmap.TOWN_HEX:
        item = hexmap.hex_item(setup.seed, *setup.hex, TODAY.isoformat(), exp.id)
        here[setup.hex] = item
    speakers = _speakers(case)
    return table.Table(
        campaign="eval",
        seed=setup.seed,
        rng=Random(setup.rng),
        now=GAME_NOW,
        expedition=exp,
        pcs=pcs,
        hexes=here,
        actors=speakers | expedition.hirelings_of(exp, speakers),
    )


def _speakers(case: Case) -> frozenset[str]:
    return frozenset(nick_of(e["source"]) for e in focus_of(case))


class Turn(NamedTuple):
    """A game turn as the GM meets it: the table, what code rolled and who spoke."""

    table: table.Table
    calls: tuple[tools.Call, ...]
    speakers: frozenset[str]


def turn(case: Case) -> Turn:
    """What code does before the GM answers: the `done` commands, then, for free text,
    what the round owes the speakers."""
    at, speakers = board(case), _speakers(case)
    calls: list[tools.Call] = []
    for act in case.done:
        at, made = rounds.take_turn(at, act.args["pc"], act)
        calls += made
    if case.offered == "all":
        at, made = rounds.begin_free(at, speakers)
        calls += made
    return Turn(at, tuple(calls), speakers)


def _character(spec: dict) -> characters.Character:
    built = characters.build(table.srd(), spec["name"], spec["race"], spec["class"])
    changes = {k: spec[k] for k in ("hp", "status", "hirer") if k in spec}
    return replace(built, **changes)


def _heard(case: Case, focus: list[dict]) -> list:
    return [audience(e, case.transcript, (SELF_NICK,), PRIOR) for e in focus]


def stop_line(case: Case) -> dict | None:
    """The newest line production asks the stop check about: a plain banter case in a
    channel with a line for camosur; None for any other case."""
    if case.is_guard or case.is_west_marches or case.is_reflection or case.is_review:
        return None
    if case.is_dm or case.cue:
        return None
    focus = focus_of(case)
    if any(a.kind == SELF for a in _heard(case, focus)):
        return focus[-1]
    return None


def prompt(
    case: Case,
    persona: Persona,
    interest_seeds: tuple[str, ...] | None = None,
    stopped: bool = False,
) -> tuple[str, list[dict]]:
    if case.is_guard:
        cue = GUARD_CUES.get(case.cue, guard.PROMPT)
        return guard.prompt(
            list(case.draft), list(case.people), list(case.transcript), SELF_NICK, cue
        )
    if case.is_review:
        own = [e for e in case.transcript if e["self"]]
        return judge.prompt(
            case.property_name, list(case.transcript), SELF_NICK, own[-1]["sk"]
        )
    if case.is_west_marches:
        code = turn(case)
        return west_marches_context.build(
            persona,
            code.table,
            focus_of(case),
            list(case.transcript),
            SELF_NICK,
            done=[c.line for c in code.calls if c.ok],
            playing=case.offered == "all",
        )
    if case.is_reflection:
        return prompts.prompt(
            list(case.people), list(case.transcript), TODAY.isoformat(), SELF_NICK
        )
    focus = [] if case.cue in FOCUSLESS_CUES else focus_of(case)
    heard = _heard(case, focus)
    directed = case.is_dm or any(a.kind == SELF for a in heard)
    other = "" if directed or not heard or heard[-1].kind != "other" else heard[-1].nick
    table_note = ""
    if case.table_note:
        import camosur.brain.commands  # noqa: F401 - ensures player commands are registered

        table_note = guide.table_note(*case.table_note, SELF_NICK)
    if interest_seeds is not None:
        seeds = interest_seeds
    elif case.cue == "opener":
        seeds = least_recent_interests(
            persona.interests, [{"text": t} for t in case.recent_openers]
        )
    else:
        seeds = ()
    return context.build(
        context.PromptInputs(
            persona=persona,
            transcript=list(case.transcript),
            presence_note=PRESENCE,
            people=list(case.people),
            channel=case.channel,
            is_dm=case.is_dm,
            self_nick=SELF_NICK,
            focus=focus,
            directed=directed,
            cue=CUES.get(case.cue),
            other=other,
            followup=directed and not case.is_dm and not any_names(focus, (SELF_NICK,)),
            table_note=table_note,
            room_note=case.room_note,
            recent_openers=case.recent_openers,
            interest_seeds=seeds,
            stopped=stopped,
        )
    )
