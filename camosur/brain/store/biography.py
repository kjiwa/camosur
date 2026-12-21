"""camosur's facts about itself."""

from dataclasses import asdict
from datetime import UTC, date, datetime, time, timedelta

from camosur.brain.biography import (
    LATELY,
    LATELY_DAYS,
    Admission,
    Fact,
    Proposal,
)
from camosur.brain.store.base import Base
from camosur.brain.store.common import next_id, strip
from camosur.shared.keys import SELF

BIO_PREFIX = "BIO#"


def fact_sk(fact_id: int) -> str:
    return f"{BIO_PREFIX}{fact_id:04d}"


def _fact(fact_id: int, p: Proposal, today: str) -> Fact:
    return Fact(fact_id, p.kind, p.text, today, p.told, p.source)


def _told(fields: dict) -> tuple[str, ...]:
    # A row written before 0.23.1 names one channel, or "" when imagined.
    old = [fields["channel"]] if fields.get("channel") else []
    return tuple(fields.get("told", old))


def _fields(fact: Fact) -> dict:
    if fact.kind != LATELY:
        return asdict(fact)
    # `said` is a local date: two more days put UTC midnight past day 14 in every zone.
    end = date.fromisoformat(fact.said) + timedelta(days=LATELY_DAYS + 2)
    expires = int(datetime.combine(end, time(), UTC).timestamp())
    return {**asdict(fact), "expires": expires}


class Biography(Base):
    def facts(self) -> list[Fact]:
        """All stored facts, oldest id first, expired ones included until they are purged."""
        items = self.db.between(SELF, BIO_PREFIX, f"{BIO_PREFIX}~")
        fields = (strip(item) for item in items)
        return [
            Fact(f["id"], f["kind"], f["text"], f["said"], _told(f), f["source"])
            for f in fields
        ]

    def admit_facts(self, admission: Admission, today: str) -> None:
        with self.db.transaction():
            first = next_id(self.db, BIO_PREFIX)
            for fact_id in admission.remove:
                self.db.delete(SELF, fact_sk(fact_id))
            for fact_id, p in enumerate(admission.add, first):
                fact = _fact(fact_id, p, today)
                self.db.put(SELF, fact_sk(fact_id), _fields(fact))

    def delete_fact(self, fact_id: int) -> bool:
        """Deletes the fact; False if it does not exist."""
        return self.db.delete(SELF, fact_sk(fact_id))

    def clear_facts(self) -> int:
        """Deletes every fact and returns how many there were."""
        with self.db.transaction():
            facts = self.facts()
            for fact in facts:
                self.db.delete(SELF, fact_sk(fact.id))
        return len(facts)
