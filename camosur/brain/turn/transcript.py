"""The lines a reply sees: recent events plus the lines already queued to go out."""

from camosur.brain.lines import is_chat_event
from camosur.brain.turn.session import TRANSCRIPT_SECONDS, Session
from camosur.shared.keys import EVENT_PREFIX, iso


def transcript_for(
    session: Session, heard: dict | None, *, chat_only: bool = True
) -> list[dict]:
    cutoff = f"{EVENT_PREFIX}{iso(session.now - TRANSCRIPT_SECONDS)}"
    keep = {e["sk"]: e for e in session.recent if e["sk"] >= cutoff}
    keep.update((e["sk"], e) for e in queued_events(session))
    if chat_only:
        keep = {
            sk: e for sk, e in keep.items() if is_chat_event(e, session.ignore_prefixes)
        }
    # The line being answered stays even when it is a command, so the guard sees it.
    if heard:
        keep[heard["sk"]] = heard
    return [keep[sk] for sk in sorted(keep)]


def queued_events(session: Session) -> list[dict]:
    """The unsent lines as own events at their send time, so a reply sees what is already on its way."""
    events = []
    for item in session.queued:
        event = {
            "sk": f"{EVENT_PREFIX}{item['sk']}",
            "kind": item["kind"],
            "source": "",
            "text": item["text"],
            "self": True,
        }
        for key in ("activity", "reply_to", "opener"):
            if item.get(key):
                event[key] = item[key]
        events.append(event)
    return events
