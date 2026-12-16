"""Chat habits counted from a day of events: no model, no text kept."""

from collections.abc import Callable

from camosur.brain.lines import (
    ADJACENT_SELF_WINDOW,
    OTHER,
    SELF,
    HasSpoken,
    audience,
    epoch_of,
    names,
)
from camosur.brain.rhythm import PRIOR, Rhythm
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold

WINDOW_DAYS = 14
MIN_LINES = 20
# Cochran's np >= 5 rule at p = 0.5 (95% Clopper-Pearson upper bound < 0.26 on 0/10).
MIN_MENTIONS = 10
MOSTLY_ANSWERED = 0.6
MIN_RUN = 5
FIELDS = ("lines", "addressed_others", "mentions", "answered_mentions", "longest_run")

Counts = dict[str, int]


def day(
    events: list[dict],
    resolve: Callable[[str], str | None],
    nicks: dict[str, str],
    has_spoken: HasSpoken,
    bot_nicks: tuple[str, ...] = (),
    rhythm: Rhythm = PRIOR,
) -> dict[str, Counts]:
    """Counts per handle in `nicks` (handle to nick) from one day of lines, oldest first.

    `resolve` maps a source prefix to a handle, or None for a speaker without stats.
    """
    speakers = [None if e.get("self") else resolve(e["source"]) for e in events]
    run_keys = [
        "__self__" if e.get("self") else (who or e["source"])
        for e, who in zip(events, speakers, strict=True)
    ]
    counts = {handle: dict.fromkeys(FIELDS, 0) for handle in nicks}
    for i, (event, who) in enumerate(zip(events, speakers, strict=True)):
        is_bot = bool(event.get("self"))
        if not is_bot and who in counts:
            counts[who]["lines"] += 1
            others = tuple(nick for h, nick in nicks.items() if h != who)
            counts[who]["addressed_others"] += int(names(event["text"], others))
        for handle, nick in nicks.items():
            if handle == who:
                continue
            mentioned = names(event["text"], (nick,)) or (
                is_bot and casefold(event.get("reply_to", "")) == casefold(nick)
            )
            if mentioned:
                counts[handle]["mentions"] += 1
                counts[handle]["answered_mentions"] += int(
                    _answered(
                        events, speakers, i, handle, has_spoken, bot_nicks, rhythm
                    )
                )
    for handle, run in _longest_runs(run_keys).items():
        if handle in counts:
            counts[handle]["longest_run"] = run
    return counts


def summary(days: list[Counts]) -> str | None:
    """One line over `days`, or None when there is too little to say."""
    lines = _total(days, "lines")
    if lines < MIN_LINES:
        return None
    parts = [f"{lines} lines"]
    answered = _answers(_total(days, "mentions"), _total(days, "answered_mentions"))
    if answered:
        parts.append(answered)
    longest = max((int(d.get("longest_run", 0)) for d in days), default=0)
    if longest >= MIN_RUN:
        parts.append(f"runs of up to {longest} lines")
    return f"{', '.join(parts)} ({WINDOW_DAYS} d)"


def _answers(mentions: int, answered: int) -> str | None:
    if mentions < MIN_MENTIONS:
        return None
    if answered == 0:
        return "never answers mentions"
    if answered / mentions >= MOSTLY_ANSWERED:
        return "answers most mentions"
    return f"answers about 1 in {round(mentions / answered)} mentions"


def _total(days: list[Counts], field: str) -> int:
    return sum(int(d.get(field, 0)) for d in days)


def _answered(
    events: list[dict],
    speakers: list[str | None],
    index: int,
    handle: str,
    has_spoken: HasSpoken,
    bot_nicks: tuple[str, ...],
    rhythm: Rhythm,
) -> bool:
    event = events[index]
    is_bot = bool(event.get("self"))
    mentioner = "" if is_bot else nick_of(event["source"])
    start = epoch_of(event["sk"])
    window = max(rhythm.thread, ADJACENT_SELF_WINDOW) if is_bot else rhythm.thread
    for j in range(index + 1, len(events)):
        other = events[j]
        if epoch_of(other["sk"]) - start > window:
            return False
        if speakers[j] != handle:
            continue
        aud = audience(other, events[:j], bot_nicks, rhythm, has_spoken)
        if is_bot and aud.kind == SELF:
            return True
        if (
            not is_bot
            and aud.kind == OTHER
            and casefold(aud.nick) == casefold(mentioner)
        ):
            return True
    return False


def _longest_runs(speakers: list[str]) -> dict[str, int]:
    longest: dict[str, int] = {}
    run, previous = 0, None
    for who in speakers:
        run = run + 1 if who == previous else 1
        longest[who] = max(longest.get(who, 0), run)
        previous = who
    return longest
