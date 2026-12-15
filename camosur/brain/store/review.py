"""What the review loop keeps: the corpus cases, the owner's answers and the digests waiting
for the owner."""

from camosur.brain.store.base import Base
from camosur.brain.store.common import next_id, strip
from camosur.shared.keys import SELF

CASE_PREFIX = "CASE#"
ANSWER_PREFIX = "ANSWER#"
DIGEST_PREFIX = "DIGEST#"


class Reviews(Base):
    def add_case(self, name: str, case: dict) -> int:
        """Stores an eval case with the next id and returns that id."""
        with self.db.transaction():
            case_id = next_id(self.db, CASE_PREFIX)
            self.db.put(
                SELF,
                f"{CASE_PREFIX}{case_id:04d}",
                {"id": case_id, "name": name, "case": case},
            )
        return case_id

    def cases(self) -> list[dict]:
        return self._all(CASE_PREFIX)

    def case(self, case_id: int) -> dict:
        return strip(self.db.get(SELF, f"{CASE_PREFIX}{case_id:04d}"))

    def add_answer(self, name: str, judge_verdict: str, owner_verdict: str) -> None:
        """Records the owner's ruling on a check, for the judge's calibration."""
        with self.db.transaction():
            answer_id = next_id(self.db, ANSWER_PREFIX)
            self.db.put(
                SELF,
                f"{ANSWER_PREFIX}{answer_id:04d}",
                {
                    "id": answer_id,
                    "property": name,
                    "judge_verdict": judge_verdict,
                    "owner_verdict": owner_verdict,
                },
            )

    def answers(self) -> list[dict]:
        """The owner's answers, oldest first."""
        return self._all(ANSWER_PREFIX)

    def queue_digest(self, run: str, lines: list[str]) -> None:
        self.db.put(SELF, f"{DIGEST_PREFIX}{run}", {"run": run, "lines": lines})

    def digests(self) -> list[dict]:
        """The digests not yet delivered, oldest run first."""
        return self._all(DIGEST_PREFIX)

    def delete_digest(self, run: str) -> None:
        self.db.delete(SELF, f"{DIGEST_PREFIX}{run}")

    def _all(self, prefix: str) -> list[dict]:
        return [strip(i) for i in self.db.between(SELF, prefix, f"{prefix}~")]
