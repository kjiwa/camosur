"""People: masks, directives, notes, follow-ups, stats, seen records and probable links."""

from camosur.brain.store.base import Base
from camosur.brain.store.common import strip
from camosur.shared.keys import (
    GUEST_PREFIX,
    MASK,
    OUTBOX,
    SEEN_PREFIX,
    person_pk,
    seen_sk,
)

PROBABLE_TTL_SECONDS = 7 * 86400
STATS_TTL_SECONDS = 90 * 86400
APPRAISAL_PREFIX = "APPRAISAL#"


class People(Base):
    def mask_items(self) -> list[dict]:
        return self.db.between(MASK)

    def all_masks(self) -> dict[str, list[str]]:
        masks: dict[str, list[str]] = {}
        for item in self.mask_items():
            masks.setdefault(item["handle"], []).append(item["mask"])
        return masks

    def person_items(self, handle: str) -> list[dict]:
        """Every item under the person, with its keys."""
        return self.db.between(person_pk(handle))

    def directives(self, handle: str) -> list[dict]:
        return self.db.prefixed(person_pk(handle), "DIRECTIVE#")

    def followups(self, handle: str, due_date: str) -> list[dict]:
        """Follow-ups due on or before `due_date` (YYYY-MM-DD)."""
        return self.db.between(person_pk(handle), "FOLLOWUP#", f"FOLLOWUP#{due_date}#~")

    def stats(self, handle: str, since: str, pk: str | None = None) -> list[dict]:
        """Daily counts on or after `since` (YYYY-MM-DD), optionally for one `pk`."""
        items = self.db.between(person_pk(handle), f"STATS#{since}", "STATS#~")
        if pk is not None:
            items = [item for item in items if item["sk"].endswith(f"#{pk}")]
        return [strip(item) for item in items]

    def stats_item(self, handle: str, day: str, pk: str) -> dict:
        return self._get(handle, f"STATS#{day}#{pk}")

    def notes(self, handle: str) -> dict[str, list[dict]]:
        item = self._get(handle, "NOTES")
        return {kind: item.get(kind, []) for kind in ("life", "style", "moments")}

    def seen(self, handle: str, network: str) -> dict:
        return self._get(handle, seen_sk(network))

    def put_seen(self, handle: str, network: str, seen: dict) -> None:
        self.db.put(person_pk(handle), seen_sk(network), seen)

    def seens(self, handle: str) -> dict[str, dict]:
        return {
            item["sk"].removeprefix(SEEN_PREFIX): strip(item)
            for item in self.db.prefixed(person_pk(handle), SEEN_PREFIX)
        }

    def put_mask(
        self, handle: str, mask_id: int, mask: str, network: str | None = None
    ) -> bool:
        fields = {"handle": handle, "mask": mask}
        if network is not None:
            fields["network"] = network
        return self.db.put_new(MASK, f"{handle}#{mask_id}", fields)

    def delete_mask(self, handle: str, mask_id: int) -> bool:
        return self.db.delete(MASK, f"{handle}#{mask_id}")

    def put_directive(self, handle: str, directive_id: int, text: str) -> bool:
        return self.db.put_new(
            person_pk(handle), f"DIRECTIVE#{directive_id}", {"text": text}
        )

    def delete_directive(self, handle: str, directive_id: int) -> bool:
        return self.db.delete(person_pk(handle), f"DIRECTIVE#{directive_id}")

    def put_notes(
        self, handle: str, notes: dict[str, list[dict]], expires: int | None = None
    ) -> None:
        item = dict(notes)
        if expires is not None:
            item["expires"] = expires
        self.db.put(person_pk(handle), "NOTES", item)

    def put_stats(self, handle: str, day: str, pk: str, counts: dict[str, int]) -> None:
        self.db.put(
            person_pk(handle),
            f"STATS#{day}#{pk}",
            {"expires": int(self.clock()) + STATS_TTL_SECONDS, **counts},
        )

    def put_appraisal(
        self, handle: str, event_sk: str, kind: str, channel: str
    ) -> None:
        self.db.put(
            person_pk(handle),
            f"{APPRAISAL_PREFIX}{event_sk}",
            {
                "kind": kind,
                "channel": channel,
                "expires": int(self.clock()) + STATS_TTL_SECONDS,
            },
        )

    def appraisals(self, handle: str) -> list[dict]:
        """The person's unexpired appraisals, oldest event first."""
        now = self.clock()
        found = [
            {
                "event": item["sk"].removeprefix(APPRAISAL_PREFIX),
                "kind": item["kind"],
                "channel": item["channel"],
            }
            for item in self.db.prefixed(person_pk(handle), APPRAISAL_PREFIX)
            if item["expires"] > now
        ]
        return sorted(found, key=lambda a: a["event"])

    def delete_appraisal(self, handle: str, event_sk: str) -> bool:
        return self.db.delete(person_pk(handle), f"{APPRAISAL_PREFIX}{event_sk}")

    def put_followup(
        self, handle: str, due: str, followup_id: str, followup: dict
    ) -> None:
        self.db.put(person_pk(handle), f"FOLLOWUP#{due}#{followup_id}", followup)

    def guest_notes(self) -> list[dict]:
        """Every guest NOTES item, for owner commands only."""
        return self.db.with_pk_prefix(GUEST_PREFIX, "NOTES")

    def put_probable(self, handle: str, key: str, notice: dict) -> bool:
        """Records a probable link and queues its owner NOTICE; False if already recorded."""
        with self.db.transaction():
            expires = int(self.clock()) + PROBABLE_TTL_SECONDS
            if not self.db.put_new(
                person_pk(handle), f"PROBABLE#{key}", {"expires": expires}
            ):
                return False
            self.db.put(
                OUTBOX, notice["sk"], {k: v for k, v in notice.items() if k != "sk"}
            )
        return True

    def _get(self, handle: str, sk: str) -> dict:
        return strip(self.db.get(person_pk(handle), sk))
