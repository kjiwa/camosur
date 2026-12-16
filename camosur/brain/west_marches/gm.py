"""The game master's turn: code plays the commands, then a tool loop over Converse
plays the free text and tells the story, which goes through the shared reply pipeline.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from types import MappingProxyType
from typing import NamedTuple

from margrave import actions, expedition, hexmap, intent, rounds, table, town
from margrave.actions import Call
from margrave.characters import ALIVE
from margrave.expedition import Expedition
from margrave.table import Table

from camosur.brain import LOG, budget, guard, llm, outbox
from camosur.brain.commands.registry import CommandError
from camosur.brain.limits import screen_reason
from camosur.brain.lines import HUMAN_KINDS, nicks_in, sk_of
from camosur.brain.store import LockBusy, Store
from camosur.brain.transport import display_name as nick_of
from camosur.brain.turn import reply as shared
from camosur.brain.turn import signoff
from camosur.brain.turn.marks import mark_answered
from camosur.brain.turn.people import build_people, resolve
from camosur.brain.turn.reply import Scene
from camosur.brain.turn.session import Heard, Session
from camosur.brain.turn.transcript import transcript_for
from camosur.brain.west_marches import (
    ACTIVITY,
    ROUTE,
    context,
    guide,
    log_failure,
    paused_lines,
    post,
    speaking_route,
    typed,
)
from camosur.brain.west_marches.commands import DND_PREFIX, TEXT
from camosur.brain.west_marches.store import campaign_store
from camosur.shared.events import SAY

MAX_ROUNDS = 3

GUARD_CUE = f"""\
{guard.HEADER} The drafted reply is the game master narrating a West Marches game in the channel. Real-life rules below apply to real people only, never to fictional characters or monsters.

DROP the reply if any line:
{guard.REAL_LIFE}
{guard.INSULT}
{guard.ROAST}

KEEP everything else: narration of the fiction, including danger, wounds, death, monsters and a character's bad luck, a grim joke about a character after a bad roll, rulings and table talk. Harm to a character in the story is not harm to a person."""

LAST_CALL = "No more tools this turn. Answer the players now with what happened."
ROUND_ENDS = (
    "The round ends and code rolled:\n{}\nNo more tools. Tell the whole turn again, "
    "these included."
)
CODE_ROLLED = frozenset({"death_save", "foe_attack"})
RESULT = "Result:"
# The lines code writes. A model shown them copies them in place of the story.
BY_CODE = re.compile(r"[\W\d_]*(?:result|next)[*_]*:", re.IGNORECASE)
BUSY_LINE = "The GM could not answer just now (the model is busy); send your action again in a minute."
UNPLAYED = "{}: the expedition ended first, so that was not played."
NUMBER = re.compile(r"\d+")
PLACE = re.compile(r"(?<![\d,])(?!\d{1,3},\d{3}(?!\d))(-?\d+),(-?\d+)(?![\d,])")

Ask = Callable[[str, list], llm.Reply | None]
Close = Callable[[Table], tuple[Table, list[Call]]]
Run = Callable[[Table, str, dict], tuple[Table, list[Call]]]


class Facts(NamedTuple):
    """What a story is checked against: the numbers it may state, the table talk, the
    line it answers, the nicks heard beyond the talk and the words that stand for a
    party member's name."""

    known: set[str]
    talk: list[dict]
    last: dict | None = None
    extra_nicks: frozenset[str] = frozenset()
    places: frozenset[tuple[int, int]] = frozenset()
    epithets: Mapping[str, str] = MappingProxyType({})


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


def _call(board: Table, name: str, args: dict) -> tuple[Table, list[Call]]:
    board, made = actions.call(board, name, args)
    return board, [made]


def play(
    board: Table,
    system: str,
    messages: list,
    ask: Ask,
    close: Close | None = None,
    narrate: bool = False,
    run: Run = _call,
) -> Played:
    """The GM's tool loop; `narrate` asks once and runs no tools. `run` plays one of the
    model's calls, which it lists last. `close` then ends the speakers' turn, and a round
    that closes with attacks is told again."""
    limit = 0 if narrate else MAX_ROUNDS
    played, messages = _tool_loop(board, system, messages, ask, limit, run)
    if close is None or (played.stopped and not played.calls):
        return played
    board, ended = close(played.table)
    played = played._replace(table=board, calls=(*played.calls, *ended))
    if played.stopped or played.filtered or not results(ended):
        return played
    return _tell_round(played, system, messages, ended, ask)


def _tool_loop(
    board: Table, system: str, messages: list, ask: Ask, limit: int, run: Run
) -> tuple[Played, list]:
    """Up to `limit` rounds of tool calls, then a last call whose own tool calls are
    ignored, and the messages that led to it. The table keeps what the tools did even
    when the budget stops the play."""
    calls: list[Call] = []
    for asked in range(1, limit + 2):
        reply = ask(system, messages)
        if reply is None:
            return Played("", board, tuple(calls), asked - 1, True), messages
        if reply.filtered or not reply.tool_uses or asked > limit:
            played = Played(
                "" if reply.filtered else reply.text,
                board,
                tuple(calls),
                asked,
                False,
                filtered=reply.filtered,
                raw_text=reply.raw_text,
            )
            return played, messages
        board, answers = _run_tools(board, reply.tool_uses, calls, run)
        messages = [
            *messages,
            llm.Turn("assistant", reply.raw_text, reply.tool_uses),
            llm.Turn(
                "user",
                LAST_CALL if asked == limit else "",
                tool_results=tuple(answers),
            ),
        ]
    raise AssertionError("the loop returns on its last round")


def _tell_round(
    played: Played, system: str, messages: list, ended: list[Call], ask: Ask
) -> Played:
    """The story told again with the round's end in it, or the first one when the model
    cannot be asked or says nothing."""
    rolled = "\n".join(f"- {c.line}" for c in ended if c.ok)
    messages = [
        *messages,
        llm.Turn("assistant", played.raw_text.strip() or outbox.SILENCE),
        llm.Turn("user", ROUND_ENDS.format(rolled)),
    ]
    try:
        reply = ask(system, messages)
    except llm.Busy:
        return played
    if reply is None:
        return played
    played = played._replace(asked=played.asked + 1)
    if reply.filtered or not outbox.parse_reply(reply.text, drop=BY_CODE):
        return played
    return played._replace(text=reply.text, raw_text=reply.raw_text)


def _run_tools(
    board: Table, uses: Sequence[llm.ToolUse], calls: list[Call], run: Run
) -> tuple[Table, list[llm.ToolResult]]:
    results = []
    for use in uses:
        board, made = run(board, use.name, use.input)
        calls.extend(made)
        line = "\n".join(c.line for c in made)
        ok = any(c.ok for c in made)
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


def placed(line: str, allowed: frozenset[tuple[int, int]]) -> bool:
    """False when the line states a hex coordinate pair outside `allowed`."""
    return all((int(q), int(r)) in allowed for q, r in PLACE.findall(line))


def _places(*boards: Table) -> frozenset[tuple[int, int]]:
    """The hexes a story may name: where each board has the party, its target and town."""
    found = {hexmap.TOWN_HEX}
    for board in boards:
        found.add(board.expedition.hex)
        if board.expedition.target is not None:
            found.add(board.expedition.target)
    return frozenset(found)


def _epithets(*boards: Table) -> dict[str, str]:
    """The class words that mean one party member and no foe, with its name. A race is
    left alone: the GM is not told it, so a race word is about someone or something else."""
    held: dict[str, dict[str, str]] = {}
    foes: set[str] = set()
    for board in boards:
        for key, pc in board.pcs.items():
            held.setdefault(pc.class_.lower(), {})[key] = pc.name
        for foe in board.expedition.foes:
            foes.update(foe["name"].lower().split())
    return {
        word: next(iter(names.values()))
        for word, names in held.items()
        if len(names) == 1 and word not in foes
    }


# What may follow a class word used as a noun: the end, punctuation, a verb or a
# preposition. "the wizard tower" matches none of these.
AS_A_NOUN = (
    r"(?=$|[^\w\s-]|\s+(?:\w+(?:s|ed)|and|at|from|in|into|on|over|to|under|with)\b)"
)


def named(line: str, epithets: Mapping[str, str]) -> str:
    """The line with each "the <epithet>" replaced by the member's name, or dropped
    where that name already precedes it."""
    if not epithets:
        return line
    names = "|".join(map(re.escape, epithets.values()))
    for word, name in epithets.items():
        line = re.sub(
            rf"(?:\b(?P<before>{names}) )?\bthe {word}\b{AS_A_NOUN}",
            partial(_by_name, name=name),
            line,
            flags=re.IGNORECASE,
        )
    return line


def _by_name(found: re.Match, name: str) -> str:
    before = found["before"]
    if before is None:
        return name
    return before if before.lower() == name.lower() else found[0]


class ByCode(NamedTuple):
    """What code made of a batch of lines: the table it left, its tool calls, why lines
    were refused, the free text left for the GM and the lines the GM reads."""

    table: Table
    calls: tuple[Call, ...] = ()
    refused: tuple[str, ...] = ()
    free: tuple[Heard, ...] = ()
    shown: tuple[Heard, ...] = ()

    @property
    def speakers(self) -> frozenset[str]:
        """Who typed the free text."""
        return frozenset(h.who.handle for h in self.free)


def _travel(board: Table, handle: str, text: str) -> rounds.Act | None:
    pc = board.pcs.get(handle)
    if pc is None or pc.status != ALIVE:
        return None
    order = intent.move_intent(text, board.expedition.hex)
    return None if order is None else typed.travel(order)


def _act(board: Table, line: Heard, offline: bool) -> rounds.Act | None:
    """The act code plays for the line, None for free text. `WordsError` refuses it:
    a command whose words do not fit is the GM's to read, and offline there is none."""
    handle = line.who.handle
    text = DND_PREFIX.sub("", line.event.get("text", "").strip(), count=1)
    try:
        return typed.parse(board, handle, text)
    except CommandError:
        return _travel(board, handle, text)
    except typed.WordsError:
        act = _travel(board, handle, text)
        if act is None and offline:
            raise
        return act


def _by_code(board: Table, heard: list[Heard], offline: bool) -> ByCode:
    """Plays each command and travel order as its sender's turn, in order."""
    calls: list[Call] = []
    refused: list[str] = []
    free: list[Heard] = []
    shown: list[Heard] = []
    for line in heard:
        try:
            act = _act(board, line, offline)
        except typed.WordsError as error:
            refused.append(str(error))
            continue
        if act is None:
            free.append(line)
            shown.append(line)
            continue
        board, made = rounds.take_turn(board, line.who.handle, act)
        calls += made
        refused += refusals(made)
        if results(made):
            shown.append(line)
    return ByCode(board, tuple(calls), tuple(refused), tuple(free), tuple(shown))


def _resolve(board: Table, heard: list[Heard], offline: bool) -> ByCode:
    """Everything code rolls before the GM plays: the commands, then what the round
    owes the free text. Free text of a party now home is answered unplayed."""
    code = _by_code(board, heard, offline)
    if code.table.ending:
        return _unplayed(code)
    if not code.free:
        return code
    begin = rounds.pass_by if offline else rounds.begin_free
    board, made = begin(code.table, code.speakers)
    return code._replace(table=board, calls=(*code.calls, *made))


def _unplayed(code: ByCode) -> ByCode:
    notes = dict.fromkeys(
        UNPLAYED.format(nick_of(h.event["source"])) for h in code.free
    )
    shown = tuple(h for h in code.shown if h not in code.free)
    return code._replace(refused=(*code.refused, *notes), free=(), shown=shown)


def turn(session: Session, heard: list[Heard], step: int = 0) -> int:
    """Plays the active expedition's batch of party lines; a campaign with none is left.
    Returns the next outbox step after `step`."""
    if not heard:
        return step
    store = session.store
    gs = campaign_store(store)
    campaign = gs.campaign_at(session.pk)
    exp = active(store, campaign) if campaign else None
    if campaign is None or exp is None or speaking_route(session.app.config) is None:
        LOG.info("west_marches turn result=idle")
        return step
    at = table.load(
        gs,
        campaign,
        exp,
        session.app.rng,
        session.now,
        frozenset(h.who.handle for h in heard),
        policy=TEXT,
        on_failure=log_failure,
    )
    offline = session.app.config.offline
    code = _resolve(at, heard, offline)
    if results(code.calls):
        code = code._replace(table=table.stamp(code.table))
    talk = [] if offline else _talk(session, exp, heard[-1].event)
    if _settle(session, Played("", code.table, code.calls, 0, False)) != "ok":
        mark_answered(session, sk_of(heard[-1].event))
        LOG.info("west_marches turn result=conflict")
        return step
    ledger = _ledger(code.calls)
    step = post.queue(session, session.target, ledger, step)
    if ledger:
        # What is saved and posted must not be replayed if the story is never told.
        mark_answered(session, sk_of(heard[-1].event))
    if offline or not (ledger or code.free):
        return _answer_by_code(session, code, heard, step)
    return _answer_by_gm(session, at, code, talk, heard, step)


def _answer_by_code(
    session: Session, code: ByCode, heard: list[Heard], step: int
) -> int:
    """Closes a turn no model plays: the refusals, a word to anyone whose free text
    code cannot play, and the `Next:` line."""
    offline = session.app.config.offline
    saved = {c.args["pc"] for c in code.calls if c.name == "death_save" and c.ok}
    unplayed = any(h.who.handle not in saved for h in code.free)
    notes = [*code.refused, *([guide.OFFLINE_NOTE] if unplayed else [])]
    step = post.say(session, session.target, notes, step)
    mark_answered(session, sk_of(heard[-1].event))
    LOG.info(
        "west_marches turn rounds=0 tools=%d lines=%d result=%s",
        len(code.calls),
        len(results(code.calls)),
        "offline" if offline else "refused",
    )
    return _close(session, code.table, heard[-1].who.handle, step)


def _answer_by_gm(
    session: Session,
    before: Table,
    code: ByCode,
    talk: list[dict],
    heard: list[Heard],
    step: int,
) -> int:
    """The GM plays the free text, when there is some, and tells the turn's story. Once
    code has brought the party home there is nothing left to play or save."""
    system, messages = context.build(
        session.app.persona,
        code.table,
        [h.event for h in code.shown],
        talk,
        session.nick,
        max_context_tokens=session.app.config.routes[ROUTE].max_context_tokens,
        done=[c.line for c in code.calls if c.ok],
        playing=bool(code.free),
    )
    home = code.table.ending
    playing = bool(code.free)
    close, run = None, _call
    if playing:
        close = partial(rounds.end_free, speakers=code.speakers)
        run = partial(rounds.free_call, speakers=code.speakers)
    ask = _ask(session, specs_for(code.calls, playing))
    try:
        played = play(
            code.table, system, messages, ask, close, narrate=not playing, run=run
        )
    except llm.Busy:
        return _busy(session, code, heard, step)
    if results(played.calls):
        played = played._replace(table=table.stamp(played.table))
    result = "ok" if home else _settle(session, played)
    ledger = _ledger(played.calls) if result == "ok" else []
    step = post.queue(session, session.target, ledger, step)
    mark_answered(session, sk_of(heard[-1].event))
    story: list[outbox.Line] = []
    if result == "ok":
        step = post.say(session, session.target, list(code.refused), step)
        if played.stopped:
            _pause(session)
            result = "budget"
        else:
            facts = Facts(
                known_numbers(system, messages, (*code.calls, *played.calls)),
                talk,
                heard[-1].event,
                frozenset(nicks_in(h.event for h in heard)),
                _places(before, played.table),
                _epithets(before, played.table),
            )
            ledgered = bool(ledger or results(code.calls))
            story, result = _story_lines(
                session, system, messages, played, facts, ledgered, bool(code.free)
            )
            step = post.queue(session, session.target, story, step)
        step = _close(session, played.table, heard[-1].who.handle, step)
    LOG.info(
        "west_marches turn rounds=%d tools=%d lines=%d result=%s",
        played.asked,
        len(code.calls) + len(played.calls),
        len(results(code.calls)) + len(ledger) + len(story),
        result,
    )
    return step


def _busy(session: Session, code: ByCode, heard: list[Heard], step: int) -> int:
    """What code did stands. The party is told to send unplayed free text again; the
    lines are answered, or the next tick would replay them as one stale batch."""
    LOG.info("west_marches turn result=busy")
    unplayed = [BUSY_LINE] if code.free else []
    step = post.say(session, session.target, [*code.refused, *unplayed], step)
    mark_answered(session, sk_of(heard[-1].event))
    return _close(session, code.table, heard[-1].who.handle, step)


def _close(session: Session, board: Table, handle: str, step: int) -> int:
    """The `Next:` line or the homecoming summary, written by code from the stored state;
    it never meets the model or the guard."""
    line = guide.after_turn(session.store, board, handle, session.app.config.offline)
    return post.say(session, session.target, [line], step)


def _pause(session: Session) -> None:
    """The once-a-day line that the table is closed for want of budget."""
    if session.store.claim_signoff(session.today):
        signoff.post_signoff(session, paused_lines(session.app.persona))


def active(store: Store, campaign: str) -> Expedition | None:
    active = [
        e
        for e in campaign_store(store).expeditions(campaign).values()
        if e.status == expedition.ACTIVE
    ]
    return active[0] if active else None


def specs_for(calls: tuple[Call, ...], free: bool) -> list[llm.ToolSpec]:
    """None for a turn code played alone. Otherwise all but what code rolls itself, and
    a move it already tried."""
    if not free:
        return []
    spent = CODE_ROLLED | {c.name for c in calls if c.name == "move"}
    return [llm.ToolSpec(*s) for s in actions.SPECS if s.name not in spent]


def _ask(session: Session, specs: list[llm.ToolSpec]) -> Ask:
    def ask(system: str, messages: list[dict]) -> llm.Reply | None:
        if not session.store.renew_lock(session.pk, session.holder):
            raise LockBusy
        return budget.call(
            session.meter,
            session.app.config.routes[ROUTE],
            system,
            messages,
            llm.TEMPERATURE,
            tools=specs,
        )

    return ask


def _settle(session: Session, played: Played) -> str:
    """Writes what the turn changed; "conflict" when the expedition could not be saved."""
    saved = table.settle(campaign_store(session.store), played.table, session.nick)
    return "ok" if saved else "conflict"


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
        gs,
        campaign,
        exp,
        session.app.rng,
        session.now,
        frozenset(exp.party),
        policy=TEXT,
        on_failure=log_failure,
    )
    if session.app.config.offline:
        return _close(session, at, exp.leader, step)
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
        return _close(session, at, exp.leader, step)
    if reply is None:
        _pause(session)
        return step
    facts = Facts(
        known_numbers(system, messages, ()),
        _talk(session, exp, None),
        places=_places(at),
        epithets=_epithets(at),
    )
    lines: list[outbox.Line]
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
    return _close(session, at, exp.leader, step)


def _talk(session: Session, exp: Expedition, last: dict | None) -> list[dict]:
    """The expedition's own lines: its game self lines and party `!dnd` lines, newest 30."""
    party = set(exp.party)
    events = []
    for e in transcript_for(session, last, chat_only=False):
        if e["kind"] not in HUMAN_KINDS:
            continue
        if e.get("self"):
            if e.get("activity") == ACTIVITY and not BY_CODE.match(e.get("text", "")):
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


def results(calls: Sequence[Call]) -> list[str]:
    """The `Result:` lines of the calls that worked."""
    return [f"{RESULT} {c.public}" for c in calls if c.ok]


def refusals(calls: Sequence[Call]) -> list[str]:
    """Why each refused call did not work."""
    return [c.line.removeprefix("error: ") for c in calls if not c.ok]


def _ledger(calls: tuple[Call, ...]) -> list[outbox.Line]:
    return [outbox.Line(SAY, line) for line in results(calls)]


def _story_lines(
    session: Session,
    system: str,
    messages: list,
    played: Played,
    facts: Facts,
    ledgered: bool,
    redraft: bool,
) -> tuple[list[outbox.Line], str]:
    """The guarded story, or the unchanged-state line when there is neither a story nor a
    ledger."""
    story, outcome = _story(session, system, messages, played, facts, redraft)
    if story or outcome == "budget":
        return story, "ok"
    return ([] if ledgered else _unchanged(played.table)), "fallback"


def _story(
    session: Session,
    system: str,
    messages: list,
    played: Played,
    facts: Facts,
    redraft: bool,
) -> tuple[list[outbox.Line], str]:
    lines: list[outbox.Line]
    if played.filtered:
        lines, outcome, reason = [], "filtered", shared.FILTER_REASON
    elif played.text:
        lines, outcome, reason = _narrate(session, played.text, facts)
    else:
        lines, outcome, reason = [], "empty", "empty reply"
    if redraft and not lines and outcome not in ("budget", "error"):
        again = _redraft_call(
            session, system, messages, played.raw_text, reason, played.calls
        )
        if again is not None and not again.filtered and again.text:
            lines, outcome, _ = _narrate(session, again.text, facts)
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
    retry_messages = shared.redraft_messages(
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
        drop=BY_CODE,
    )
    lines: list[outbox.Line] = []
    drop_reasons: list[str] = []
    for line in drafted:
        line = line._replace(text=named(line.text, facts.epithets))
        if reason := screen_reason(line.text):
            LOG.info("west_marches screen drop reason=%s", reason)
            drop_reasons.append(reason)
            continue
        if not placed(line.text, facts.places):
            LOG.info("west_marches ground drop reason=position")
            drop_reasons.append("a hex the party is not at")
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
    return shared.check_guard(session, lines, scene, GUARD_CUE)
