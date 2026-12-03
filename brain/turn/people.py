"""Who is speaking: resolving prefixes, recording SEEN and building the prompt's people."""

from brain import context, identity, memory, outbox
from brain.lines import HUMAN_KINDS, is_chat_event
from brain.transport import display_name as nick_of
from brain.turn.session import Heard, Session
from shared.keys import iso

# Matches context.FOCUS_LINES and chat.reply.PENDING_LINES.
MAX_RECENT_LINES = 5


def resolve(
    session: Session, prefix: str, account: str | None = None
) -> identity.Identity:
    return identity.resolve(
        prefix,
        session.owner,
        session.masks,
        session.seens,
        session.now,
        session.network,
        account=account,
    )


def observe(session: Session, events: list[dict]) -> list[Heard]:
    """Records each person's SEEN, flags probable links, and returns the human lines."""
    heard = []
    for event in events:
        if "!" not in event["source"]:
            continue
        who = resolve(session, event["source"], account=event.get("account"))
        record_seen(session, event, who)
        if event["kind"] in HUMAN_KINDS:
            flag_probable(session, event, who)
            heard.append(Heard(event, who))
    return heard


def record_seen(session: Session, event: dict, who: identity.Identity) -> None:
    """Only certain links are written; a probable one would corrupt reconnect matching."""
    if who.confidence != identity.CERTAIN:
        return
    seen = {
        **session.seens.get(who.handle, {}),
        **_link(event),
        "confidence": identity.CERTAIN,
        "seen_at": int(session.now),
        "channel": session.pk,
    }
    session.store.put_seen(who.handle, session.network, seen)
    session.seens[who.handle] = seen


def _link(event: dict) -> dict:
    source = event["source"]
    if event["kind"] == "QUIT":
        return {"prefix": source, "connected": False}
    if event["kind"] == "NICK":
        old = nick_of(source)
        return {"prefix": event["new_nick"] + source[len(old) :], "connected": True}
    return {"prefix": source, "connected": True}


def flag_probable(session: Session, event: dict, who: identity.Identity) -> None:
    if who.confidence != identity.PROBABLE:
        return
    prefix = event["source"]
    members = session.store.members(session.pk)
    notice = identity.owner_notice(who.handle, prefix, members, session.owner)
    if notice is None:
        return
    line = outbox.Line(notice["kind"], notice["text"])
    (item,) = outbox.items(
        session.network, notice["target"], [line], [0.0], session.now
    )
    session.store.put_probable(
        who.handle, identity.probable_key(prefix, session.network), item
    )


def build_people(session: Session, transcript: list[dict]) -> list[context.Person]:
    nicks: dict[str, tuple[str, identity.Identity]] = {}
    for event in transcript:
        if event.get("self") or "!" not in event["source"]:
            continue
        who = resolve(session, event["source"], account=event.get("account"))
        nicks[who.handle] = (nick_of(event["source"]), who)
    built = [
        (handle, _person(session, nick, who)) for handle, (nick, who) in nicks.items()
    ]
    people = [(handle, person) for handle, person in built if person]
    after = "" if session.is_dm else session.pk_state.get("reflected", "")
    if after and any(p.life or p.followups for _, p in people):
        recent = _post_reflection_lines(session, after)
        return [
            p._replace(recent=recent[h])
            if (p.life or p.followups) and h in recent
            else p
            for h, p in people
        ]
    return [p for _, p in people]


def _post_reflection_lines(session: Session, after: str) -> dict[str, tuple[str, ...]]:
    lookback = session.app.config.reflection.lookback_hours * 3600
    max_events = session.app.config.reflection.max_events
    events = session.store.recent_events(
        session.pk, iso(session.now - lookback), max_events
    )
    by_handle: dict[str, list[str]] = {}
    for event in events:
        if (
            event["sk"] <= after
            or event.get("kind") not in HUMAN_KINDS
            or event.get("self")
            or "!" not in event.get("source", "")
            or not is_chat_event(event, session.ignore_prefixes)
        ):
            continue
        who = resolve(session, event["source"], account=event.get("account"))
        by_handle.setdefault(who.handle, []).append(event["text"])
    return {
        handle: tuple(lines[-MAX_RECENT_LINES:]) for handle, lines in by_handle.items()
    }


def _person(
    session: Session, nick: str, who: identity.Identity
) -> context.Person | None:
    if who.confidence == identity.NONE:
        return None
    store = session.store
    certain = who.confidence == identity.CERTAIN
    channel = session.channel
    notes = memory.usable_notes(
        store.notes(who.handle), who.confidence, channel, session.is_dm
    )
    open_to_ask = certain and not memory.asked_today(
        session.seens.get(who.handle, {}), session.today
    )
    followups = memory.usable_followups(
        store.followups(who.handle, session.today) if open_to_ask else [],
        who.confidence,
        channel,
        session.is_dm,
    )
    directives = store.directives(who.handle) if certain else []
    return context.Person(
        nick=nick,
        attitude="",
        directives=[d["text"] for d in directives],
        style=[n["text"] for n in notes["style"]],
        life=[n["text"] for n in notes["life"]] if open_to_ask else [],
        followups=[f["text"] for f in followups],
    )
