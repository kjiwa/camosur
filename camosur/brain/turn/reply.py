"""The reply pipeline every activity shares: model call, screen, guard, queue and mark."""

import uuid
from functools import partial
from typing import NamedTuple

from camosur.brain import LOG, budget, context, guard, llm, outbox
from camosur.brain.activity import Output
from camosur.brain.biography import Fact
from camosur.brain.limits import screen_reason
from camosur.brain.lines import names, nicks_in
from camosur.brain.store import LockBusy
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold
from camosur.brain.turn import signoff
from camosur.brain.turn.queue import queue
from camosur.brain.turn.session import Session
from camosur.brain.turn.tools import Tools, loop

FILTER_REASON = "provider filter: describe harm without gore"
REPEAT_REASON = "it repeats, word for word, a line you already said; say something new"
_REDRAFT_NOTE = (
    "Your previous draft was rejected ({reason}). "
    "Rewrite it now so it follows the rules while staying in character. "
    "Reply with only the revised lines: no preamble, no markup, no horizontal rules, "
    "no nick prefix."
)


class Scene(NamedTuple):
    """Where a reply goes and what the guard sees: the target, the line answered, the
    transcript, the people in it and, in chat, camosur's facts about itself."""

    target: str
    last: dict | None
    transcript: list[dict]
    people: list[context.Person]
    biography: tuple[list[Fact], list[Fact]] = ([], [])
    distant: tuple[str, ...] = ()


def _names_distant(line: outbox.Line, scene: Scene) -> str:
    """Why `line` is dropped: it names a distant person the reply is not answering."""
    answering = casefold(nick_of(scene.last["source"])) if scene.last else ""
    others = tuple(n for n in scene.distant if casefold(n) != answering)
    return "distant" if names(line.text, others) else ""


def _screen_lines(drafted: list[outbox.Line], scene: Scene) -> list[outbox.Line]:
    kept: list[outbox.Line] = []
    for line in drafted:
        if reason := screen_reason(line.text) or _names_distant(line, scene):
            LOG.info("screen drop reason=%s", reason)
        else:
            kept.append(line)
    return kept


def _draft(
    session: Session, output: Output, text: str, known_nicks: set[str], scene: Scene
) -> list[outbox.Line]:
    drafted = outbox.parse_reply(
        text,
        output.max_lines,
        output.narration,
        nicks=known_nicks,
        self_nick=session.nick,
    )
    return _screen_lines(drafted, scene)


def same_text(text: str) -> str:
    return " ".join(text.casefold().split())


def _unsaid(
    output: Output, lines: list[outbox.Line], scene: Scene
) -> list[outbox.Line]:
    """`lines` less the ones camosur already said in the lines the model was shown, when
    `output` is fresh."""
    if not output.fresh:
        return lines
    shown = scene.transcript[-context.MAX_EVENTS :]
    said = {same_text(e["text"]) for e in shown if e.get("self")}
    kept: list[outbox.Line] = []
    for line in lines:
        if same_text(line.text) in said:
            LOG.info("screen drop reason=repeat")
        else:
            kept.append(line)
    return kept


def redraft_messages(messages: list[dict], raw_text: str, reason: str) -> list[dict]:
    note = _REDRAFT_NOTE.format(reason=reason or "policy check")
    prior = raw_text.strip() or "(blocked)"
    return [
        *messages,
        {"role": "assistant", "content": prior},
        {"role": "user", "content": note},
    ]


def _call(
    session: Session,
    output: Output,
    system: str,
    messages: list,
    tools: Tools | None,
) -> llm.Reply | None:
    """One budgeted call; None, with the sign-off queued, when spending is hard."""
    if session.holder and not session.store.renew_lock(session.pk, session.holder):
        raise LockBusy
    result = budget.call(
        session.meter,
        session.app.config.routes[output.route],
        system,
        messages,
        llm.TEMPERATURE,
        tools=tools.specs if tools else None,
    )
    if result is None:
        signoff.queue_signoff(session)
    return result


def _draw(
    session: Session,
    output: Output,
    system: str,
    messages: list,
    tools: Tools | None,
) -> tuple[llm.Reply | None, list]:
    """The reply, and the messages that drew it, with any tool calls and their results."""
    ask = partial(_call, session, output, system, tools=tools)
    if tools is None:
        return ask(messages), messages
    return loop(ask, messages, tools)


def converse(
    session: Session,
    output: Output,
    system: str,
    messages: list[dict],
    scene: Scene,
    tools: Tools | None = None,
) -> list[outbox.Line] | None:
    """Queues the guarded lines the prompt draws, after any calls it makes to `tools`;
    None when no call could be made because spending is hard."""
    result, messages = _draw(session, output, system, messages, tools)
    if result is None:
        return None
    known_nicks = (
        nicks_in(scene.transcript) | {p.nick for p in scene.people} | set(session.nicks)
    )
    redraft = partial(
        _retry_converse, session, output, system, messages, scene, known_nicks, tools
    )
    if result.filtered:
        LOG.info("reply filtered route=%s", output.route)
        return redraft("", FILTER_REASON) if output.retry else []
    screened = _draft(session, output, result.text, known_nicks, scene)
    fresh = _unsaid(output, screened, scene)
    if not fresh:
        if screened and output.retry:
            return redraft(result.text, REPEAT_REASON)
        return []
    kept, outcome, reason = check_guard(session, fresh, scene, output.cue)
    if outcome == "drop" and output.retry:
        return redraft(result.text, reason)
    deliver(session, scene, kept, output)
    return kept


def _retry_converse(
    session: Session,
    output: Output,
    system: str,
    messages: list,
    scene: Scene,
    known_nicks: set[str],
    tools: Tools | None,
    prior_text: str,
    reason: str,
) -> list[outbox.Line] | None:
    # The tools stay declared: the messages may hold calls to them.
    retry_messages = redraft_messages(messages, prior_text, reason)
    result, _ = _draw(session, output, system, retry_messages, tools)
    if result is None:
        return None
    if result.filtered:
        LOG.info("reply retry filtered route=%s", output.route)
        return []
    screened = _draft(session, output, result.text, known_nicks, scene)
    return send(session, output, _unsaid(output, screened, scene), scene)


def send(
    session: Session, output: Output, lines: list[outbox.Line], scene: Scene
) -> list[outbox.Line]:
    """Guards the screened `lines` and queues the ones that stay."""
    lines = guarded(session, lines, scene, output.cue)
    deliver(session, scene, lines, output)
    return lines


def deliver(
    session: Session,
    scene: Scene,
    out: list[outbox.Line],
    output: Output,
) -> None:
    last = scene.last
    activity = output.activity or None
    reply_to = (
        nick_of(last["source"])
        if activity is None
        and last
        and not session.is_dm
        and last.get("source")
        and not last.get("self")
        else None
    )
    queue(
        session,
        scene.target,
        last["text"] if last else "",
        out,
        output.pace,
        activity,
        reply_to=reply_to,
        opener=output.opener,
    )


def check_guard(
    session: Session,
    lines: list[outbox.Line],
    scene: Scene,
    cue: str,
    route: str = guard.ROUTE,
) -> tuple[list[outbox.Line], str, str]:
    """Guards `lines` with `route`'s model, returning `(kept_lines, outcome, drop_reason)`.

    A budget stop also queues the sign-off, as the pre-guard budget stop does.
    """
    if not lines:
        return lines, "empty", ""
    app = session.app
    system, messages = guard.prompt(
        [x.text for x in lines],
        scene.people,
        scene.transcript,
        session.nick,
        cue,
        scene.last,
        [fact for kind in scene.biography for fact in kind],
    )
    reason = ""
    failure = ""
    try:
        outcome, reason = _guard_outcome(
            guard.ask(
                session.store,
                session.local,
                app.config,
                app.spend_today,
                system,
                messages,
                route,
            )
        )
    except Exception as error:  # noqa: BLE001 - any guard failure drops the reply
        outcome, failure = "error", type(error).__name__
    if reason:
        LOG.info("guard verdict=%s lines=%d reason=%s", outcome, len(lines), reason)
    else:
        LOG.info("guard verdict=%s lines=%d", outcome, len(lines))
    if failure:
        LOG.warning("guard_call result=error error=%s", failure)
    if outcome == "budget":
        signoff.queue_signoff(session)
    if outcome == "drop":
        store_drop(session, lines)
    return (lines if outcome == "keep" else []), outcome, reason


def guarded(
    session: Session,
    lines: list[outbox.Line],
    scene: Scene,
    cue: str,
    route: str = guard.ROUTE,
) -> list[outbox.Line]:
    """The lines to send: all of them on KEEP, none on DROP, an error or no budget."""
    kept, _, _ = check_guard(session, lines, scene, cue, route)
    return kept


def store_drop(session: Session, lines: list[outbox.Line]) -> None:
    """Keeping a dropped draft is best effort; a store failure must not lose the turn."""
    try:
        session.store.put_drop(uuid.uuid4().hex, [x.text for x in lines])
    except Exception:  # noqa: BLE001 - the draft is already discarded
        LOG.warning("drop_store result=error", exc_info=True)


def _guard_outcome(result: llm.Reply | None) -> tuple[str, str]:
    if result is None:
        return "budget", ""
    verdict = guard.parse_verdict(result.text)
    return ("keep", "") if verdict.keep else ("drop", verdict.reason)
