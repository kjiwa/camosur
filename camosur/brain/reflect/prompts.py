"""The two reflection prompts and their rendering."""

from collections.abc import Sequence

from camosur.brain import context, guard, identity, memory
from camosur.brain.biography import Fact, Proposal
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

style: how the person talks or plays, short observable habits. Never health, family, money or work, and never how the person treats or feels about {nick}: no rudeness, anger, warmth, thanks, apologies or requests to it, and nothing about how they react when it speaks (not "rude to it", not "apologizes after outbursts"). At most 5 notes of under 120 characters.

life: only for people marked certain. Things that person themselves sincerely said about their own life that a friend would remember: health, family, work, big events. One short line each, at most 5. File a note under the person who said it, never under someone who only replied or sympathised, and never under another person's name. Banter, jokes, teasing, opinions, gear and hobbies are not life notes (\"owns an old laptop\" and \"works on a project\" are not life notes); a conversation with no sincere personal share has an empty life list and no followups for anyone. Never record phone numbers, addresses, birthdays or other dates of birth, full names, account numbers or answers to security questions (maiden name, first pet, first car).

followups: only for people marked certain, about their own upcoming event, never someone else's. An upcoming event worth asking about warmly, due 1 to 14 days from today. At most 2 new ones.

People marked probable or guest get style notes only."""


MEMORY_PROMPT = """\
You keep two memories for {nick}, a regular in an IRC channel: what {nick} has told people about its own life, and moments {nick} shared with them. Read the conversation. Reply with one JSON object only, no prose:

{"self": [{"kind": "about", "text": "...", "evidence": "...", "replaces": 4}, {"again": 2, "evidence": "..."}], "moments": [{"nick": "...", "text": "...", "evidence": ["..."]}, {"nick": "...", "again": 2}]}

Either list may be empty.

self: what {nick} sincerely said, in its own lines, about its own life: something {nick} has, does, did or likes. Most conversations hold none, and then self is empty. evidence is one of {nick}'s lines, quoted verbatim. kind is one of two words: about, for what stays true (its family, work, home, tastes, where it grew up), or lately, for what is true these days and will pass. text states the fact in a few words of your own, in the third person without a subject ("has two brothers"), never copying the line: under 120 characters, naming nobody in the channel. These are not facts and are never listed: a joke; a tall tale, or anything too unlikely to be meant ("my grandmother invented thunder"); a hypothetical, a wish or any "if" line ("if i won the raffle i'd buy a boat" says nothing true about {nick}'s life); agreement for politeness; what {nick} thinks of something another person does or told ("taking the train is smart" answers them and says nothing of {nick}'s own life). Nothing about being an AI, a bot or a program, its memory or how it is built. Never a claim about someone else. The facts numbered under On record are already kept: never list one of them as new. When one of {nick}'s lines in the conversation says a fact on record, give {"again": its number, "evidence": that line} for it; when a line corrects one, add "replaces" with its number, and otherwise leave replaces out.

moments: only for the people listed under People. Something {nick} and that person shared that either might bring up later: a running joke, a bit, an argument. A bit that one of them put forward and the two argued back and forth is worth a moment, however silly it is. One line under 120 characters, in the third person without naming anyone, opening with what the person did in the past tense and never stating the bit as true, starting with a verb such as insisted, argued or claimed and describing only what is in the conversation, with evidence quoting that person's own line(s) verbatim. Never health, family, money or work. Moments are only added: when the conversation returns to one numbered under the person, give {"nick": "...", "again": its number}, and leave the others out."""


SINCERITY_PROMPT = """\
You check one memory note that {nick}, an IRC regular, is about to keep about a person. Decide whether the person sincerely shared this about their own life, or their own upcoming event, in earnest. Banter, jokes, teasing, gear, chat logistics (such as who is joining a game tonight) and hearsay about someone else do not count. Answer KEEP to keep the note or DROP to discard it. Answer with that one word only."""


FACT_SINCERITY_PROMPT = """\
You check one line that {nick}, an IRC regular, wrote, before {nick} remembers it as a fact about its own life. Decide whether {nick} sincerely said this about its own life, in earnest. A joke, a hypothetical, agreement for politeness, a claim about someone else, and anything about being an AI, a bot or a program, its memory or how it is built do not count. Answer KEEP to keep the line or DROP to discard it. Answer with that one word only."""


FACT_SUBJECT_PROMPT = """\
You check one fact that {nick}, an IRC regular, is about to remember about {nick}'s own life. Read what {nick} wrote and the lines before it, and decide whose life the line is about. Answer DROP when the line does not say the fact. Answer DROP when it is about someone else's life: {nick} is answering, praising or advising on what another person said of their own life, plans or work, even in agreement. Answer KEEP when {nick} is telling something of its own life. Answer with that one word only."""

LINES_BEFORE_EVIDENCE = 7


def fact_check_prompts(
    fact: Proposal, transcript: list[dict], self_nick: str
) -> list[tuple[str, list[dict]]]:
    """One prompt per check a fact has to pass: its line was said in earnest, whatever
    words the fact puts it in, and the fact is about its own life."""
    window = _around(fact.evidence, transcript)
    line = [
        f"What {self_nick} wrote:\n- {fact.evidence}",
        "Conversation:\n" + context.render_transcript(window, self_nick),
        "KEEP or DROP?",
    ]
    return [
        _check(FACT_SINCERITY_PROMPT, line, self_nick),
        _check(FACT_SUBJECT_PROMPT, [f"Fact: {fact.text}", *line], self_nick),
    ]


def _check(system: str, sections: list[str], self_nick: str) -> tuple[str, list[dict]]:
    return context.named(system, self_nick), [
        {"role": "user", "content": "\n\n".join(sections)}
    ]


def _around(quote: str, transcript: list[dict]) -> list[dict]:
    """The guard's window of lines, placed around the line `quote` comes from."""
    at = next(
        (i for i, e in enumerate(transcript) if memory.is_quote(quote, [e["text"]])),
        len(transcript),
    )
    start = max(0, at - LINES_BEFORE_EVIDENCE)
    return transcript[start : start + guard.TRANSCRIPT_EVENTS]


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


def memory_prompt(
    people: list[Person],
    conversation: list[dict],
    today: str,
    self_nick: str,
    facts: Sequence[Fact] = (),
    max_events: int = MAX_EVENTS,
) -> tuple[str, list[dict]]:
    certain = [p for p in people if p.confidence == identity.CERTAIN]
    listed = "\n".join(_moment_lines(p) for p in certain) or "none"
    sections = [
        f"Today is {today}.",
        *_fact_lines(facts, self_nick),
        "People:\n" + listed,
        "Conversation:\n"
        + context.render_transcript(conversation, self_nick, max_events),
        "Reply with JSON only.",
    ]
    return context.named(MEMORY_PROMPT, self_nick), [
        {"role": "user", "content": "\n\n".join(sections)}
    ]


def _fact_lines(facts: Sequence[Fact], self_nick: str) -> list[str]:
    if not facts:
        return []
    lines = [f"{f.id}. {f.kind}: {f.text}" for f in facts]
    return ["\n".join([f"On record about {self_nick}:", *lines])]


def _moment_lines(person: Person) -> str:
    lines = [f"- {person.nick}"]
    lines += [f"  moment {i}: {text}" for i, text in enumerate(person.moments, 1)]
    return "\n".join(lines)
