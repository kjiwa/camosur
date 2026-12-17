"""Who is speaking: resolving prefixes, recording SEEN and building the prompt's people."""

from collections.abc import Callable

from camosur.brain import context, identity, memory, outbox
from camosur.brain.lines import HUMAN_KINDS, epoch_of, is_chat_event
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold
from camosur.brain.turn.session import Heard, Session
from camosur.shared.events import ACT, SAY
from camosur.shared.keys import EVENT_PREFIX, iso

# Matches context.FOCUS_LINES and chat.reply.PENDING_LINES.
MAX_RECENT_LINES = 5
MAX_SEEN_TEXT = 160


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
        record_channel_seen(session, event)
        record_seen(session, event, who)
        if event["kind"] in HUMAN_KINDS:
            flag_probable(session, event, who)
            heard.append(Heard(event, who))
    return heard


def seen_snippet(raw: str) -> str:
    cleaned = "".join(ch for ch in raw if ch >= " " and ch != "\x7f")
    return " ".join(cleaned.split())[:MAX_SEEN_TEXT].strip()


def record_channel_seen(session: Session, event: dict) -> None:
    """Records per-channel last-seen for all nicks (known and guests); never writes on DMs."""
    if session.is_dm:
        return
    src = nick_of(event["source"])
    if not src:
        return
    if recorder := _RECORDERS.get(event["kind"]):
        recorder(session, event, src, _event_epoch(session, event))


def _event_epoch(session: Session, event: dict) -> int:
    sk = event.get("sk", "")
    return int(epoch_of(sk)) if sk.startswith(EVENT_PREFIX) else int(session.now)


def _put_seen_here(session: Session, nick: str, rec: dict) -> None:
    session.store.put_channel_seen(session.pk, nick, rec)


def _with_text(rec: dict, snippet: str) -> dict:
    return {**rec, "text": snippet} if snippet else rec


def _record_line(session: Session, event: dict, src: str, at: int) -> None:
    rec = {"nick": src, "kind": event["kind"], "seen_at": at}
    rec["text"] = seen_snippet(event.get("text", ""))
    _put_seen_here(session, src, rec)


def _record_join(session: Session, event: dict, src: str, at: int) -> None:
    _put_seen_here(session, src, {"nick": src, "kind": "join", "seen_at": at})


def _record_leave(session: Session, event: dict, src: str, at: int) -> None:
    rec = {"nick": src, "kind": event["kind"].lower(), "seen_at": at}
    _put_seen_here(session, src, _with_text(rec, seen_snippet(event.get("text", ""))))


def _record_kick(session: Session, event: dict, src: str, at: int) -> None:
    """The kicker's record, and the victim's unless camosur is the victim."""
    victim = event.get("target", "")
    snippet = seen_snippet(event.get("text", ""))
    rec = {"nick": src, "kind": "kick", "seen_at": at, "target": victim}
    _put_seen_here(session, src, _with_text(rec, snippet))
    own = {casefold(n) for n in session.nicks}
    if victim and casefold(victim) not in own:
        vrec = {"nick": victim, "kind": "kicked", "seen_at": at, "by": src}
        _put_seen_here(session, victim, _with_text(vrec, snippet))


def _record_nick(session: Session, event: dict, src: str, at: int) -> None:
    """A change of case carries the record over; any other change links old and new."""
    new_nick = event.get("new_nick", "")
    if not new_nick:
        return
    if casefold(new_nick) == casefold(src):
        existing = session.store.channel_seen(session.pk, src)
        rec = {**existing, "nick": new_nick, "seen_at": at}
        rec.setdefault("kind", "join")
        _put_seen_here(session, new_nick, rec)
        return
    old = {"nick": src, "kind": "nick", "seen_at": at, "new_nick": new_nick}
    new = {"nick": new_nick, "kind": "nick_from", "seen_at": at, "old_nick": src}
    _put_seen_here(session, src, old)
    _put_seen_here(session, new_nick, new)


_RECORDERS: dict[str, Callable[[Session, dict, str, int], None]] = {
    SAY: _record_line,
    ACT: _record_line,
    "JOIN": _record_join,
    "PART": _record_leave,
    "QUIT": _record_leave,
    "KICK": _record_kick,
    "NICK": _record_nick,
}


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


def build_people(
    session: Session,
    transcript: list[dict],
    moments: bool = False,
    attitude: Callable[[identity.Identity], str] | None = None,
) -> list[context.Person]:
    """`moments` and `attitude` are for chat alone: no other prompt or guard is given
    them. A person with an attitude gets no life notes, follow-ups or moments."""
    nicks: dict[str, tuple[str, identity.Identity]] = {}
    for event in transcript:
        if event.get("self") or "!" not in event["source"]:
            continue
        who = resolve(session, event["source"], account=event.get("account"))
        nicks[who.handle] = (nick_of(event["source"]), who)
    built = [
        (handle, _person(session, nick, who, moments, _attitude(attitude, who)))
        for handle, (nick, who) in nicks.items()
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


def _attitude(
    attitude: Callable[[identity.Identity], str] | None, who: identity.Identity
) -> str:
    return attitude(who) if attitude else ""


def _person(
    session: Session,
    nick: str,
    who: identity.Identity,
    moments: bool,
    attitude: str,
) -> context.Person | None:
    if who.confidence == identity.NONE:
        return context.Person(nick, attitude, [], [], [], []) if attitude else None
    store = session.store
    certain = who.confidence == identity.CERTAIN
    channel = session.channel
    notes = memory.usable_notes(
        store.notes(who.handle), who.confidence, channel, session.is_dm
    )
    open_to_ask = (
        certain
        and not attitude
        and not memory.asked_today(session.seens.get(who.handle, {}), session.today)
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
        attitude=attitude,
        directives=[d["text"] for d in directives],
        style=[n["text"] for n in notes["style"]],
        life=[n["text"] for n in notes["life"]] if open_to_ask else [],
        followups=[f["text"] for f in followups],
        moments=tuple(context.Moment(m["text"], m["last"]) for m in notes["moments"])
        if moments and not attitude
        else (),
    )
