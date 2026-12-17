"""Whether and how to speak: the turn taken on unanswered lines and its log line."""

from collections.abc import Callable

from camosur.brain import outbox
from camosur.brain.chat import chattiness, stance
from camosur.brain.chat.attendance import (
    can_summon,
    engaged,
    hushed,
    is_here,
    landed,
    summon,
)
from camosur.brain.chat.audience import audience_of
from camosur.brain.chat.log import Turn, record_turn
from camosur.brain.chat.marks import CAUGHT_UP, done
from camosur.brain.chat.reply import answer
from camosur.brain.chat.rules import Decision, Situation, decide
from camosur.brain.lines import (
    HUMAN_KINDS,
    OTHER,
    ROOM,
    SELF,
    answers_room_question,
    asks_room,
    chat_events,
    is_own,
    last_self_sk,
    sk_of,
)
from camosur.brain.turn import signoff
from camosur.brain.turn.marks import mark_answered
from camosur.brain.turn.people import resolve
from camosur.brain.turn.session import (
    BACKLOG_EVENTS,
    BACKLOG_SECONDS,
    Heard,
    Session,
    budget_status,
)
from camosur.shared.events import NOTICE
from camosur.shared.keys import iso

OFFLINE_NOTICE = (
    "I have no language model, so I can't chat; !help lists what works. To add one, set "
    "ANTHROPIC_API_KEY or OPENAI_API_KEY (or run Ollama) and restart me."
)


def respond(session: Session, heard: list[Heard]) -> None:
    stance.hear(session, _for_self(session, heard))
    situation = situate(session, heard)
    turn = act(session, heard, decide(situation))
    kind = "dm" if session.is_dm else "channel"
    record_turn(
        session,
        kind,
        len(heard),
        situation.addressed,
        turn,
        situation.others,
        newest_sk(heard),
        stance.label(stance.speaker_stance(session, heard[-1].event)) if heard else "",
    )


def newest_sk(heard: list[Heard]) -> str:
    return sk_of(heard[-1].event) if heard else ""


def situate(session: Session, heard: list[Heard]) -> Situation:
    """The facts `decide` reads. Away, `owed` is read on the session's own lines: only a
    line addressed to camosur summons it, and the widened window adds backlog alone."""
    here = is_here(session)
    addressed = len(_for_self(session, heard))
    audiences = [audience_of(session, h.event).kind for h in heard]
    is_engaged = engaged(session)
    return Situation(
        offline=session.app.config.offline,
        here=here,
        addressed=addressed,
        owed=bool(addressed or backlog(session)),
        status=budget_status(session),
        can_summon=here or can_summon(session),
        held=session.held,
        queued=session.queued,
        engaged=is_engaged,
        landed=is_engaged and landed(session),
        hushed=hushed(session),
        distant=bool(heard)
        and audiences[-1] != SELF
        and stance.speaker_stance(session, heard[-1].event).distant,
        unwelcome=stance.unwelcome(session),
        audience=audiences[-1] if audiences else ROOM,
        others=audiences.count(OTHER),
        room_question=bool(heard) and room_question(session, heard[-1].event),
        late_reply=bool(heard)
        and not stance.speaker_stance(session, heard[0].event).distant
        and _answers_room_question(session, heard[0].event),
        caught_up=done(session, CAUGHT_UP),
        level=chattiness.level(session.chattiness),
    )


def act(session: Session, heard: list[Heard], decision: Decision) -> Turn:
    """Does what `decision` says and returns what happened, for the turn log."""
    if decision.action == "offline":
        return _tell_offline(session, heard)
    if decision.action == "hard":
        signoff.queue_signoff(session)
    if decision.action in ("answer", "summon"):
        return _answer_owed(session, heard, decision.action)
    if decision.chance is None:
        return Turn(decision.action)
    focus = _first_speaker(heard) if decision.action == "late" else [heard[-1]]
    return _roll(session, focus, decision)


def _tell_offline(session: Session, heard: list[Heard]) -> Turn:
    """One NOTICE to each person who addressed camosur and has not had it this run."""
    told = session.app.told_offline
    said = 0
    for h in _for_self(session, heard):
        key = (session.network, h.who.handle)
        if key in told:
            continue
        told.add(key)
        session.store.put_outbox(
            outbox.items(
                session.network,
                session.transport.display_name(h.event["source"]),
                [outbox.Line(NOTICE, OFFLINE_NOTICE)],
                [0.0],
                session.now,
                activity="offline",
            )
        )
        said += 1
    # Answered, so no later run with a model replays them as a backlog.
    mark_answered(session, newest_sk(heard))
    return Turn("offline", said=said)


def _answer_owed(session: Session, heard: list[Heard], action: str) -> Turn:
    if action == "summon":
        summon(session)
        if not session.is_dm:
            widened(session)
    said = answer(session, owed(session, heard), directed=True)
    return Turn(action, said=said)


def _roll(session: Session, focus: list[Heard], decision: Decision) -> Turn:
    if session.app.rng.random() >= decision.chance:
        return Turn("pass", decision.chance)
    newest = focus[-1].event
    other = audience_of(session, newest).nick if decision.action == OTHER else ""
    said = answer(session, focus, directed=False, other=other)
    return Turn(decision.action, decision.chance, said)


def _first_speaker(heard: list[Heard]) -> list[Heard]:
    """The lines of whoever spoke first in `heard`."""
    return [h for h in heard if h.who.handle == heard[0].who.handle]


def owed(session: Session, heard: list[Heard]) -> list[Heard]:
    """The lines camosur has yet to answer, by time: the backlog since it last spoke or
    answered and the new lines for it."""
    return _by_time(backlog(session) + _for_self(session, heard))


def room_question(session: Session, newest: dict) -> bool:
    """Whether `newest` asks the room, judged against the nicks in the session."""
    recent = chat_events(session.recent, session.ignore_prefixes)
    return asks_room(newest, recent, session.has_spoken)


def widened(session: Session) -> Session:
    """The session with the 12-hour window a tick reads, for lines missed while away."""
    store = session.store
    since = iso(session.now - BACKLOG_SECONDS)
    session.recent = store.recent_events(session.pk, since, BACKLOG_EVENTS)
    return session


def backlog(session: Session) -> list[Heard]:
    """Lines for camosur since it last spoke or answered, within the session's window."""
    lines = _unanswered(session, lambda kind: kind == SELF)
    return [Heard(e, resolve(session, e["source"])) for e in lines]


def missed(session: Session) -> list[dict]:
    """Lines for the room or another nick since camosur last spoke or answered, oldest first."""
    return sorted(_unanswered(session, lambda kind: kind != SELF), key=sk_of)


def _unanswered(session: Session, wanted: Callable[[str], bool]) -> list[dict]:
    recent = chat_events(session.recent, session.ignore_prefixes)
    floor = max(last_self_sk(recent), session.answered)
    return [
        e
        for e in recent
        if e["sk"] > floor
        and e["kind"] in HUMAN_KINDS
        and not is_own(
            e, session.app.config, session.network, extra_nicks=session.nicks
        )
        and wanted(audience_of(session, e).kind)
    ]


def _for_self(session: Session, heard: list[Heard]) -> list[Heard]:
    return [h for h in heard if audience_of(session, h.event).kind == SELF]


def _answers_room_question(session: Session, event: dict) -> bool:
    return answers_room_question(
        event,
        chat_events(session.recent, session.ignore_prefixes),
        session.nicks,
        session.has_spoken,
    )


def _by_time(heard: list[Heard]) -> list[Heard]:
    return sorted(
        {sk_of(h.event): h for h in heard}.values(), key=lambda h: sk_of(h.event)
    )
