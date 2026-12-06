"""The game master's turn: a tool loop over Converse, then the shared reply pipeline."""

import re
from collections.abc import Callable, Sequence
from typing import NamedTuple

from brain import LOG, budget, guard, llm, outbox
from brain.limits import screen_reason
from brain.lines import HUMAN_KINDS, nicks_in, sk_of
from brain.store import LockBusy, Store
from brain.turn import reply as shared
from brain.turn import signoff
from brain.turn.marks import mark_answered
from brain.turn.people import build_people, resolve
from brain.turn.reply import Scene
from brain.turn.session import Heard, Session
from brain.turn.transcript import transcript_for
from brain.west_marches import (
    ACTIVITY,
    ROUTE,
    context,
    expedition,
    guide,
    post,
    rules,
    speaking_route,
    table,
    tools,
    town,
)
from brain.west_marches.expedition import Expedition
from brain.west_marches.store import campaign_store
from brain.west_marches.table import Table
from shared.events import SAY

MAX_ROUNDS = 3
LAST_CALL = "No more tools this turn. Answer the players now with what happened."
RESULT = "Result:"
BUSY_LINE = "The GM could not answer just now (the model is busy); send your action again in a minute."
DND_PREFIX = re.compile(r"^!dnd(?:\s+|$)", re.IGNORECASE)
NUMBER = re.compile(r"\d+")

Ask = Callable[[str, list], llm.Reply | None]


class Call(NamedTuple):
    name: str
    args: dict
    ok: bool
    line: str
    public: str


class Facts(NamedTuple):
    """What a story is checked against: the numbers it may state, the table talk, the
    line it answers and the nicks heard beyond the talk."""

    known: set[str]
    talk: list[dict]
    last: dict | None = None
    extra_nicks: frozenset[str] = frozenset()


class Played(NamedTuple):
    """`text` is the last reply's, empty when `stopped` for want of budget; `asked` counts
    the model calls made."""

    text: str
    table: Table
    calls: tuple[Call, ...]
    asked: int
    stopped: bool
    filtered: bool = False
    raw_text: str = ""


def play(board: Table, system: str, messages: list, ask: Ask) -> Played:
    """Up to `MAX_ROUNDS` rounds of tool calls, then a last call whose own tool calls are
    ignored. The table keeps what the tools did even when the budget stops the play."""
    calls: list[Call] = []
    for asked in range(1, MAX_ROUNDS + 2):
        reply = ask(system, messages)
        if reply is None:
            return Played("", board, tuple(calls), asked - 1, True)
        if reply.filtered:
            return Played(
                "",
                board,
                tuple(calls),
                asked,
                False,
                filtered=True,
                raw_text=reply.raw_text,
            )
        if not reply.tool_uses or asked > MAX_ROUNDS:
            return Played(
                reply.text,
                board,
                tuple(calls),
                asked,
                False,
                raw_text=reply.raw_text,
            )
        board, results = _run_tools(board, reply.tool_uses, calls)
        messages = [
            *messages,
            llm.Turn("assistant", reply.raw_text, reply.tool_uses),
            llm.Turn(
                "user",
                LAST_CALL if asked == MAX_ROUNDS else "",
                tool_results=tuple(results),
            ),
        ]
    raise AssertionError("the loop returns on its last round")


def _run_tools(
    board: Table, uses: Sequence[llm.ToolUse], calls: list[Call]
) -> tuple[Table, list[llm.ToolResult]]:
    results = []
    for use in uses:
        board, line, ok, public = tools.run(board, use.name, use.input)
        calls.append(Call(use.name, use.input, ok, line, public))
        results.append(llm.ToolResult(use.id, use.name, line, ok))
    return board, results


def _message_text(message: llm.Turn | dict) -> str:
    if isinstance(message, llm.Turn):
        return " ".join([message.text, *(r.text for r in message.tool_results)])
    content = message["content"]
    return content if isinstance(content, str) else ""


def known_numbers(
    system: str, messages: Sequence[llm.Turn | dict], calls: tuple[Call, ...]
) -> set[str]:
    """Every number the model was given: its prompt (text messages) and the tool results."""
    texts = [system, *(_message_text(m) for m in messages), *(c.line for c in calls)]
    return {n for text in texts for n in NUMBER.findall(text)}


def grounded(line: str, known: set[str]) -> bool:
    """False when the line states a number that nothing the model was given contains."""
    return all(n in known for n in NUMBER.findall(line))


def _auto_death_saves(board: Table) -> tuple[Table, list[Call]]:
    """Roll one death save in code for each dying speaking actor before the GM plays."""
    auto_calls: list[Call] = []
    for handle in sorted(board.actors):
        pc = board.pcs.get(handle)
        if pc is None or pc.status != rules.DYING or handle in board.death_saved:
            continue
        board, line, ok, public = tools.run(board, "death_save", {"pc": handle})
        auto_calls.append(Call("death_save", {"pc": handle}, ok, line, public))
    return board, auto_calls


def turn(session: Session, heard: list[Heard], step: int = 0) -> int:
    """Plays the active expedition's batch of party lines; a campaign with none is left.
    Returns the next outbox step after `step`."""
    if not heard:
        return step
    store = session.store
    gs = campaign_store(store)
    campaign = gs.campaign_at(session.pk)
    exp = active(store, campaign) if campaign else None
    if exp is None or speaking_route(session.app.config) is None:
        LOG.info("west_marches turn result=idle")
        return step
    at = table.load(
        store,
        campaign,
        exp,
        session.app.rng,
        session.now,
        frozenset(h.who.handle for h in heard),
    )
    board_for_play, auto_calls = _auto_death_saves(at)
    talk = _talk(session, exp, heard[-1].event)
    system, messages = context.build(
        session.app.persona,
        board_for_play,
        [h.event for h in heard],
        talk,
        session.nick,
        max_context_tokens=session.app.config.routes[ROUTE].max_context_tokens,
    )
    try:
        played = play(board_for_play, system, messages, _ask(session))
    except llm.Busy:
        return _busy(session, heard, step)
    if auto_calls:
        played = played._replace(calls=(*auto_calls, *played.calls))
    result = _settle(session, played)
    turn_result = "budget" if played.stopped else result
    spoken = result == "ok" and not played.stopped
    ledger = _ledger(played.calls) if spoken else []
    step = post.queue(session, session.target, ledger, step)
    mark_answered(session, sk_of(heard[-1].event))
    if played.stopped:
        _camp(session)
    story: list[outbox.Line] = []
    if spoken:
        facts = Facts(
            known_numbers(system, messages, played.calls),
            talk,
            heard[-1].event,
            frozenset(nicks_in(h.event for h in heard)),
        )
        story, turn_result = _story_lines(
            session, system, messages, played, facts, bool(ledger)
        )
        step = post.queue(session, session.target, story, step)
        if not played.table.ending:
            step = _close(session, campaign, heard[-1].who.handle, step)
    LOG.info(
        "west_marches turn rounds=%d tools=%d lines=%d result=%s",
        played.asked,
        len(played.calls),
        len(ledger) + len(story),
        turn_result,
    )
    return step


def _busy(session: Session, heard: list[Heard], step: int) -> int:
    """Nothing was saved, so the party is told to send the action again; the lines are
    answered, or the next tick would replay them as one stale batch."""
    LOG.info("west_marches turn result=busy")
    step = post.say(session, session.target, [BUSY_LINE], step)
    mark_answered(session, sk_of(heard[-1].event))
    return step


def _close(session: Session, campaign: str, handle: str, step: int) -> int:
    """The `Next:` line, written by code from the stored state; it never meets the model
    or the guard."""
    line = guide.next_step(session.store, campaign, handle)
    return post.say(session, session.target, [line], step)


def _camp(session: Session) -> None:
    """The once-a-day line that the table is closed for want of budget."""
    if session.store.claim_signoff(session.today):
        signoff.post_signoff(session, session.app.persona.camp)


def active(store: Store, campaign: str) -> Expedition | None:
    active = [
        e
        for e in campaign_store(store).expeditions(campaign).values()
        if e.status == expedition.ACTIVE
    ]
    return active[0] if active else None


def _ask(session: Session) -> Ask:
    def ask(system: str, messages: list[dict]) -> llm.Reply | None:
        if not session.store.renew_lock(session.pk, session.holder):
            raise LockBusy
        return budget.call(
            session.meter,
            session.app.config.routes[ROUTE],
            system,
            messages,
            llm.TEMPERATURE,
            tools=tools.SPECS,
        )

    return ask


def _settle(session: Session, played: Played) -> str:
    """Writes what the tools changed; "conflict" when the expedition could not be saved."""
    if not played.calls:
        return "ok"
    if not table.save(session.store, played.table):
        return "conflict"
    if played.table.ending:
        table.bring_home(
            session.store,
            played.table.campaign,
            played.table.expedition,
            session.now,
            author=session.nick,
        )
    return "ok"


def open_scene(session: Session, exp: Expedition, step: int = 0) -> int:
    """Narrates the opening scene right after an expedition starts; returns the next
    outbox step after `step`."""
    store = session.store
    gs = campaign_store(store)
    campaign = gs.campaign_at(session.pk)
    meta = gs.campaign(campaign) if campaign else {}
    if not campaign or speaking_route(session.app.config) is None:
        return step
    at = table.load(
        store,
        campaign,
        exp,
        session.app.rng,
        session.now,
        frozenset(exp.party),
    )
    town_name = meta.get("town", "town")
    rumors = town.rumors(meta["seed"], at.hexes) if "seed" in meta else []
    system, messages = context.build_opening(
        session.app.persona,
        at,
        town_name,
        rumors,
        max_context_tokens=session.app.config.routes[ROUTE].max_context_tokens,
        self_nick=session.nick,
    )
    try:
        reply = budget.call(
            session.meter,
            session.app.config.routes[ROUTE],
            system,
            messages,
            llm.TEMPERATURE,
        )
    except llm.Busy:
        LOG.info("west_marches opening result=busy")
        return _close(session, campaign, exp.leader, step)
    if reply is None:
        _camp(session)
        return step
    facts = Facts(known_numbers(system, messages, ()), _talk(session, exp, None))
    if reply.filtered:
        lines, outcome, reason = [], "filtered", shared.FILTER_REASON
    else:
        lines, outcome, reason = _narrate(
            session, reply.text, facts, context.OPENING_LINES
        )
    if not lines and outcome not in ("budget", "error"):
        redraft = _redraft_call(session, system, messages, reply.raw_text, reason)
        if redraft is not None and not redraft.filtered and redraft.text:
            lines, _, _ = _narrate(session, redraft.text, facts, context.OPENING_LINES)
    step = post.queue(session, session.target, lines, step)
    return _close(session, campaign, exp.leader, step)


def _talk(session: Session, exp: Expedition, last: dict | None) -> list[dict]:
    """The expedition's own lines: its game self lines and party `!dnd` lines, newest 30."""
    party = set(exp.party)
    events = []
    for e in transcript_for(session, last, chat_only=False):
        if e["kind"] not in HUMAN_KINDS:
            continue
        if e.get("self"):
            if e.get("activity") == ACTIVITY:
                events.append(e)
            continue
        text = e.get("text", "")
        if (
            "!" in e["source"]
            and DND_PREFIX.match(text.lstrip())
            and resolve(session, e["source"], account=e.get("account")).handle in party
        ):
            stripped = DND_PREFIX.sub("", text.lstrip(), count=1).strip()
            events.append({**e, "text": stripped})
    return events[-context.TALK_LINES :]


def _ledger(calls: tuple[Call, ...]) -> list[outbox.Line]:
    return [outbox.Line(SAY, f"{RESULT} {c.public}") for c in calls if c.ok]


def _story_lines(
    session: Session,
    system: str,
    messages: list,
    played: Played,
    facts: Facts,
    ledgered: bool,
) -> tuple[list[outbox.Line], str]:
    """The guarded story, or the unchanged-state line when there is neither a story nor a
    ledger."""
    story, outcome = _story(session, system, messages, played, facts)
    if story or outcome == "budget":
        return story, "ok"
    return ([] if ledgered else _unchanged(played.table)), "fallback"


def _story(
    session: Session,
    system: str,
    messages: list,
    played: Played,
    facts: Facts,
) -> tuple[list[outbox.Line], str]:
    if played.filtered:
        lines, outcome, reason = [], "filtered", shared.FILTER_REASON
    elif played.text:
        lines, outcome, reason = _narrate(session, played.text, facts)
    else:
        lines, outcome, reason = [], "empty", "empty reply"
    if not lines and outcome not in ("budget", "error"):
        redraft = _redraft_call(
            session, system, messages, played.raw_text, reason, played.calls
        )
        if redraft is not None and not redraft.filtered and redraft.text:
            lines, outcome, _ = _narrate(session, redraft.text, facts)
    return lines, outcome


def _redraft_call(
    session: Session,
    system: str,
    messages: list,
    raw_text: str,
    reason: str,
    calls: tuple[Call, ...] = (),
) -> llm.Reply | None:
    if not session.store.renew_lock(session.pk, session.holder):
        raise LockBusy
    retry_messages = shared._redraft_messages(
        _with_results(messages, calls), raw_text, reason
    )
    try:
        return budget.call(
            session.meter,
            session.app.config.routes[ROUTE],
            system,
            retry_messages,
            llm.TEMPERATURE,
        )
    except llm.Busy:
        return None


def _with_results(messages: list, calls: tuple[Call, ...]) -> list:
    """`messages` with the turn's successful result lines in the last user message, so
    a text-only redraft can state what the dice did."""
    lines = [c.line for c in calls if c.ok]
    if not lines:
        return messages
    *head, last = messages
    results = "Results this turn:\n" + "\n".join(f"- {line}" for line in lines)
    return [*head, {**last, "content": f"{last['content']}\n\n{results}"}]


def _unchanged(board: Table) -> list[outbox.Line]:
    q, r = board.expedition.hex
    return [
        outbox.Line(
            SAY,
            f"Party at {q},{r} ({board.expedition.goal}). Action noted; state unchanged.",
        )
    ]


def _narrate(
    session: Session, text: str, facts: Facts, limit: int = context.MAX_LINES
) -> tuple[list[outbox.Line], str, str]:
    known_nicks = nicks_in(facts.talk) | facts.extra_nicks | set(session.nicks)
    drafted = outbox.parse_reply(
        text,
        limit,
        nicks=known_nicks,
        self_nick=session.nick,
    )
    lines: list[outbox.Line] = []
    drop_reasons: list[str] = []
    for line in drafted:
        if reason := screen_reason(line.text):
            LOG.info("west_marches screen drop reason=%s", reason)
            drop_reasons.append(reason)
            continue
        if not grounded(line.text, facts.known):
            bad = [n for n in NUMBER.findall(line.text) if n not in facts.known]
            LOG.info("west_marches ground drop numbers=%s", ",".join(bad))
            drop_reasons.append("ungrounded numbers")
            continue
        lines.append(line)
    if not lines:
        reason = drop_reasons[0] if drop_reasons else "empty narration"
        return [], "empty", reason
    people = build_people(session, facts.talk)
    scene = Scene(session.target, facts.last, facts.talk, people)
    return shared.check_guard(session, lines, scene, guard.WEST_MARCHES)
