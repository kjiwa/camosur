"""Eval cases: synthetic transcripts and the production prompt built from them."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from camosur.brain import appraise, biography, context, guard, identity
from camosur.brain.activities import eval_routes
from camosur.brain.biography import Fact
from camosur.brain.chat import recall
from camosur.brain.chat.opener import least_recent_interests
from camosur.brain.chat.reply import FAREWELL_CUE
from camosur.brain.evals.route import EvalRoute
from camosur.brain.lines import DEFAULT_IGNORE_PREFIXES, SELF, any_names, audience
from camosur.brain.persona import Persona
from camosur.brain.reflect import job, model, prompts
from camosur.brain.review import judge
from camosur.brain.review.properties import ABOUT
from camosur.brain.rhythm import PRIOR
from camosur.brain.yomama import activity as yomama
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
ROUTES = ("banter", "guard", "reflection", "review")
TODAY = date(2026, 11, 21)
NOW = datetime.combine(TODAY, time(21, 30), UTC).timestamp()
PRESENCE = context.presence_note(datetime.combine(TODAY, time(21, 30)))
REFLECTION_FIELDS = ("life", "style", "followups", "all", "self", "moments")
# What `_load` reads; an activity declares its own top-level keys.
CASE_KEYS = frozenset(
    {
        "name",
        "routes",
        "kind",
        "channel",
        "is_dm",
        "transcript",
        "focus",
        "people",
        "biography",
        "draft",
        "cue",
        "expect",
        "note",
        "want",
        "was",
        "room_note",
        "recent_openers",
        "turns",
        "property",
        "log",
    }
)
SHARED_PERSON_KEYS = frozenset({"nick", "style", "life", "followups", "moments"})
PERSON_KEYS = SHARED_PERSON_KEYS | {"attitude", "stance", "directives", "recent"}
STANCES = ("distant", "wry")
REFLECTED_KEYS = SHARED_PERSON_KEYS | {"confidence"}
EXPECT_KEYS = frozenset(
    {"reply", "match", "absent", "verdict", "tools", "appraisal", *REFLECTION_FIELDS}
)
PATTERN_KEYS = frozenset({"match", "absent"})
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
    # None checks nothing; empty expects no tool call.
    tools: tuple[str, ...] | None = None
    # Verdicts the appraisal may be; None checks nothing.
    appraisal: tuple[str, ...] | None = None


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
    setup: object | None = None
    note: str = ""
    want: str = ""
    was: tuple[str, ...] = ()
    channel_note: str = ""
    room_note: str = ""
    recent_openers: tuple[str, ...] = ()
    turns: int = 1
    property_name: str = ""
    biography: tuple[list[Fact], list[Fact]] = ([], [])
    log: tuple[dict, ...] = ()

    @property
    def facts(self) -> list[Fact]:
        about, lately = self.biography
        return [*about, *lately]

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
    def activity_route(self) -> EvalRoute | None:
        """The route an activity declares that this case runs through."""
        declared = eval_routes()
        return next((declared[r] for r in self.routes if r in declared), None)

    @property
    def speaks(self) -> bool:
        return not (self.is_guard or self.is_reflection or self.is_review)


def routes() -> tuple[str, ...]:
    """The routes cases may name: the host's, then each activity's."""
    return (*ROUTES, *eval_routes())


def guard_cues() -> dict[str, str]:
    """The guard cues a case may name: the farewell's and `!yomama`'s, then each
    activity's."""
    return {"farewell": FAREWELL_CUE, "yomama": yomama.GUARD_CUE} | {
        r.name: r.guard_cue for r in eval_routes().values()
    }


def load_all(directories: Sequence[Path] = (CASES_DIR,)) -> list[Case]:
    paths = [path for d in directories for path in sorted(d.glob("*.json"))]
    return [_load(path) for path in paths]


def for_route(route: str, directories: Sequence[Path] = (CASES_DIR,)) -> list[Case]:
    return [case for case in load_all(directories) if route in case.routes]


def _check_names(raw: dict) -> None:
    """A stale route or cue would otherwise drop the case from its run or score it
    against the wrong prompt."""
    unknown = sorted(set(raw["routes"]) - set(routes()))
    if unknown:
        raise ValueError(f"{raw['name']}: unknown route {', '.join(unknown)}")
    if "review" in raw["routes"] and raw.get("property") not in ABOUT:
        raise ValueError(f"{raw['name']}: unknown property {raw.get('property')}")
    cues = guard_cues() if "guard" in raw["routes"] else CUES
    if raw.get("cue") is not None and raw["cue"] not in cues:
        raise ValueError(f"{raw['name']}: unknown cue {raw['cue']}")


def _check_keys(raw: dict) -> None:
    """A mistyped key would otherwise leave the case passing without what it asks for."""
    activity = {key for route in eval_routes().values() for key in route.keys}
    person = REFLECTED_KEYS if "reflection" in raw["routes"] else PERSON_KEYS
    expect = raw["expect"]
    checked = [
        ("key", raw, CASE_KEYS | activity),
        *(("person key", p, person) for p in raw["people"]),
        ("expect key", expect, EXPECT_KEYS),
        *(
            (f"expect.{name} key", expect[name], PATTERN_KEYS)
            for name in REFLECTION_FIELDS
            if name in expect
        ),
    ]
    for label, given, known in checked:
        if unknown := sorted(set(given) - known):
            raise ValueError(f"{raw['name']}: unknown {label} {', '.join(unknown)}")


def _load(path: Path) -> Case:
    raw = json.loads(path.read_text())
    _check_names(raw)
    _check_keys(raw)
    declared = eval_routes()
    setups = [declared[name].setup(raw) for name in raw["routes"] if name in declared]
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
        setup=setups[0] if setups else None,
        note=raw.get("note", ""),
        want=raw.get("want", ""),
        was=tuple(raw.get("was", ())),
        channel_note="\n\n".join(
            note for r in declared.values() if (note := r.note(raw))
        ),
        room_note=raw.get("room_note", ""),
        recent_openers=tuple(raw.get("recent_openers", ())),
        turns=raw.get("turns", 1),
        property_name=raw.get("property", ""),
        biography=_biography(raw.get("biography", ()), raw["channel"]),
        log=_log(raw.get("log", ())),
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
            tools=tuple(expect["tools"]) if "tools" in expect else None,
            appraisal=_appraisal(expect.get("appraisal")),
        ),
    )


def _appraisal(wanted: str | list[str] | None) -> tuple[str, ...] | None:
    if wanted is None:
        return None
    kinds = (wanted,) if isinstance(wanted, str) else tuple(wanted)
    if unknown := sorted(set(kinds) - set(appraise.KINDS)):
        raise ValueError(f"unknown appraisal {', '.join(unknown)}")
    return kinds


def _log(lines: Sequence[dict]) -> tuple[dict, ...]:
    """The kept lines from earlier days, each `days` before the case's today."""
    return tuple(
        _event(line, event_sk(NOW - line["days"] * 86400 + i, i))
        for i, line in enumerate(lines)
    )


def _day(days: int) -> str:
    return (TODAY - timedelta(days=days)).isoformat()


TOLD = ("here", "elsewhere", "nowhere")


def _fact(n: int, raw: dict, channel: str) -> biography.Fact:
    """`told` says who has heard it: this channel (the default), another, or nobody."""
    told = raw.get("told", "here")
    if told not in TOLD:
        raise ValueError(f"unknown told {told}")
    rooms = {"here": (channel,), "elsewhere": (f"{channel}-elsewhere",), "nowhere": ()}
    source = biography.LIVED if told == "nowhere" else biography.SAID
    return biography.Fact(
        n, raw["kind"], raw["text"], _day(raw["days"]), rooms[told], source
    )


def _biography(
    stored: Sequence[dict], channel: str
) -> tuple[list[biography.Fact], list[biography.Fact]]:
    facts = [_fact(n, f, channel) for n, f in enumerate(stored, 1)]
    return biography.usable(facts, TODAY.isoformat())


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
        _event(line, event_sk(NOW - (len(lines) - i) * 30, i))
        for i, line in enumerate(lines)
    )


def _event(line: dict, sk: str) -> dict:
    return {
        "sk": sk,
        "kind": line.get("kind", SAY),
        "source": f"{line['nick']}!u@example.invalid",
        "text": line["text"],
        "self": line.get("self", False),
        **({"activity": line["activity"]} if "activity" in line else {}),
    }


def _attitude(person: dict) -> str:
    """The stated attitude, or the one the persona's stances give; not both."""
    stance = person.get("stance", ())
    if stance and "attitude" in person:
        raise ValueError(f"{person['nick']}: give stance or attitude, not both")
    if unknown := sorted(set(stance) - set(STANCES)):
        raise ValueError(f"{person['nick']}: unknown stance {', '.join(unknown)}")
    return person.get("attitude") or context.attitude_for(
        "distant" in stance, "wry" in stance
    )


def _person(person: dict) -> context.Person:
    return context.Person(
        nick=person["nick"],
        attitude=_attitude(person),
        directives=person.get("directives", []),
        style=person.get("style", []),
        life=person.get("life", []),
        followups=person.get("followups", []),
        recent=tuple(person.get("recent", ())),
        moments=tuple(
            context.Moment(m["text"], _day(m["days"]))
            for m in person.get("moments", ())
        ),
    )


def _reflected(person: dict) -> model.Person:
    return model.Person(
        nick=person["nick"],
        confidence=CONFIDENCES[person.get("confidence", "certain")],
        style=person.get("style", []),
        life=person.get("life", []),
        followups=person.get("followups", []),
        moments=tuple(m["text"] for m in person.get("moments", ())),
    )


def conversation_of(case: Case) -> list[dict]:
    """The lines reflection reads: all but the own lines an activity wrote."""
    return [e for e in case.transcript if not e["self"] or job.from_chat(e)]


def memory_prompt(case: Case) -> tuple[str, list[dict]] | None:
    """The second reflection call's prompt, or None when the persona said nothing."""
    conversation = conversation_of(case)
    if not any(e["self"] for e in conversation):
        return None
    return prompts.memory_prompt(
        list(case.people),
        conversation,
        TODAY.isoformat(),
        SELF_NICK,
        case.facts,
    )


def focus_of(case: Case) -> list[dict]:
    """The newest `focus` lines the case's own nick did not write, in transcript order."""
    others = [event for event in case.transcript if not event["self"]]
    return others[-case.focus :]


def _heard(case: Case, focus: list[dict]) -> list:
    return [
        audience(e, case.transcript, (SELF_NICK,), PRIOR, lambda nick, sk: False)
        for e in focus
    ]


def stop_line(case: Case) -> dict | None:
    """The newest line production asks the stop check about: a plain banter case in a
    channel with a line for camosur; None for any other case."""
    if case.is_guard or case.activity_route or case.is_reflection or case.is_review:
        return None
    if case.is_dm or case.cue:
        return None
    focus = focus_of(case)
    if any(a.kind == SELF for a in _heard(case, focus)):
        return focus[-1]
    return None


def search_for(case: Case) -> recall.Recall | None:
    """The log search production offers this case's turn, over its log and transcript;
    None for a turn that is offered none. A private message is taken to be from a known
    person."""
    if not case.speaks or case.activity_route or case.cue:
        return None
    focus = focus_of(case)
    if not recall.asks(focus):
        return None
    if not case.is_dm and not any(a.kind == SELF for a in _heard(case, focus)):
        return None
    lines = [*case.log, *case.transcript]
    return recall.Recall(
        lambda: lines,
        SELF_NICK,
        DEFAULT_IGNORE_PREFIXES,
        ZoneInfo("UTC"),
        TODAY,
        before=focus[0]["sk"],
    )


def prompt(
    case: Case,
    persona: Persona,
    interest_seeds: tuple[str, ...] | None = None,
    stopped: bool = False,
) -> tuple[str, list[dict]]:
    if case.is_guard:
        cue = guard_cues().get(case.cue, guard.PROMPT)
        return guard.prompt(
            list(case.draft),
            list(case.people),
            list(case.transcript),
            SELF_NICK,
            cue,
            facts=case.facts,
        )
    if case.is_review:
        own = [e for e in case.transcript if e["self"]]
        return judge.prompt(
            case.property_name,
            list(case.transcript),
            SELF_NICK,
            own[-1]["sk"],
            ZoneInfo("UTC"),
        )
    if activity := case.activity_route:
        return activity.prompt(case, persona)
    if case.is_reflection:
        return prompts.prompt(
            list(case.people),
            [e for e in case.transcript if not e["self"]],
            TODAY.isoformat(),
            SELF_NICK,
        )
    focus = [] if case.cue in FOCUSLESS_CUES else focus_of(case)
    heard = _heard(case, focus)
    directed = case.is_dm or any(a.kind == SELF for a in heard)
    other = "" if directed or not heard or heard[-1].kind != "other" else heard[-1].nick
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
            here="" if case.is_dm else case.channel,
            channel=case.channel,
            is_dm=case.is_dm,
            self_nick=SELF_NICK,
            focus=focus,
            directed=directed,
            cue=CUES.get(case.cue),
            other=other,
            followup=directed and not case.is_dm and not any_names(focus, (SELF_NICK,)),
            channel_note=case.channel_note,
            room_note=case.room_note,
            recent_openers=case.recent_openers,
            interest_seeds=seeds,
            stopped=stopped,
            biography=case.biography,
            today=TODAY.isoformat(),
        )
    )
