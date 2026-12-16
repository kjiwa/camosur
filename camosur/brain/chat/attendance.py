"""Whether camosur is here: summoning, staying, advancing presence, and the log line for a change."""

from zoneinfo import ZoneInfo

from camosur.brain import LOG, outbox
from camosur.brain.app import App
from camosur.brain.chat import presence
from camosur.brain.chat.marks import HUSHED
from camosur.brain.chat.presence import PresenceState
from camosur.brain.chat.store import chat_store
from camosur.brain.lines import (
    HUMAN_KINDS,
    SELF,
    audience,
    chat_events,
    is_own,
    last_self_epoch,
    last_self_sk,
    local_time,
    names,
)
from camosur.brain.turn.session import (
    BACKLOG_EVENTS,
    BACKLOG_SECONDS,
    Session,
    open_session,
)
from camosur.brain.turn.signoff import PENDING_SIGNOFFS
from camosur.shared.keys import split_pk

LEAVES = ("leave", "announce")


def is_here(session: Session) -> bool:
    return presence.is_here(session.store.presence(session.network), session.local)


def presence_fields(state: dict, zone: ZoneInfo) -> dict:
    """The presence fields of `state`, as stored."""
    return PresenceState.from_item(state, zone).to_item(zone)


def spoke_this_session(session: Session) -> bool:
    """True when camosur has a line at or after this session's start."""
    since = PresenceState.from_item(
        session.store.presence(session.network), session.app.config.zone
    ).since
    return (
        since is not None
        and last_self_epoch(chat_events(session.recent, session.ignore_prefixes))
        >= since.timestamp()
    )


def engaged(session: Session) -> bool:
    """True when camosur spoke in this session within the room's thread window."""
    spoke = last_self_epoch(chat_events(session.recent, session.ignore_prefixes))
    return session.now - spoke <= session.rhythm.thread and spoke_this_session(session)


def landed(session: Session) -> bool:
    """True when a line for camosur followed its last chat line; every line of a DM is."""
    if session.is_dm:
        return True
    recent = chat_events(session.recent, session.ignore_prefixes)
    floor = last_self_sk(recent)
    return any(
        e["sk"] > floor
        and e["kind"] in HUMAN_KINDS
        and not is_own(
            e, session.app.config, session.network, extra_nicks=session.nicks
        )
        and audience(e, recent, session.nicks, session.rhythm, session.has_spoken).kind
        == SELF
        for e in recent
    )


def hushed(session: Session) -> bool:
    """True when camosur backed off in this session and no line has named it since."""
    mark = session.pk_state.get(HUSHED)
    since = session.store.presence(session.network).get("since")
    if session.is_dm or not mark or mark.get("since") != since:
        return False
    return not any(
        e["sk"] > mark["sk"]
        and e["kind"] in HUMAN_KINDS
        and not is_own(
            e, session.app.config, session.network, extra_nicks=session.nicks
        )
        and names(e["text"], session.nicks)
        for e in chat_events(session.recent, session.ignore_prefixes)
    )


def can_summon(session: Session) -> bool:
    """True when an addressed line would bring camosur here: in a window, not resting."""
    week = chat_store(session.store).week(session.app.config.zone, session.network)
    return (
        presence.summon(session.store.presence(session.network), session.local, week)
        is not None
    )


def summon(session: Session) -> bool:
    """An addressed line in an open window brings camosur here, after a notice delay."""
    app = session.app
    week = chat_store(session.store).week(app.config.zone, session.network)
    arrived = presence.summon(
        session.store.presence(session.network), session.local, week
    )
    if arrived is None:
        return False
    fields = presence_fields(arrived, app.config.zone)
    session.store.update_presence(session.network, fields)
    log_presence("summon", fields, app.config.zone)
    session.notice = app.rng.uniform(*outbox.NOTICE_SECONDS)
    return True


def stay(session: Session) -> None:
    """Answering a line addressed to camosur keeps it here, so it does not leave unheard."""
    current = session.store.presence(session.network)
    state = presence.extend(current, session.local)
    if state is not current:
        session.store.update_presence(session.network, {"until": state["until"]})
        log_presence("extend", state, session.app.config.zone)


def log_presence(change: str, state: dict, zone: ZoneInfo) -> None:
    until = PresenceState.from_item(state, zone).until
    LOG.info("presence change=%s until=%s", change, f"{until:%H:%M}")


def advance_presence(app: App, pks: list[str], holds_chat) -> None:
    """Steps each network's schedule for the current tick."""
    store, config = app.store, app.config
    cs = chat_store(store)
    local = local_time(config, store.clock())
    for network in config.networks:
        net_pks = [pk for pk in pks if split_pk(pk)[0] == network]
        state = store.presence(network)
        week = cs.week(config.zone, network)
        new, transition = presence.step(state, local, week, app.rng)
        if transition in LEAVES and any(
            holds_chat(open_session(app, pk, BACKLOG_SECONDS, BACKLOG_EVENTS))
            for pk in net_pks
        ):
            new, transition = presence.extend(state, local), None
            store.update_presence(network, {"until": new["until"]})
            log_presence("extend", new, config.zone)
        if transition:
            fields = presence_fields(new, config.zone)
            store.update_presence(network, fields)
            if transition == "announce":
                for pk in net_pks:
                    store.update_pk_state(pk, {PENDING_SIGNOFFS: True})
            log_presence(transition, new, config.zone)
