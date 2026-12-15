"""What every store backend shares: the lock contract and the item shape callers see."""

from camosur.shared.keys import SELF

LOCK_SECONDS = 30


class LockBusy(Exception):
    pass


def strip(item: dict | None) -> dict:
    return {k: v for k, v in (item or {}).items() if k not in ("pk", "sk")}


def next_id(db, prefix: str) -> int:
    """The id after the highest `id` among the SELF items under `prefix`."""
    items = db.between(SELF, prefix, f"{prefix}~")
    return max((int(item.get("id", 0)) for item in items), default=0) + 1
