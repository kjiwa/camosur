"""The sincerity check: the guard route keeps or drops each new life note and follow-up."""

from collections.abc import Callable
from typing import NamedTuple

from camosur.brain import guard, llm
from camosur.brain.biography import Fact, Proposal
from camosur.brain.reflect import LOG, log_drop
from camosur.brain.reflect.model import Followup, Memory, Person, Revised, Revision
from camosur.brain.reflect.prompts import fact_sincerity_prompt, sincerity_prompt
from camosur.brain.transport import fold as casefold


def sincere_only(
    revision: Revision,
    people: list[Person],
    transcript: list[dict],
    self_nick: str,
    ask: Callable[[str, list[dict]], llm.Reply | None],
) -> Revision:
    """Drops each new life note and follow-up the guard route does not KEEP.

    Stored notes and open follow-ups are not rechecked. Any failure drops the candidate.
    """
    stored = {casefold(p.nick): p for p in people}
    revised: dict[str, Revised] = {}
    dropped = revision.dropped
    for nick, entry in revision.people.items():
        person = stored[casefold(nick)]
        asked = _Asker(entry.evidence, transcript, self_nick, ask)
        life = asked.keep("life", entry.life, person.life)
        followups = asked.keep("followup", entry.followups, person.followups)
        dropped += len(entry.life) - len(life) + len(entry.followups) - len(followups)
        revised[nick] = entry._replace(life=life, followups=followups)
    return revision._replace(people=revised, dropped=dropped)


def sincere_facts(
    memory: Memory,
    known: list[Fact],
    transcript: list[dict],
    self_nick: str,
    ask: Callable[[str, list[dict]], llm.Reply | None],
    here: str = "",
) -> Memory:
    """Drops each new fact the guard route does not KEEP. Facts already told in `here` are
    not rechecked."""
    stored = {(f.kind, casefold(f.text)) for f in known if here in f.told}
    kept: list[Proposal] = []
    for fact in memory.facts:
        if (fact.kind, casefold(fact.text)) in stored:
            kept.append(fact)
        elif reason := _refusal(
            ask, *fact_sincerity_prompt(fact, transcript, self_nick)
        ):
            log_drop("fact", reason)
        else:
            kept.append(fact)
    lost = len(memory.facts) - len(kept)
    return memory._replace(facts=tuple(kept), facts_dropped=memory.facts_dropped + lost)


def _refusal(
    ask: Callable[[str, list[dict]], llm.Reply | None],
    system: str,
    messages: list[dict],
) -> str | None:
    """Why the guard route did not KEEP, or None when it did."""
    try:
        reply = ask(system, messages)
    except Exception as error:  # noqa: BLE001 - a failed check drops the candidate
        LOG.warning("sincerity_check result=error error=%s", type(error).__name__)
        return "error"
    if reply is None:
        return "no-reply"
    return None if guard.verdict(reply.text) else "insincere"


def _followup_text(item) -> str:
    return item.text if isinstance(item, Followup) else item


class _Asker(NamedTuple):
    evidence: tuple[str, ...]
    transcript: list[dict]
    self_nick: str
    ask: Callable[[str, list[dict]], llm.Reply | None]

    def keep(self, kind: str, items: list, known: list[str]) -> list:
        """The stored items plus the new ones the guard route keeps."""
        stored = {casefold(t) for t in known}
        return [
            item
            for item in items
            if casefold(_followup_text(item)) in stored
            or self._kept(kind, _followup_text(item))
        ]

    def _kept(self, kind: str, note: str) -> bool:
        reason = _refusal(
            self.ask,
            *sincerity_prompt(note, self.evidence, self.transcript, self.self_nick),
        )
        if reason:
            log_drop(kind, reason)
        return reason is None
