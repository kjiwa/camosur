"""The game master's turn: a tool loop over Converse, then the shared reply pipeline."""

import re
from collections.abc import Callable, Sequence
from typing import NamedTuple

from brain import LOG, budget, guard, llm, outbox
from brain.activity import Output
from brain.game import context as game_context
from brain.game import expedition, rules, table, tools, town
from brain.game.expedition import Expedition
from brain.game.store import game_store
from brain.game.table import Table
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
from shared.events import SAY

MAX_ROUNDS = 3
LAST_CALL = "No more tools this turn. Answer the players now with what happened."
OUTPUT = Output(
    "game",
    game_context.MAX_LINES,
    False,
    guard.GAME,
    outbox.GAME_PACE,
    activity="game",
    retry=True,
)
DND_PREFIX = re.compile(r"^!dnd(?:\s+|$)", re.IGNORECASE)
NUMBER = re.compile(r"\d+")

Ask = Callable[[str, list], llm.Reply | None]


class Call(NamedTuple):
    name: str
    args: dict
    ok: bool
    line: str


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
        board, line, ok = tools.run(board, use.name, use.input)
        calls.append(Call(use.name, use.input, ok, line))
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
        board, line, ok = tools.run(board, "death_save", {"pc": handle})
        auto_calls.append(Call("death_save", {"pc": handle}, ok, line))
    return board, auto_calls


def turn(session: Session, heard: list[Heard]) -> None:
    """Plays the active expedition's batch of party lines; a campaign with none is left."""
    if not heard:
        return
    store = session.store
    gs = game_store(store)
    campaign = gs.campaign_at(session.pk)
    exp = active(store, campaign) if campaign else None
    route = gs.campaign(campaign)["route"] if exp else ""
    if exp is None or route not in session.app.config.routes:
        LOG.info("game turn result=idle")
        return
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
    system, messages = game_context.build(
        session.app.persona,
        board_for_play,
        [h.event for h in heard],
        talk,
        session.nick,
        max_context_tokens=session.app.config.routes[route].max_context_tokens,
    )
    played = play(board_for_play, system, messages, _ask(session, route))
    if auto_calls:
        played = played._replace(calls=(*auto_calls, *played.calls))
    result = _settle(session, played)
    sent = 0
    turn_result = "budget" if played.stopped else result
    if result == "ok" and not played.stopped:
        extra_nicks = nicks_in(h.event for h in heard)
        known = known_numbers(system, messages, played.calls)
        lines, turn_result = _deliver_turn(
            session,
            route,
            system,
            messages,
            at,
            played,
            known,
            heard[-1].event,
            talk,
            extra_nicks,
        )
        sent = len(lines)
    if played.stopped:
        _camp(session)
    mark_answered(session, sk_of(heard[-1].event))
    LOG.info(
        "game turn rounds=%d tools=%d lines=%d result=%s",
        played.asked,
        len(played.calls),
        sent,
        turn_result,
    )


def _camp(session: Session) -> None:
    """The once-a-day line that the table is closed for want of budget."""
    if session.store.claim_signoff(session.today):
        signoff.post_signoff(session, session.app.persona.camp)


def active(store: Store, campaign: str) -> Expedition | None:
    active = [
        e
        for e in game_store(store).expeditions(campaign).values()
        if e.status == expedition.ACTIVE
    ]
    return active[0] if active else None


def _ask(session: Session, route: str) -> Ask:
    app = session.app

    def ask(system: str, messages: list[dict]) -> llm.Reply | None:
        if not session.store.renew_lock(session.pk, session.holder):
            raise LockBusy
        return budget.call(
            session.store,
            session.local,
            app.config.routes[route],
            app.config.budget,
            system,
            messages,
            llm.TEMPERATURE,
            app.spend_today,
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


def open_scene(session: Session, exp: Expedition) -> list[outbox.Line]:
    """Narrates the opening scene right after an expedition starts."""
    store = session.store
    gs = game_store(store)
    campaign = gs.campaign_at(session.pk)
    meta = gs.campaign(campaign) if campaign else {}
    route = meta.get("route", "")
    if not campaign or route not in session.app.config.routes:
        return []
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
    system, messages = game_context.build_opening(
        session.app.persona,
        at,
        town_name,
        rumors,
        max_context_tokens=session.app.config.routes[route].max_context_tokens,
        self_nick=session.nick,
    )
    reply = budget.call(
        store,
        session.local,
        session.app.config.routes[route],
        session.app.config.budget,
        system,
        messages,
        llm.TEMPERATURE,
        session.app.spend_today,
    )
    if reply is None:
        _camp(session)
        return []
    talk = _talk(session, exp, None)
    known = known_numbers(system, messages, ())
    if reply.filtered:
        lines, outcome, reason = [], "filtered", shared.FILTER_REASON
    else:
        lines, outcome, reason = _narrate(session, reply.text, known, None, talk)
    if not lines and outcome not in ("budget", "error"):
        redraft = _redraft_call(
            session, route, system, messages, reply.raw_text, reason
        )
        if redraft is not None and not redraft.filtered and redraft.text:
            lines, _, _ = _narrate(session, redraft.text, known, None, talk)
    if lines:
        scene = Scene(session.target, None, talk, build_people(session, talk))
        shared.deliver(session, scene, lines, OUTPUT.pace, OUTPUT.activity)
    return lines


def _talk(session: Session, exp: Expedition, last: dict | None) -> list[dict]:
    """The expedition's own lines: its game self lines and party `!dnd` lines, newest 30."""
    party = set(exp.party)
    events = []
    for e in transcript_for(session, last, chat_only=False):
        if e["kind"] not in HUMAN_KINDS:
            continue
        if e.get("self"):
            if e.get("activity") == "game":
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
    return events[-game_context.TALK_LINES :]


def _deliver_turn(
    session: Session,
    route: str,
    system: str,
    messages: list,
    at: Table,
    played: Played,
    known: set[str],
    last: dict,
    talk: list[dict],
    extra_nicks: set[str],
) -> tuple[list[outbox.Line], str]:
    if played.filtered:
        lines, outcome, reason = [], "filtered", shared.FILTER_REASON
    elif played.text:
        lines, outcome, reason = _narrate(
            session, played.text, known, last, talk, extra_nicks=extra_nicks
        )
    else:
        lines, outcome, reason = [], "empty", "empty reply"
    turn_result = "ok"
    if not lines and outcome not in ("budget", "error"):
        redraft = _redraft_call(
            session, route, system, messages, played.raw_text, reason
        )
        if redraft is not None and not redraft.filtered and redraft.text:
            lines, outcome, _ = _narrate(
                session, redraft.text, known, last, talk, extra_nicks=extra_nicks
            )
    if not lines and outcome != "budget":
        lines = _fallback_summary(at, played)
        turn_result = "fallback"
    status = _status_lines(at, played.table)
    out = [*lines, *status]
    if out:
        scene = Scene(session.target, last, talk, build_people(session, talk))
        shared.deliver(session, scene, out, OUTPUT.pace, OUTPUT.activity)
    return out, turn_result


def _redraft_call(
    session: Session,
    route: str,
    system: str,
    messages: list,
    raw_text: str,
    reason: str,
) -> llm.Reply | None:
    if not session.store.renew_lock(session.pk, session.holder):
        raise LockBusy
    retry_messages = shared._redraft_messages(messages, raw_text, reason)
    return budget.call(
        session.store,
        session.local,
        session.app.config.routes[route],
        session.app.config.budget,
        system,
        retry_messages,
        llm.TEMPERATURE,
        session.app.spend_today,
    )


def _fallback_summary(at: Table, played: Played) -> list[outbox.Line]:
    if played.table.ending:
        return [outbox.Line(SAY, "Expedition returned to town.")]
    q, r = played.table.expedition.hex
    ok_lines = [c.line for c in played.calls if c.ok]
    if ok_lines:
        body = "; ".join(ok_lines)
        if played.table.expedition.hex != at.expedition.hex:
            body = f"{body}; party at {q},{r}"
        return [outbox.Line(SAY, body[:350])]
    goal = played.table.expedition.goal
    return [
        outbox.Line(SAY, f"Party at {q},{r} ({goal}). Action noted; state unchanged.")
    ]


def _status_lines(before: Table, after: Table) -> list[outbox.Line]:
    lines: list[outbox.Line] = []
    for handle, pc in after.pcs.items():
        prev = before.pcs.get(handle)
        if prev is not None and (
            prev.hp,
            prev.hp_max,
            prev.status,
            prev.death_successes,
            prev.death_failures,
        ) == (
            pc.hp,
            pc.hp_max,
            pc.status,
            pc.death_successes,
            pc.death_failures,
        ):
            continue
        text = f"{pc.name} {pc.hp}/{pc.hp_max} hp"
        if pc.status == rules.DYING:
            s_word = "success" if pc.death_successes == 1 else "successes"
            f_word = "failure" if pc.death_failures == 1 else "failures"
            text += (
                f", dying: {pc.death_successes} {s_word}, {pc.death_failures} {f_word}"
            )
        elif pc.status != rules.ALIVE:
            text += f", {pc.status}"
        lines.append(outbox.Line(SAY, text))
    return lines


def _narrate(
    session: Session,
    text: str,
    known: set[str],
    last: dict | None,
    talk: list[dict],
    extra_nicks: set[str] = frozenset(),
) -> tuple[list[outbox.Line], str, str]:
    known_nicks = nicks_in(talk) | extra_nicks | set(session.nicks)
    drafted = outbox.parse_reply(
        text, OUTPUT.max_lines, OUTPUT.narration, nicks=known_nicks
    )
    lines: list[outbox.Line] = []
    drop_reasons: list[str] = []
    for line in drafted:
        if reason := screen_reason(line.text):
            LOG.info("game screen drop reason=%s", reason)
            drop_reasons.append(reason)
            continue
        if not grounded(line.text, known):
            bad = [n for n in NUMBER.findall(line.text) if n not in known]
            LOG.info("game ground drop numbers=%s", ",".join(bad))
            drop_reasons.append("ungrounded numbers")
            continue
        lines.append(line)
    if not lines:
        reason = drop_reasons[0] if drop_reasons else "empty narration"
        return [], "empty", reason
    scene = Scene(session.target, last, talk, build_people(session, talk))
    return shared.check_guard(session, lines, scene, OUTPUT.cue)
