"""Reply parsing, human-paced delays and outbox items."""

import random
import re
import uuid
from collections.abc import Collection
from datetime import datetime
from typing import NamedTuple

from camosur.brain import LOG
from camosur.brain.lines import NICK_CHARS
from camosur.shared.events import SAY
from camosur.shared.keys import outbox_sk

MAX_LINES = 2
COMMAND_STEP = 0.1
NOTICE_SECONDS = (30, 180)
MAX_LINE_SECONDS = 90
HOUR = 3600
SILENCE = "(silence)"
# A line other bots in the channel would run, quoted or not.
COMMAND = re.compile(r"[`*_\s]*![a-zA-Z0-9]")
CLOCK = r"(?:\d\d:\d\d\s+)?"
ECHO = re.compile(rf"^{CLOCK}<[{NICK_CHARS}]+>(?:\s+|$)")
NARRATION = re.compile(
    rf"^(?:/me(?:\s|$)|\*[^*]+\*$|{CLOCK}\*\s+[{NICK_CHARS}]+\s)", re.IGNORECASE
)
XML_TAG = re.compile(rf"</?[a-zA-Z][{NICK_CHARS}]*>")
RULE = re.compile(r"([-*_])(?:\s*\1){2,}")
BULLET = re.compile(r"^(?:[-*]|\d+\.)\s+")
_URL = r"https?://\S+"


class Pace(NamedTuple):
    """How fast an activity seems to read and type: the think range in seconds, characters
    read and typed per second, and whether the hourly allowance applies."""

    think: tuple[int, int]
    read_cps: int
    type_cps: int
    hourly: bool


CHAT_PACE = Pace((2, 8), 25, 6, True)


class Line(NamedTuple):
    kind: str
    text: str


def echoed(line: str) -> bool:
    """True when `line` opens with the clock and speaker tag the transcript writes."""
    return bool(ECHO.match(line))


def unwrap_nicks(line: str, nicks: Collection[str]) -> str:
    """Replaces `<nick>` with `nick` for known IRC `nicks` (case-insensitive)."""
    clean = sorted({n for n in nicks if n}, key=len, reverse=True)
    if not clean:
        return line
    pattern = re.compile(
        "<(" + "|".join(re.escape(n) for n in clean) + ")>",
        re.IGNORECASE,
    )
    return pattern.sub(r"\1", line)


def restore_nick_case(line: str, nicks: Collection[str]) -> str:
    """Rewrites whole-word matches of known `nicks` to their canonical case, skipping URLs."""
    canonical: dict[str, str] = {}
    for nick in sorted({n for n in nicks if n}, key=len, reverse=True):
        canonical.setdefault(nick.lower(), nick)
    if not canonical:
        return line
    pattern = re.compile(
        rf"({_URL})|(?<![{NICK_CHARS}])("
        + "|".join(re.escape(n) for n in canonical.values())
        + rf")(?![{NICK_CHARS}])",
        re.IGNORECASE,
    )
    return pattern.sub(
        lambda m: (
            m.group(1) if m.group(1) is not None else canonical[m.group(2).lower()]
        ),
        line,
    )


def _is_list(lines: list[str]) -> bool:
    return sum(bool(BULLET.match(x)) and not RULE.fullmatch(x) for x in lines) >= 2


def _unscaffold(line: str, self_nick: str, listed: bool) -> str:
    """`line` without a rule, a bullet of a list reply or the speaker's own `nick: ` prefix."""
    if RULE.fullmatch(line):
        return ""
    if listed:
        line = BULLET.sub("", line, count=1)
    if self_nick:
        line = re.sub(rf"^{re.escape(self_nick)}:\s+", "", line, flags=re.IGNORECASE)
    return line.strip()


def parse_reply(
    text: str,
    max_lines: int = MAX_LINES,
    narration: bool = False,
    nicks: Collection[str] = (),
    self_nick: str = "",
    drop: re.Pattern | None = None,
) -> list[Line]:
    """Sendable lines, at most `max_lines`. A line holding the silence marker never goes
    out; narration goes out only when `narration` is set, and then as written. Lists,
    rules and a leading `self_nick:` are scaffolding, not speech, and a command is
    never said, nor a line `drop` matches."""
    lines = [
        restore_nick_case(
            XML_TAG.sub("", unwrap_nicks(ECHO.sub("", raw.strip()).strip(), nicks)),
            nicks,
        ).strip()
        for raw in text.splitlines()
    ]
    lines = [raw for raw in lines if raw]
    listed = _is_list(lines)
    spoken: list[str] = []
    for raw in lines:
        if SILENCE in raw.lower():
            LOG.debug("outbox drop reason=silence")
            continue
        if NARRATION.match(raw):
            if narration:
                spoken.append(raw)
            else:
                LOG.debug("outbox drop reason=narration")
            continue
        bare = _unscaffold(raw, self_nick, listed)
        if COMMAND.match(bare):
            LOG.info("outbox drop reason=command")
        elif bare and not (drop and drop.match(bare)):
            spoken.append(bare)
    if len(spoken) > max_lines:
        LOG.info(
            "outbox truncate kept=%d dropped=%d", max_lines, len(spoken) - max_lines
        )
    return [Line(SAY, raw) for raw in spoken[:max_lines]]


def delays(
    read_text: str, lines: list[Line], rng: random.Random, pace: Pace
) -> list[float]:
    """Seconds from now per line: the first adds think and read time; each adds typing."""
    lead = rng.uniform(*pace.think) + len(read_text) / pace.read_cps
    times: list[float] = []
    elapsed = 0.0
    for line in lines:
        step = len(line.text) / pace.type_cps + (0 if times else lead)
        elapsed += min(step, MAX_LINE_SECONDS)
        times.append(elapsed)
    return times


def pace(times: list[float], sent_last_hour: int, lines_per_hour: int) -> list[float]:
    """Pushes lines past the hourly allowance later, one interval each; never drops."""
    room = max(0, lines_per_hour - sent_last_hour)
    interval = HOUR / lines_per_hour
    paced: list[float] = []
    for index, moment in enumerate(times):
        moment += max(0, index - room + 1) * interval
        paced.append(max(moment, paced[-1]) if paced else moment)
    return paced


def outbox_epoch(sk: str) -> float:
    """UTC epoch seconds scheduled by an `OUTBOX` sort key (`<iso>#<id>`)."""
    return datetime.fromisoformat(sk.split("#", 1)[0]).timestamp()


def items(
    network: str,
    target: str,
    lines: list[Line],
    times: list[float],
    now: float,
    activity: str | None = None,
    reply_to: str | None = None,
    opener: bool = False,
) -> list[dict]:
    built = []
    for line, moment in zip(lines, times, strict=True):
        item = {
            "sk": outbox_sk(now + moment, uuid.uuid4().hex),
            "network": network,
            "target": target,
            "text": line.text,
            "kind": line.kind,
        }
        if activity:
            item["activity"] = activity
        if reply_to:
            item["reply_to"] = reply_to
        if opener:
            item["opener"] = True
        built.append(item)
    return built
