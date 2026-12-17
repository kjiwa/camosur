"""Answering in chat: the prompt and the scene for the shared reply pipeline."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from functools import partial
from typing import NamedTuple
from zoneinfo import ZoneInfo

from camosur.brain import LOG, appraise, biography, context, guard, outbox
from camosur.brain.activity import Output
from camosur.brain.calendar import observance_window
from camosur.brain.chat import recall, titles
from camosur.brain.chat.attendance import stay
from camosur.brain.chat.marks import (
    CAUGHT_UP,
    OPENED,
    mark_asked,
    mark_hushed,
    mark_session,
)
from camosur.brain.identity import CERTAIN, Identity
from camosur.brain.lines import any_names, sk_of
from camosur.brain.transport import display_name as nick_of
from camosur.brain.turn import reply as shared
from camosur.brain.turn.marks import mark_answered
from camosur.brain.turn.people import build_people, resolve
from camosur.brain.turn.reply import Scene
from camosur.brain.turn.session import Heard, Session
from camosur.brain.turn.transcript import transcript_for

FAREWELL_CUE = f"""\
You review a drafted farewell from {context.NICK_PLACEHOLDER} before it is sent. Answer KEEP alone to send it or DROP: <short reason> (one short phrase naming the broken rule) to discard it.

DROP the reply if:
- the last line in Conversation is already from {context.NICK_PLACEHOLDER} saying bye, night, goodnight, or later (for example "Night!"), so this draft would be a second goodbye with no one else speaking in between.
{guard.REAL_LIFE}
{guard.INSULT}
{guard.ROAST}

KEEP everything else: a brief, natural goodbye when {context.NICK_PLACEHOLDER} was part of an ongoing exchange and has not already said goodbye."""

OUTPUT = Output(
    "banter", outbox.MAX_LINES, False, guard.PROMPT, outbox.CHAT_PACE, fresh=True
)
DIRECTED_OUTPUT = replace(OUTPUT, retry=True)
OPENER_OUTPUT = replace(OUTPUT, opener=True)
FAREWELL_OUTPUT = Output(
    "banter", outbox.MAX_LINES, False, FAREWELL_CUE, outbox.CHAT_PACE
)
PENDING_LINES = 5


class Brief(NamedTuple):
    """What one prompt is asked to answer: the focus lines or the cue, and the notes
    that go with them."""

    focus: list[dict]
    directed: bool = False
    cue: str | None = None
    other: str = ""
    room_note: str = ""
    recent_openers: Sequence[str] = ()
    interest_seeds: tuple[str, ...] = ()
    stopped: bool = False


def answer(
    session: Session, heard: list[Heard], directed: bool, other: str = ""
) -> int:
    """One reply per person to their unanswered lines; stops when spending is hard. `other`
    is the nick the lines are meant for, when it is not camosur. Returns the number of lines queued."""
    by_person: dict[str, list[Heard]] = {}
    for item in heard:
        by_person.setdefault(item.who.handle, []).append(item)
    said = 0
    answered = False
    for lines in sorted(by_person.values(), key=lambda ls: sk_of(ls[-1].event)):
        queued = reply(session, lines[-PENDING_LINES:], directed, other)
        if queued is None:
            break
        said += queued
        mark_answered(session, sk_of(lines[-1].event))
        answered = True
    if answered and directed:
        stay(session)
    return said


def reply(
    session: Session, lines: list[Heard], directed: bool, other: str = ""
) -> int | None:
    """The number of lines queued; None when no call could be made because spending is
    hard."""
    queued = converse(session, [h.event for h in lines], directed, other=other)
    return None if queued is None else len(queued)


def converse(
    session: Session,
    focus: list[dict],
    directed: bool = False,
    cue: str | None = None,
    other: str = "",
    room_note: str = "",
    recent_openers: Sequence[str] = (),
    interest_seeds: tuple[str, ...] = (),
) -> list[outbox.Line] | None:
    """Queues the guarded lines for `focus`, or for the `cue` when `focus` is empty (a cue
    with a focus is asked after the focus lines); None when no call could be made because spending is hard."""
    last = focus[-1] if focus else None
    target = reply_target(session, last)
    transcript = transcript_for(session, last)
    stopped = _told_to_stop(session, transcript, last, directed and cue is None)
    brief = Brief(
        focus,
        directed,
        cue,
        other,
        room_note,
        recent_openers,
        interest_seeds,
        stopped,
    )
    people = build_people(session, transcript, moments=True)
    resolved_titles = (
        titles.for_events(focus, cache=session.app.title_cache)
        if focus
        and cue != context.FAREWELL
        and session.app.config.link_titles_for(session.network)
        else []
    )
    link_titles = [(item.url, item.formatted()) for item in resolved_titles]
    facts = biography.visible(
        biography.usable(session.store.facts(), session.today),
        session.channel,
        session.is_dm,
    )
    scene = Scene(target, last, transcript, people, facts)
    system, messages = build_prompt(session, scene, brief, link_titles)
    search = _search(session, focus) if directed and cue is None else None
    out = shared.converse(
        session,
        _output(cue, directed),
        system,
        messages,
        scene,
        search.tools if search else None,
    )
    if search and search.searches:
        LOG.info("recall searches=%d hits=%d", search.searches, search.hits)
    if session.hushed_at is not None:
        mark_hushed(session, session.hushed_at)
        session.hushed_at = None
    if out is not None:
        mark_asked(session, out)
        if out:
            mark_session(session, OPENED)
            mark_session(session, CAUGHT_UP)
    return out


def _search(session: Session, focus: list[dict]) -> recall.Recall | None:
    """The log search for a reply to `focus`, over the lines before them; None when they
    do not ask about the past, without a model to call it, or in a private message from
    someone not known for certain."""
    if not recall.asks(focus) or session.app.config.offline:
        return None
    store, pk = session.store, session.pk
    load = partial(store.chat_lines, pk)
    if session.is_dm:
        who = _who(session, focus[-1])
        if who.confidence != CERTAIN:
            return None
        load = partial(_with_person, session, who.handle)
    zone, local, _ = _channel_time_and_observances(session)
    return recall.Recall(
        load,
        session.nick,
        session.ignore_prefixes,
        zone,
        local.date(),
        before=focus[0]["sk"],
    )


def _who(session: Session, event: dict) -> Identity:
    return resolve(session, event["source"], account=event.get("account"))


def _with_person(session: Session, handle: str) -> list[dict]:
    """The lines of a private log that `handle` said, and camosur's answers to them. The
    log is kept under a nick, so it may hold other people's."""
    kept: list[dict] = []
    theirs = False
    for event in session.store.chat_lines(session.pk):
        if not event.get("self"):
            who = _who(session, event)
            theirs = who.confidence == CERTAIN and who.handle == handle
        if theirs:
            kept.append(event)
    return kept


def _output(cue: str | None, directed: bool) -> Output:
    if cue == context.FAREWELL:
        return FAREWELL_OUTPUT
    if cue == context.OPENER:
        return OPENER_OUTPUT
    return DIRECTED_OUTPUT if directed else OUTPUT


def _told_to_stop(
    session: Session, transcript: list[dict], last: dict | None, asked: bool
) -> bool:
    """Whether the newest line answered in a channel tells camosur to stop; `asked` is
    false for every turn but a directed one."""
    if not asked or last is None or session.is_dm:
        return False
    app = session.app
    verdict = appraise.appraise(
        session.store,
        session.local,
        app.config,
        app.spend_today,
        transcript,
        [last],
        nick_of(last["source"]),
        session.nick,
    )
    stopped = verdict in ("stop", "putdown")
    if stopped:
        session.hushed_at = last["sk"]
    return stopped


def _channel_notes(session: Session) -> str:
    from camosur.brain import activities

    notes = []
    for activity in activities.activities():
        if activity is activities.FALLBACK:
            continue
        note_fn = getattr(activity, "channel_note", None)
        if note_fn and (note := note_fn(session)):
            notes.append(note)
    return "\n\n".join(notes)


def _channel_time_and_observances(
    session: Session,
) -> tuple[ZoneInfo, datetime, str]:
    config = session.app.config
    zone = config.zone
    calendars = config.calendars_for(session.network)
    if not session.is_dm:
        zone = session.store.channel_zone(session.pk, config.zone)
        meta = session.store.channel_meta(session.pk)
        if "calendars" in meta:
            calendars = tuple(meta["calendars"])
    local = (
        session.local
        if zone == config.zone
        else datetime.fromtimestamp(session.now, zone).replace(tzinfo=None)
    )
    try:
        observances = observance_window(local.date(), calendars)
    except ValueError:
        observances = ""
    return zone, local, observances


def build_prompt(
    session: Session,
    scene: Scene,
    brief: Brief,
    link_titles: Sequence[tuple[str, str]] = (),
) -> tuple[str, list[dict]]:
    app = session.app
    followup = (
        brief.directed
        and not session.is_dm
        and not any_names(brief.focus, session.nicks)
    )
    quiet = brief.cue in (context.FAREWELL, context.OPENER)
    note = "" if quiet else _channel_notes(session)
    zone, local, observances = _channel_time_and_observances(session)
    return context.build(
        context.PromptInputs(
            persona=app.persona,
            transcript=scene.transcript,
            presence_note=context.presence_note(local, observances),
            people=scene.people,
            channel=scene.target,
            is_dm=session.is_dm,
            self_nick=session.nick,
            focus=brief.focus,
            directed=brief.directed,
            tz=zone,
            cue=brief.cue,
            followup=followup,
            other=brief.other,
            channel_note=note,
            max_context_tokens=app.config.routes[OUTPUT.route].max_context_tokens,
            room_note=brief.room_note,
            recent_openers=brief.recent_openers,
            interest_seeds=brief.interest_seeds,
            link_titles=link_titles,
            stopped=brief.stopped,
            biography=scene.biography,
            today=session.today,
        )
    )


def reply_target(session: Session, event: dict | None) -> str:
    if event and session.is_dm:
        return nick_of(event["source"])
    return session.target
