"""What every store backend shares: the lock contract and the item shape callers see."""

LOCK_SECONDS = 30


class LockBusy(Exception):
    pass


def strip(item: dict | None) -> dict:
    return {k: v for k, v in (item or {}).items() if k not in ("pk", "sk")}
