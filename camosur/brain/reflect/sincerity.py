"""The sincerity check: the guard route keeps or drops each new life note and follow-up."""

from collections.abc import Callable
from typing import NamedTuple

from camosur.brain import guard, llm
from camosur.brain.reflect import LOG
from camosur.brain.reflect.model import Followup, Person, Revised, Revision
from camosur.brain.reflect.prompts import sincerity_prompt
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
        life = asked.keep(entry.life, person.life)
        followups = asked.keep(entry.followups, person.followups, _followup_text)
        dropped += len(entry.life) - len(life) + len(entry.followups) - len(followups)
        revised[nick] = entry._replace(life=life, followups=followups)
    return Revision(revised, dropped, revision.room_note)


def _followup_text(item) -> str:
    return item.text if isinstance(item, Followup) else item


class _Asker(NamedTuple):
    evidence: tuple[str, ...]
    transcript: list[dict]
    self_nick: str
    ask: Callable[[str, list[dict]], llm.Reply | None]

    def keep(self, items: list, known: list[str], text=_followup_text) -> list:
        """The stored items plus the new ones the guard route keeps."""
        stored = {casefold(t) for t in known}
        return [
            item
            for item in items
            if casefold(text(item)) in stored or self._kept(text(item))
        ]

    def _kept(self, note: str) -> bool:
        system, messages = sincerity_prompt(
            note, self.evidence, self.transcript, self.self_nick
        )
        try:
            reply = self.ask(system, messages)
        except Exception as error:  # noqa: BLE001 - a failed check drops the note
            LOG.warning("sincerity_check result=error error=%s", type(error).__name__)
            return False
        return reply is not None and guard.verdict(reply.text)
