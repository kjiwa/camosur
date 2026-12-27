"""Runs eval cases against a model through the production prompt and Converse path."""

import json
import time
from collections.abc import Callable
from dataclasses import replace
from typing import NamedTuple

from camosur.brain import LOG, appraise, budget, guard, llm, outbox
from camosur.brain.chat.opener import least_recent_interests
from camosur.brain.chat.recall import Recall
from camosur.brain.config import Route
from camosur.brain.evals import cases as case_module
from camosur.brain.evals.cases import Case
from camosur.brain.evals.checks import (
    Failure,
    check,
    check_guard,
    check_opener_variety,
    check_reflection,
    check_review,
)
from camosur.brain.evals.route import Answer
from camosur.brain.limits import screen
from camosur.brain.persona import Persona
from camosur.brain.reflect import job, model, revise, sincerity
from camosur.brain.review import judge
from camosur.brain.transport import display_name as nick_of
from camosur.brain.turn import tools


class ToolCall(NamedTuple):
    name: str
    ok: bool
    line: str


class Call(NamedTuple):
    case: str
    kind: str
    model: str
    text: str
    error: str
    input_tokens: int
    output_tokens: int
    usd: float
    seconds: float
    failures: tuple[Failure, ...]
    guard: str = ""
    dropped: int = 0
    tools: tuple[str, ...] = ()
    refused: int = 0


def route_for(
    model_id: str, prices: tuple[float, float], max_output_tokens: int
) -> Route:
    return Route(model_id, True, max_output_tokens, prices[0], prices[1])


def run_case(
    case: Case,
    route: Route,
    persona: Persona,
    converse: Callable = llm.converse,
    clock: Callable[[], float] = time.monotonic,
    guard_route: Route | None = None,
) -> Call:
    """`guard_route` runs the production guard on a banter reply and the sincerity check on new reflection notes."""
    temperature = _temperature(case)
    started = clock()
    try:
        if case.turns > 1:
            return _run_variety(
                case, route, persona, temperature, converse, clock, guard_route, started
            )
        stop = _stop_check(case, guard_route, converse)
        system, messages = case_module.prompt(
            case, persona, stopped=stop.verdict in HUSHING
        )
        answer = _answer(case, route, system, messages, temperature, converse)
        review = _review(case, answer, guard_route, converse)
    except Exception as error:  # noqa: BLE001 - any failure is a recorded result
        return _failed(case, route, _describe(error), clock() - started)
    failures, dropped = _scored(case, answer, review, stop.verdict)
    usage = [*answer.replies, *stop.replies, *review.replies]
    usd = sum(
        budget.cost(route, r.input_tokens, r.output_tokens) for r in answer.replies
    )
    usd += sum(
        budget.cost(guard_route, r.input_tokens, r.output_tokens)
        for r in (*stop.replies, *review.replies)
    )
    return Call(
        case.name,
        case.kind,
        route.model_id,
        answer.text,
        "",
        sum(r.input_tokens for r in usage),
        sum(r.output_tokens for r in usage),
        usd,
        clock() - started,
        tuple(failures),
        review.outcome,
        dropped,
        tuple(f"{c.name} {'ok' if c.ok else 'error'}: {c.line}" for c in answer.calls),
        sum(not c.ok for c in answer.calls),
    )


def _run_variety(
    case: Case,
    route: Route,
    persona: Persona,
    temperature: float,
    converse: Callable,
    clock: Callable[[], float],
    guard_route: Route | None,
    started: float,
) -> Call:
    history: list[dict] = [{"text": t} for t in case.recent_openers]
    texts: list[str] = []
    dropped_flags: list[bool] = []
    banter_replies: list[llm.Reply] = []
    guard_replies: list[llm.Reply] = []
    outcomes: list[str] = []
    for _ in range(case.turns):
        seeds = least_recent_interests(persona.interests, history)
        turn_case = replace(case, recent_openers=tuple(h["text"] for h in history))
        system, messages = case_module.prompt(turn_case, persona, interest_seeds=seeds)
        reply = converse(route, system, messages, temperature)
        review = _review(turn_case, Answer(reply.text, (reply,)), guard_route, converse)
        banter_replies.append(reply)
        guard_replies.extend(review.replies)
        texts.append(reply.text)
        dropped_flags.append(review.outcome in ("drop", "error"))
        if review.outcome:
            outcomes.append(review.outcome)
        history.append({"text": reply.text, "seeds": seeds})
    usage = [*banter_replies, *guard_replies]
    usd = sum(
        budget.cost(route, r.input_tokens, r.output_tokens) for r in banter_replies
    )
    if guard_route:
        usd += sum(
            budget.cost(guard_route, r.input_tokens, r.output_tokens)
            for r in guard_replies
        )
    failures = check_opener_variety(case, texts, dropped_flags)
    return Call(
        case.name,
        case.kind,
        route.model_id,
        "\n---\n".join(texts),
        "",
        sum(r.input_tokens for r in usage),
        sum(r.output_tokens for r in usage),
        usd,
        clock() - started,
        tuple(failures),
        ",".join(outcomes),
    )


def _answer(
    case: Case,
    route: Route,
    system: str,
    messages: list[dict],
    temperature: float,
    converse: Callable,
) -> Answer:
    if activity := case.activity_route:
        return activity.answer(case, route, system, messages, temperature, converse)
    if search := case_module.search_for(case):
        return _with_search(search, route, system, messages, temperature, converse)
    reply = converse(route, system, messages, temperature)
    memory = case_module.memory_prompt(case) if case.is_reflection else None
    if memory is None:
        return Answer(reply.text, (reply,))
    second = converse(route, *memory, temperature)
    return Answer(f"{reply.text}\n---\n{second.text}", (reply, second))


def _with_search(
    search: Recall,
    route: Route,
    system: str,
    messages: list[dict],
    temperature: float,
    converse: Callable,
) -> Answer:
    replies: list[llm.Reply] = []
    calls: list[ToolCall] = []

    def ask(turns: list) -> llm.Reply:
        reply = converse(route, system, turns, temperature, tools=search.tools.specs)
        replies.append(reply)
        return reply

    def run_one(use: llm.ToolUse) -> llm.ToolResult:
        result = search.tools.run(use)
        calls.append(ToolCall(use.name, result.ok, json.dumps(use.input)))
        return result

    asked = tools.loop(ask, messages, search.tools._replace(run=run_one))
    return Answer(asked.reply.text, tuple(replies), tuple(calls))


def run_all(
    cases: list[Case],
    route: Route,
    persona: Persona,
    runs: int,
    converse: Callable = llm.converse,
    clock: Callable[[], float] = time.monotonic,
    guard_route: Route | None = None,
) -> list[Call]:
    return [
        run_case(case, route, persona, converse, clock, guard_route)
        for case in cases
        for _ in range(runs)
    ]


HUSHING = ("stop", "putdown")


class Stop(NamedTuple):
    """The appraisal's verdict, None when it was not run, and the reply it took."""

    verdict: str | None
    replies: tuple[llm.Reply, ...] = ()


def _stop_check(case: Case, guard_route: Route | None, converse: Callable) -> Stop:
    line = case_module.stop_line(case)
    if guard_route is None or line is None:
        return Stop(None)
    system, messages = appraise.prompt(
        list(case.transcript), [line], nick_of(line["source"]), case_module.SELF_NICK
    )
    try:
        reply = converse(guard_route, system, messages, guard.TEMPERATURE)
    except Exception:  # noqa: BLE001 - a failed check leaves the reply as it was
        LOG.warning("eval_appraise result=error", exc_info=True)
        return Stop("error")
    return Stop(appraise.parse(reply.text) or "unclear", (reply,))


class Review(NamedTuple):
    outcome: str
    replies: tuple[llm.Reply, ...]
    revision: model.Revision | None = None
    memory: model.Memory | None = None


def _review(
    case: Case, answer: Answer, guard_route: Route | None, converse: Callable
) -> Review:
    if case.is_reflection:
        return _review_reflection(case, answer.replies, guard_route, converse)
    return _review_banter(case, answer.text, guard_route, converse)


def _review_banter(
    case: Case, text: str, guard_route: Route | None, converse: Callable
) -> Review:
    """The guard's outcome (keep, drop, error) on the lines that survive `screen`."""
    activity = case.activity_route
    limit = activity.max_lines if activity else outbox.MAX_LINES
    lines = [x.text for x in outbox.parse_reply(text, limit) if screen(x.text)]
    if guard_route is None or not case.speaks or not lines:
        return Review("", ())
    if activity:
        cue = activity.guard_cue
    elif case.cue == "farewell":
        cue = case_module.guard_cues()["farewell"]
    else:
        cue = guard.PROMPT
    system, messages = guard.prompt(
        lines,
        list(case.people),
        list(case.transcript),
        case_module.SELF_NICK,
        cue,
        facts=case.facts,
    )
    try:
        reply = converse(guard_route, system, messages, guard.TEMPERATURE)
    except Exception:  # noqa: BLE001 - a guard failure drops the reply
        LOG.warning("eval_guard result=error", exc_info=True)
        return Review("error", ())
    return Review("keep" if guard.verdict(reply.text) else "drop", (reply,))


def _review_reflection(
    case: Case,
    answers: tuple[llm.Reply, ...],
    guard_route: Route | None,
    converse: Callable,
) -> Review:
    """The notes and, when that call was made, the facts and moments, after the code
    rules and, with a guard route, the sincerity checks."""
    people = list(case.people)
    conversation = case_module.conversation_of(case)
    humans = [e for e in conversation if not e["self"]]
    own = [e["text"] for e in conversation if e["self"]]
    said = revise.said_by_nick(humans)
    revision = revise.revise(
        answers[0].text, people, case_module.TODAY, said, (case_module.SELF_NICK,)
    )
    memory = model.Memory()
    if len(answers) > 1:
        room_nicks = {nick_of(e["source"]) for e in humans}
        memory = revise.remember(
            answers[1].text, people, said, own, room_nicks, case.facts
        )
    replies: list[llm.Reply] = []
    if guard_route:

        def ask(system: str, messages: list[dict]) -> llm.Reply:
            reply = converse(guard_route, system, messages, guard.TEMPERATURE)
            replies.append(reply)
            return reply

        if revision:
            revision = sincerity.sincere_only(
                revision, people, humans, case_module.SELF_NICK, ask
            )
        if memory:
            memory = sincerity.sincere_facts(
                memory,
                case.facts,
                conversation,
                case_module.SELF_NICK,
                ask,
                here=case.channel,
            )
    return Review("", tuple(replies), revision, memory)


def _temperature(case: Case) -> float:
    if case.is_guard:
        return guard.TEMPERATURE
    if case.is_reflection:
        return job.TEMPERATURE
    if case.is_review:
        return judge.TEMPERATURE
    return llm.TEMPERATURE


def _scored(
    case: Case, answer: Answer, review: Review, appraised: str | None
) -> tuple[list[Failure], int]:
    """The failures, and how many notes the code rules dropped (reflection only)."""
    dropped = review.outcome in ("drop", "error")
    if case.is_guard:
        return check_guard(case, answer.text), 0
    if case.is_review:
        return check_review(case, answer.text), 0
    if case.is_reflection:
        revision = review.revision
        failures = check_reflection(case, revision, review.memory)
        return failures, revision.dropped if revision else 0
    if activity := case.activity_route:
        return activity.score(case, answer, dropped), 0
    failures = check(
        case, answer.text, dropped=dropped, appraised=appraised, calls=answer.calls
    )
    return failures, 0


def _failed(case: Case, route: Route, error: str, seconds: float) -> Call:
    return Call(
        case.name,
        case.kind,
        route.model_id,
        "",
        error,
        0,
        0,
        0.0,
        seconds,
        (Failure("error", error),),
    )


def _describe(error: Exception) -> str:
    if isinstance(error, llm.Busy) and error.__cause__:
        return _describe(error.__cause__)
    if isinstance(error, llm.Denied):
        return "AccessDenied"
    response = getattr(error, "response", None)
    if isinstance(response, dict) and (code := response.get("Error", {}).get("Code")):
        return str(code)
    if code := getattr(error, "provider_error_code", None):
        return str(code)
    if status := getattr(error, "status_code", None):
        return f"HTTP{status}"
    return type(error).__name__
