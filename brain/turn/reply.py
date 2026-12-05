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
    drafted = outbox.parse_reply(
        result.text,
        output.max_lines,
        output.narration,
        nicks=known_nicks,
        self_nick=session.nick,
    )
    screened = _screen_lines(drafted)
    if not screened:
        return []
    kept, outcome, reason = check_guard(session, screened, scene, output.cue)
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
    drafted = outbox.parse_reply(
        result.text,
        output.max_lines,
        output.narration,
        nicks=known_nicks,
        self_nick=session.nick,
    )
    screened = _screen_lines(drafted)
    return send(session, output, screened, scene)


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
