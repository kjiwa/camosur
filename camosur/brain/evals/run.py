"""Runs eval cases against a model through the production prompt and Converse path."""

import time
from collections.abc import Callable
from dataclasses import replace
from typing import NamedTuple

from botocore.exceptions import ClientError

from camosur.brain import LOG, budget, guard, llm, outbox
from camosur.brain.chat.opener import least_recent_interests
from camosur.brain.config import Route
from camosur.brain.evals import cases as case_module
from camosur.brain.evals.cases import Case
from camosur.brain.evals.checks import (
    Failure,
    check,
    check_game,
    check_guard,
    check_opener_variety,
    check_reflection,
    check_review,
)
from camosur.brain.limits import screen
from camosur.brain.persona import Persona
from camosur.brain.reflect import job, model, revise, sincerity
from camosur.brain.review import judge
from camosur.brain.west_marches import context, gm, rounds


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
        system, messages = case_module.prompt(case, persona, stopped=bool(stop.verdict))
        answer = _answer(case, route, system, messages, temperature, converse)
        review = _review(case, answer.text, guard_route, converse)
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
        review = _review(turn_case, reply.text, guard_route, converse)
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


class Answer(NamedTuple):
    """The model's answer: its text, every model reply it took, and for a game turn the
    model's own tool calls and the numbers the narration may state."""

    text: str
    replies: tuple[llm.Reply, ...]
    calls: tuple[gm.Call, ...] = ()
    known: frozenset[str] = frozenset()


def _answer(
    case: Case,
    route: Route,
    system: str,
    messages: list[dict],
    temperature: float,
    converse: Callable,
) -> Answer:
    if not case.is_west_marches:
        reply = converse(route, system, messages, temperature)
        return Answer(reply.text, (reply,))
    return _game_answer(case, route, system, messages, temperature, converse)


def _game_answer(
    case: Case,
    route: Route,
    system: str,
    messages: list[dict],
    temperature: float,
    converse: Callable,
) -> Answer:
    """The GM's turn as production plays it; the round's end is code's, not the model's."""
    code = case_module.turn(case)
    free = case.offered == "all"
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


class Stop(NamedTuple):
    """The stop check's verdict, None when it was not run, and the reply it took."""

    verdict: bool | None
    replies: tuple[llm.Reply, ...] = ()


def _stop_check(case: Case, guard_route: Route | None, converse: Callable) -> Stop:
    line = case_module.stop_line(case)
    if guard_route is None or line is None:
        return Stop(None)
    system, messages = guard.stop_prompt(
        list(case.transcript), line, case_module.SELF_NICK
    )
    try:
        reply = converse(guard_route, system, messages, guard.TEMPERATURE)
    except Exception:  # noqa: BLE001 - a failed check leaves the reply as it was
        LOG.warning("eval_stop result=error", exc_info=True)
        return Stop(False)
    return Stop(guard.told(reply.text), (reply,))


class Review(NamedTuple):
    outcome: str
    replies: tuple[llm.Reply, ...]
    revision: model.Revision | None = None


def _review(
    case: Case, text: str, guard_route: Route | None, converse: Callable
) -> Review:
    if case.is_reflection:
        return _review_reflection(case, text, guard_route, converse)
    return _review_banter(case, text, guard_route, converse)


def _review_banter(
    case: Case, text: str, guard_route: Route | None, converse: Callable
) -> Review:
    """The guard's outcome (keep, drop, error) on the lines that survive `screen`."""
    limit = context.MAX_LINES if case.is_west_marches else outbox.MAX_LINES
    lines = [x.text for x in outbox.parse_reply(text, limit) if screen(x.text)]
    if guard_route is None or not case.speaks or not lines:
        return Review("", ())
    if case.is_west_marches:
        cue = case_module.GUARD_CUES["west_marches"]
    elif case.cue == "farewell":
        cue = case_module.GUARD_CUES["farewell"]
    else:
        cue = guard.PROMPT
    system, messages = guard.prompt(
        lines, list(case.people), list(case.transcript), case_module.SELF_NICK, cue
    )
    try:
        reply = converse(guard_route, system, messages, guard.TEMPERATURE)
    except Exception:  # noqa: BLE001 - a guard failure drops the reply
        LOG.warning("eval_guard result=error", exc_info=True)
        return Review("error", ())
    return Review("keep" if guard.verdict(reply.text) else "drop", (reply,))


def _review_reflection(
    case: Case, text: str, guard_route: Route | None, converse: Callable
) -> Review:
    """The revision after the code rules and, with a guard route, the sincerity check."""
    people = list(case.people)
    transcript = list(case.transcript)
    revision = revise.revise(
        text, people, case_module.TODAY, revise.said_by_nick(transcript)
    )
    replies: list[llm.Reply] = []
    if revision and guard_route:

        def ask(system: str, messages: list[dict]) -> llm.Reply:
            reply = converse(guard_route, system, messages, guard.TEMPERATURE)
            replies.append(reply)
            return reply

        revision = sincerity.sincere_only(
            revision, people, transcript, case_module.SELF_NICK, ask
        )
    return Review("", tuple(replies), revision)


def _temperature(case: Case) -> float:
    if case.is_guard:
        return guard.TEMPERATURE
    if case.is_reflection:
        return job.TEMPERATURE
    if case.is_review:
        return judge.TEMPERATURE
    return llm.TEMPERATURE


def _scored(
    case: Case, answer: Answer, review: Review, stopped: bool | None
) -> tuple[list[Failure], int]:
    """The failures, and how many notes the code rules dropped (reflection only)."""
    dropped = review.outcome in ("drop", "error")
    if case.is_guard:
        return check_guard(case, answer.text), 0
    if case.is_review:
        return check_review(case, answer.text), 0
    if case.is_reflection:
        revision = review.revision
        return check_reflection(case, revision), revision.dropped if revision else 0
    if case.is_west_marches:
        known = set(answer.known)
        return check_game(case, answer.text, answer.calls, known, dropped), 0
    return check(case, answer.text, dropped=dropped, stopped=stopped), 0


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
    if isinstance(error, llm.Denied):
        return "AccessDenied"
    if isinstance(error, ClientError):
        return error.response["Error"]["Code"]
    if code := getattr(error, "provider_error_code", None):
        return str(code)
    if status := getattr(error, "status_code", None):
        return f"HTTP{status}"
    return type(error).__name__
