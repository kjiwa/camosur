"""The two reflection prompts and their rendering."""

from camosur.brain import context, guard, identity
from camosur.brain.reflect.model import Person

MAX_EVENTS = 1500
LABELS = {
    identity.CERTAIN: "certain",
    identity.PROBABLE: "probable",
    identity.NONE: "guest",
}


PROMPT = """\
You keep memory notes on the regulars of an IRC channel for {nick}, a chat persona. Read the conversation and revise each person's notes and the channel note. Reply with JSON only, no prose:

{"room": "...", "people": [{"nick": "...", "evidence": ["..."], "style": ["..."], "life": ["..."], "followups": [{"text": "...", "due": "YYYY-MM-DD"}]}]}

A list you return replaces that person's list: repeat every note you keep, word for word, and leave out notes that are stale or wrong. Omit a list, a person, or room to leave it as it is.

room: one short line under 120 characters summarizing the channel's recurring topics and active regulars. Never health, family, money, work or identifying details. Repeat it to keep it, revise when the room's focus shifts, or set "" to clear.

evidence: before writing life or followups for a person, quote verbatim, in evidence, the sincere personal line(s) that person themselves wrote. With no such line, leave evidence, life and followups out or empty.

style: how the person talks or plays, short observable habits. Never health, family, money or work. At most 5 notes of under 120 characters.

life: only for people marked certain. Things that person themselves sincerely said about their own life that a friend would remember: health, family, work, big events. One short line each, at most 5. File a note under the person who said it, never under someone who only replied or sympathised, and never under another person's name. Banter, jokes, teasing, opinions, gear and hobbies are not life notes (\"owns an old laptop\" and \"works on a project\" are not life notes); a conversation with no sincere personal share has an empty life list and no followups for anyone. Never record phone numbers, addresses, birthdays or other dates of birth, full names, account numbers or answers to security questions (maiden name, first pet, first car).

followups: only for people marked certain, about their own upcoming event, never someone else's. An upcoming event worth asking about warmly, due 1 to 14 days from today. At most 2 new ones.

People marked probable or guest get style notes only."""


SINCERITY_PROMPT = """\
You check one memory note that {nick}, an IRC regular, is about to keep about a person. Decide whether the person sincerely shared this about their own life, or their own upcoming event, in earnest. Banter, jokes, teasing, gear, chat logistics (such as who is joining a game tonight) and hearsay about someone else do not count. Answer KEEP to keep the note or DROP to discard it. Answer with that one word only."""


def sincerity_prompt(
    note: str, evidence: tuple[str, ...], transcript: list[dict], self_nick: str
) -> tuple[str, list[dict]]:
    sections = [
        f"Note: {note}",
        "What the person wrote:\n" + "\n".join(f"- {q}" for q in evidence),
        "Conversation:\n"
        + context.render_transcript(transcript[-guard.TRANSCRIPT_EVENTS :], self_nick),
        "KEEP or DROP?",
    ]
    return context.named(SINCERITY_PROMPT, self_nick), [
        {"role": "user", "content": "\n\n".join(sections)}
    ]


def prompt(
    people: list[Person],
    transcript: list[dict],
    today: str,
    self_nick: str,
    max_events: int = MAX_EVENTS,
    room_note: str = "",
) -> tuple[str, list[dict]]:
    sections = [
        f"Today is {today}.",
        *(["Channel note: " + room_note] if room_note else []),
        "People:\n" + "\n".join(_person_lines(p) for p in people),
        "Conversation:\n"
        + context.render_transcript(transcript, self_nick, max_events),
        "Reply with JSON only.",
    ]
    return context.named(PROMPT, self_nick), [
        {"role": "user", "content": "\n\n".join(sections)}
    ]


def _person_lines(person: Person) -> str:
    lines = [f"- {person.nick} ({LABELS[person.confidence]})"]
    lines += [f"  style: {n}" for n in person.style]
    lines += [f"  life: {n}" for n in person.life]
    lines += [f"  open follow-up: {n}" for n in person.followups]
    return "\n".join(lines)
