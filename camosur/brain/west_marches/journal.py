"""Campaign journal entries: validated text and its display line."""

from datetime import datetime
from zoneinfo import ZoneInfo

from camosur.brain.west_marches.text import TextPolicy

MAX_CHARS = 300


class JournalError(ValueError):
    pass


def entry(
    author: str,
    text: str,
    expedition: str | None,
    author_handle: str = "",
    *,
    policy: TextPolicy,
) -> dict:
    if not text.strip():
        raise JournalError("journal text is empty")
    if len(text) > MAX_CHARS:
        raise JournalError(f"journal text is over {MAX_CHARS} characters")
    if not all(" " <= c <= "~" for c in text):
        raise JournalError("journal text must be printable ASCII")
    if policy.names_someone(text):
        raise JournalError("journal text carries a personal identifier")
    item = {"author": author, "text": text, "expedition": expedition}
    if author_handle:
        item["author_handle"] = author_handle
    return item


def line(item: dict, ts: float, tz: ZoneInfo) -> str:
    when = datetime.fromtimestamp(ts, tz).strftime("%m-%d %H:%M")
    return f"{when} {item['author']}: {item['text']}"
