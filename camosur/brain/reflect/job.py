"""Nightly reflection: per-person stats, style notes, life notes and follow-ups, and the
persona's facts and shared moments.

One model call per channel reads the people's lines and returns revised notes; a second,
when the persona spoke, reads the whole conversation for facts and moments. Code, not the
model, enforces what may be kept.
"""

from collections.abc import Callable

from camosur.brain import activities, biography, budget, guard, identity, llm
from camosur.brain.app import App
from camosur.brain.lines import (
    HUMAN_KINDS,
    is_chat_event,
    is_own,
    local_time,
    nicks_in,
)
from camosur.brain.reflect import LOG, lately, write
from camosur.brain.reflect.model import Memory, Night, Person, Revision, Speaker
from camosur.brain.reflect.prompts import memory_prompt, prompt
from camosur.brain.reflect.revise import remember, revise, said_by_nick
from camosur.brain.reflect.sincerity import sincere_facts, sincere_only
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold
from camosur.brain.turn.session import open_session
from camosur.shared.events import SAY
from camosur.shared.keys import PRIV_PREFIX, iso, split_pk

ROUTE = "reflection"
TEMPERATURE = 0.3
LOOKBACK_SECONDS = 26 * 3600


def reflect(app: App) -> None:
    """Reflects each pk, least recently reflected first.

    After every pk was tried, raises the first failure.
    """
    failures: list[Exception] = []
    for pk in _oldest_first(app, all_pks(app)):
        try:
            reflect_pk(app, pk)
        except Exception as error:  # noqa: BLE001 - one pk must not stop the others
            LOG.error("reflect pk=%s error=%s", pk, type(error).__name__)
            failures.append(error)
    lately.imagine(app)
    app.store.purge_expired()
    if failures:
        raise failures[0]


def _oldest_first(app: App, pks: list[str]) -> list[str]:
    return sorted(pks, key=lambda pk: app.store.pk_state(pk).get("reflected", ""))


def all_pks(app: App) -> list[str]:
    return app.store.channel_pks(app.config.networks)


def reflect_pk(app: App, pk: str) -> None:
    fresh = unreflected(app, pk)
    if app.config.offline:
        # Not marked reflected: a run with a model reads what is still in the lookback.
        log(pk, len(fresh), "skipped=offline")
        return
    chat = chat_lines(app, pk, fresh)
    lines, own = by_author(app, pk, chat)
    if not lines and not own:
        mark_reflected(app, pk, fresh)
        log(pk, len(fresh), "people=0")
        return
    night = open_night(app, pk, lines, chat, own)
    revision = Revision({}, 0)
    if night.lines:
        result = ask(night)
        if result is None:
            log(pk, len(fresh), "skipped=budget")
            return
        revision = revise(
            result.text,
            night.people,
            night.today,
            said_by_nick(night.lines),
            night.nicks,
        )
        if revision is None:
            log(pk, len(fresh), "parse=error")
            return
        revision = sincere_only(
            revision, night.people, night.lines, night.nick, guard_ask(night)
        )
    memory = recall(night) if night.own else None
    heard = len(night.speakers)
    with app.store.transaction():
        night.speakers = write.untouched(night)
        summaries = write.write_stats(night)
        write.write_notes(night, revision, memory or Memory(), summaries)
        facts = write.write_facts(night, memory) if memory else None
        mark_reflected(app, pk, fresh)
    if heard > len(night.speakers):
        log(pk, len(fresh), f"changed={heard - len(night.speakers)}")
    log(pk, len(fresh), counts(night, revision))
    if facts:
        log(pk, len(fresh), facts)


def from_chat(event: dict) -> bool:
    """Whether no activity wrote the line: only such an own line can become a fact."""
    return not event.get("activity")


def by_author(app: App, pk: str, chat: list[dict]) -> tuple[list[dict], list[dict]]:
    """The people's lines, and the persona's own lines that no activity wrote."""
    network = split_pk(pk)[0]
    active = app.store.active_nick(network)
    extra = (active,) if active else ()
    lines: list[dict] = []
    own: list[dict] = []
    for event in chat:
        if not is_own(event, app.config, network, extra_nicks=extra):
            if "!" in event.get("source", ""):
                lines.append(event)
        elif from_chat(event) and not pk.startswith(PRIV_PREFIX):
            own.append({**event, "self": True})
    return lines, own


def _room_nicks(night: Night) -> set[str]:
    own = {casefold(n) for n in night.nicks}
    present = {*nicks_in(night.lines), *night.app.store.members(night.pk)}
    return {n for n in present if casefold(n) not in own}


def log(pk: str, events: int, detail: str) -> None:
    LOG.info("reflect pk=%s events=%d %s", pk, events, detail)


def counts(night: Night, revision: Revision) -> str:
    written = {speaker.person.nick for speaker in night.speakers}
    revised = [r for nick, r in revision.people.items() if nick in written]
    room = " room=1" if revision.room_note else ""
    return (
        f"people={len(night.speakers)} "
        f"life={sum(len(r.life) for r in revised)} "
        f"style={sum(len(r.style) for r in revised)} "
        f"followups={sum(len(r.followups) for r in revised)} "
        f"dropped={revision.dropped}{room}"
    )


def unreflected(app: App, pk: str) -> list[dict]:
    store = app.store
    after = store.pk_state(pk).get("reflected", "")
    lookback = app.config.reflection.lookback_hours * 3600
    max_events = app.config.reflection.max_events
    since = iso(store.clock() - lookback)
    return [e for e in store.recent_events(pk, since, max_events) if e["sk"] > after]


def mark_reflected(app: App, pk: str, events: list[dict]) -> None:
    if events:
        app.store.update_pk_state(pk, {"reflected": events[-1]["sk"]})


def chat_lines(app: App, pk: str, events: list[dict]) -> list[dict]:
    """Human and bot chat lines; owner DM lines and non-chat activities are excluded."""
    network = split_pk(pk)[0]
    owner = identity.effective_owner(
        app.config, app.store.runtime(), app.store.auth(network), network
    )
    prefixes = app.config.ignore_prefixes_for(network)
    filtered = [
        e
        for e in events
        if e["kind"] in HUMAN_KINDS
        and is_chat_event(e, prefixes)
        and not (
            pk.startswith(PRIV_PREFIX)
            and e["kind"] == SAY
            and identity.is_owner(e["source"], owner, account=e.get("account"))
        )
    ]
    active = app.store.active_nick(network)
    extra = (active,) if active else ()
    non_self = [
        e for e in filtered if not is_own(e, app.config, network, extra_nicks=extra)
    ]
    if not non_self:
        return filtered
    session = open_session(app, pk, 0, 1)
    unclaimed = {id(e) for e in activities.unclaimed_events(session, non_self)}
    return [
        e
        for e in filtered
        if is_own(e, app.config, network, extra_nicks=extra) or id(e) in unclaimed
    ]


def open_night(
    app: App,
    pk: str,
    lines: list[dict],
    chat: list[dict] | None = None,
    own: list[dict] | None = None,
) -> Night:
    network = split_pk(pk)[0]
    masks, seens = identity.known_people(app, network)
    room_note = "" if pk.startswith(PRIV_PREFIX) else app.store.room_note(pk)
    night = Night(
        app,
        pk,
        local_time(app.config, app.store.clock()),
        lines,
        masks,
        seens,
        [],
        list(lines if chat is None else chat),
        room_note=room_note,
        active_nick=app.store.active_nick(network),
        own=own or [],
        facts=app.store.facts(),
    )
    night.speakers = [
        _speaker(night, who, nick) for who, nick in _latest_nicks(night).values()
    ]
    return night


def _latest_nicks(night: Night) -> dict[str, tuple[identity.Identity, str]]:
    latest = {}
    for event in night.lines:
        who = night.resolve(event["source"], account=event.get("account"))
        latest[who.handle] = (who, nick_of(event["source"]))
    return latest


def _speaker(night: Night, who: identity.Identity, nick: str) -> Speaker:
    store = night.app.store
    certain = who.confidence == identity.CERTAIN
    notes = store.notes(who.handle)
    own_followups = write.channel_followups(night, who.handle)
    own_life = [n for n in notes["life"] if n.get("channel") == night.channel]
    own_style = [n for n in write.own_style(notes) if n.get("channel") == night.channel]
    own_moments = [m for m in notes["moments"] if m.get("channel") == night.channel]
    person = Person(
        nick=nick,
        confidence=who.confidence,
        style=[n["text"] for n in own_style],
        life=[n["text"] for n in own_life] if certain else [],
        followups=[f["text"] for f in own_followups] if certain else [],
        moments=tuple(m["text"] for m in own_moments) if certain else (),
    )
    return Speaker(who.handle, person, notes, own_followups if certain else [])


def ask(night: Night) -> llm.Reply | None:
    app = night.app
    system, messages = prompt(
        night.people,
        night.lines,
        night.today.isoformat(),
        night.nick,
        max_events=app.config.reflection.max_events,
        room_note=night.room_note,
    )
    return _call(night, system, messages)


def _call(night: Night, system: str, messages: list[dict]) -> llm.Reply | None:
    app = night.app
    meter = budget.Meter(app.store, night.local, app.config.budget, app.spend_today)
    return budget.call(meter, app.config.routes[ROUTE], system, messages, TEMPERATURE)


def recall(night: Night) -> Memory | None:
    """The night's facts and moments. A failure is logged and fails nothing else."""
    system, messages = memory_prompt(
        night.people,
        night.conversation,
        night.today.isoformat(),
        night.nick,
        _told(night),
        night.app.config.reflection.max_events,
    )
    try:
        result = _call(night, system, messages)
    except Exception as error:  # noqa: BLE001 - the night's notes stand without it
        LOG.error("reflect pk=%s memory error=%s", night.pk, type(error).__name__)
        return None
    if result is None:
        LOG.info("reflect pk=%s memory skipped=budget", night.pk)
        return None
    memory = remember(
        result.text,
        night.people,
        said_by_nick(night.lines),
        [e["text"] for e in night.own],
        _room_nicks(night),
    )
    if memory is None:
        LOG.info("reflect pk=%s memory parse=error", night.pk)
        return None
    return sincere_facts(
        memory, _told(night), night.conversation, night.nick, guard_ask(night)
    )


def _told(night: Night) -> list[biography.Fact]:
    """The facts this channel's memory call sees: its own and those not yet told."""
    facts = biography.usable(night.facts, night.today.isoformat())
    about, lately = biography.visible(facts, night.channel, False)
    return [*about, *lately]


def guard_ask(night: Night) -> Callable[[str, list[dict]], llm.Reply | None]:
    app = night.app

    def ask_guard(system: str, messages: list[dict]) -> llm.Reply | None:
        return guard.ask(
            app.store, night.local, app.config, app.spend_today, system, messages
        )

    return ask_guard
