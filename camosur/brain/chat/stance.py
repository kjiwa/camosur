"""What camosur makes of the people it hears: appraise their lines for it, fold their
regard, and back off for the evening from whoever told it to stop."""

from camosur.brain import appraise, context, regard
from camosur.brain.chat.marks import live_hush, mark_hushed, named_since
from camosur.brain.identity import PROBABLE, Identity
from camosur.brain.lines import HUMAN_KINDS, chat_events, epoch_of, is_own
from camosur.brain.regard import Appraisal, Stance
from camosur.brain.transport import display_name as nick_of
from camosur.brain.turn.people import MAX_RECENT_LINES, resolve
from camosur.brain.turn.session import Heard, Session, budget_status
from camosur.brain.turn.transcript import transcript_for

DEFAULT = Stance(False, False)


def hear(session: Session, heard: list[Heard]) -> None:
    """Appraises, once per person, the `heard` lines for camosur and stores the verdicts.
    A stop or put-down hushes the room. Skipped in a private message, offline and on a
    hard budget; a probable speaker is never appraised."""
    if session.is_dm or session.app.config.offline or budget_status(session) == "hard":
        return
    by_person: dict[str, list[Heard]] = {}
    for item in heard:
        if item.who.confidence != PROBABLE:
            by_person.setdefault(item.who.handle, []).append(item)
    for handle, lines in by_person.items():
        _appraise(session, handle, lines[-MAX_RECENT_LINES:])


def _appraise(session: Session, handle: str, lines: list[Heard]) -> None:
    newest = lines[-1].event
    if any(a["event"] == newest["sk"] for a in session.store.appraisals(handle)):
        return
    app = session.app
    verdict = appraise.appraise(
        session.store,
        session.local,
        app.config,
        app.spend_today,
        transcript_for(session, newest),
        [item.event for item in lines],
        nick_of(newest["source"]),
        session.nick,
    )
    if verdict is None:
        return
    session.verdicts[handle] = verdict
    session.store.put_appraisal(handle, newest["sk"], verdict, session.pk)
    if verdict in regard.SLIGHTS:
        mark_hushed(session, newest["sk"], by=handle)
    session.stances.pop(handle, None)


def stance_of(session: Session, who: Identity) -> Stance:
    """The person's stance, folded once a turn; a probable speaker has the default."""
    if who.confidence == PROBABLE:
        return DEFAULT
    if who.handle not in session.stances:
        session.stances[who.handle] = _stance(session, who.handle)
    return session.stances[who.handle]


def _stance(session: Session, handle: str) -> Stance:
    found = [
        Appraisal(epoch_of(a["event"]), a["kind"], a["channel"])
        for a in session.store.appraisals(handle)
    ]
    felt = regard.stance(regard.fold(found, session.now))
    return Stance(felt.distant or _backed_off(session, handle), felt.wry)


def _backed_off(session: Session, handle: str) -> bool:
    """True after `handle` told camosur to stop in this session, until they name it again."""
    mark = live_hush(session)
    return (
        mark is not None
        and mark.get("by") == handle
        and not named_since(session, mark["sk"], by=handle)
    )


def speaker_stance(session: Session, event: dict) -> Stance:
    return stance_of(
        session, resolve(session, event["source"], account=event.get("account"))
    )


def attitude_of(session: Session, who: Identity) -> str:
    return context.attitude_for(*stance_of(session, who))


def distant_nicks(session: Session, transcript: list[dict]) -> tuple[str, ...]:
    """The nicks in `transcript` whose speakers camosur keeps its distance from."""
    return tuple(
        dict.fromkeys(
            nick_of(e["source"])
            for e in transcript
            if not e.get("self")
            and "!" in e["source"]
            and speaker_stance(session, e).distant
        )
    )


def unwelcome(session: Session) -> bool:
    """True when everyone who spoke in the session's window is distant."""
    speakers = {
        resolve(session, e["source"], account=e.get("account"))
        for e in chat_events(session.recent, session.ignore_prefixes)
        if e["kind"] in HUMAN_KINDS
        and not is_own(
            e, session.app.config, session.network, extra_nicks=session.nicks
        )
    }
    return bool(speakers) and all(stance_of(session, w).distant for w in speakers)


def label(stance: Stance) -> str:
    """The stance as the turn log writes it; empty for the default."""
    return ",".join(
        name for name, on in (("distant", stance.distant), ("wry", stance.wry)) if on
    )
