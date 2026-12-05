"""The reply pipeline every activity shares: model call, screen, guard, queue and mark."""

import uuid
from typing import NamedTuple

from brain import LOG, budget, context, guard, llm, outbox
from brain.activity import Output
from brain.limits import screen_reason
from brain.lines import nicks_in
from brain.transport import display_name as nick_of
from brain.turn import signoff
from brain.turn.queue import queue
from brain.turn.session import Session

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
    transcript and the people in it."""

    target: str
    last: dict | None
    transcript: list[dict]
    people: list[context.Person]


def _screen_lines(drafted: list[outbox.Line]) -> list[outbox.Line]:
    kept: list[outbox.Line] = []
    for line in drafted:
        if reason := screen_reason(line.text):
            LOG.info("screen drop reason=%s", reason)
        else:
            kept.append(line)
    return kept


def _draft(
    session: Session, output: Output, text: str, known_nicks: set[str]
) -> list[outbox.Line]:
    drafted = outbox.parse_reply(
        text,
        output.max_lines,
        output.narration,
        nicks=known_nicks,
        self_nick=session.nick,
    )
    return _screen_lines(drafted)


def _same_text(text: str) -> str:
    return " ".join(text.casefold().split())


def _unsaid(
    output: Output, lines: list[outbox.Line], scene: Scene
) -> list[outbox.Line]:
    """`lines` less the ones camosur already said in the lines the model was shown, when
    `output` is fresh."""
    if not output.fresh:
        return lines
    shown = scene.transcript[-context.MAX_EVENTS :]
    said = {_same_text(e["text"]) for e in shown if e.get("self")}
    kept: list[outbox.Line] = []
    for line in lines:
        if _same_text(line.text) in said:
            LOG.info("screen drop reason=repeat")
        else:
            kept.append(line)
    return kept


def _redraft_messages(messages: list[dict], raw_text: str, reason: str) -> list[dict]:
    note = _REDRAFT_NOTE.format(reason=reason or "policy check")
    prior = raw_text.strip() or "(blocked)"
    return [
        *messages,
        {"role": "assistant", "content": prior},
        {"role": "user", "content": note},
    ]


def converse(
    session: Session,
    output: Output,
    system: str,
    messages: list[dict],
    scene: Scene,
) -> list[outbox.Line] | None:
    """Queues the guarded lines the prompt draws; None when no call could be made
    because spending is hard."""
    app = session.app
    result = budget.call(
        session.store,
        session.local,
        app.config.routes[output.route],
        app.config.budget,
        system,
        messages,
        llm.TEMPERATURE,
        app.spend_today,
    )
    if result is None:
        signoff.queue_signoff(session)
        return None
    known_nicks = (
        nicks_in(scene.transcript) | {p.nick for p in scene.people} | set(session.nicks)
    )
    if result.filtered:
        LOG.info("reply filtered route=%s", output.route)
        if not output.retry:
            return []
        return _retry_converse(
            session, output, system, messages, scene, known_nicks, "", FILTER_REASON
        )
    screened = _draft(session, output, result.text, known_nicks)
    fresh = _unsaid(output, screened, scene)
    if not fresh:
        if screened and output.retry:
            return _retry_converse(
                session,
                output,
                system,
                messages,
                scene,
                known_nicks,
                result.text,
                REPEAT_REASON,
            )
        return []
    kept, outcome, reason = check_guard(session, fresh, scene, output.cue)
    if outcome == "drop" and output.retry:
        return _retry_converse(
            session, output, system, messages, scene, known_nicks, result.text, reason
        )
    deliver(session, scene, kept, output.pace, output.activity or None)
    return kept


def _retry_converse(
    session: Session,
    output: Output,
    system: str,
    messages: list[dict],
    scene: Scene,
    known_nicks: set[str],
    prior_text: str,
    reason: str,
) -> list[outbox.Line] | None:
    app = session.app
    retry_messages = _redraft_messages(messages, prior_text, reason)
    result = budget.call(
        session.store,
        session.local,
        app.config.routes[output.route],
        app.config.budget,
        system,
        retry_messages,
        llm.TEMPERATURE,
        app.spend_today,
    )
    if result is None:
        signoff.queue_signoff(session)
        return None
    if result.filtered:
        LOG.info("reply retry filtered route=%s", output.route)
        return []
    screened = _draft(session, output, result.text, known_nicks)
    return send(session, output, _unsaid(output, screened, scene), scene)


def send(
    session: Session, output: Output, lines: list[outbox.Line], scene: Scene
) -> list[outbox.Line]:
    """Guards the screened `lines` and queues the ones that stay."""
    lines = guarded(session, lines, scene, output.cue)
    deliver(session, scene, lines, output.pace, output.activity or None)
    return lines


def deliver(
    session: Session,
    scene: Scene,
    out: list[outbox.Line],
    pace: outbox.Pace,
    activity: str | None = None,
) -> None:
    last = scene.last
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
        pace,
        activity,
        reply_to=reply_to,
    )


def check_guard(
    session: Session, lines: list[outbox.Line], scene: Scene, cue: str
) -> tuple[list[outbox.Line], str, str]:
    """Guards `lines`, returning `(kept_lines, outcome, drop_reason)`.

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
    )
    reason = ""
    try:
        outcome, reason = _guard_outcome(
            guard.ask(
                session.store,
                session.local,
                app.config,
                app.spend_today,
                system,
                messages,
            )
        )
    except Exception:  # noqa: BLE001 - any guard failure drops the reply
        outcome = "error"
    if reason:
        LOG.info("guard verdict=%s lines=%d reason=%s", outcome, len(lines), reason)
    else:
        LOG.info("guard verdict=%s lines=%d", outcome, len(lines))
    if outcome == "budget":
        signoff.queue_signoff(session)
    if outcome == "drop":
        store_drop(session, lines)
    return (lines if outcome == "keep" else []), outcome, reason


def guarded(
    session: Session, lines: list[outbox.Line], scene: Scene, cue: str
) -> list[outbox.Line]:
    """The lines to send: all of them on KEEP, none on DROP, an error or no budget."""
    kept, _, _ = check_guard(session, lines, scene, cue)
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
