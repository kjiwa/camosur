"""Prints stored conversation as an irssi-style transcript, read-only.

Usage: python -m scripts.transcript <#channel | nick | ctcp | drops | flags | case <id> --name <slug>>
       [--since 24h] [--network efnet] [--db camosur.db] [--tz <zone>]
Views, options and output format are in the README.
"""

import argparse
import json
import shutil
import sqlite3
import sys
import textwrap
import time
from collections.abc import Sequence
from datetime import UTC, datetime, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from camosur.brain.review.case import build_case
from camosur.brain.review.load import open_db, parse_since
from camosur.irc import casefold, nick_of
from camosur.shared.events import ACT, SAY
from camosur.shared.keys import (
    CTCP_PREFIX,
    DROPPED_PREFIX,
    EVENT_PREFIX,
    SELF,
    TURN_PREFIX,
    chan_pk,
    iso,
    net_pk,
    priv_pk,
)
from camosur.shared.sqlite import Db

DB_PATH = "camosur.db"
NETWORK = "efnet"
DEFAULT_SINCE = "24h"
FLAG_PREFIX = "FLAG#"
MEMBERSHIP_ACTIONS = {"JOIN": "joined", "PART": "left", "QUIT": "quit"}
MIN_WIDTH = 20
STAMP_WIDTH = 6


def view_key(network: str, name: str) -> tuple[str, str]:
    """The partition key and sort-key prefix that hold the named view on `network`."""
    if name == "ctcp":
        return net_pk(network), CTCP_PREFIX
    if name == "drops":
        return SELF, DROPPED_PREFIX
    if name.startswith(("#", "&", "+", "!")):
        return chan_pk(network, casefold(name)), EVENT_PREFIX
    return priv_pk(network, casefold(name)), EVENT_PREFIX


def fetch(db: Db, pk: str, prefix: str, since_iso: str) -> list[dict]:
    """Every item of `pk` from `since_iso` on, oldest first."""
    return db.between(pk, f"{prefix}{since_iso}", f"{prefix}~")


def ascii_safe(text: str) -> str:
    escaped = text.encode("ascii", "backslashreplace").decode()
    return "".join(ch if " " <= ch < "\x7f" else "?" for ch in escaped)


def moment(item: dict) -> datetime:
    stamp = datetime.strptime(item["sk"].split("#")[1], "%Y-%m-%dT%H:%M:%S.%fZ")
    return stamp.replace(tzinfo=UTC)


def membership(item: dict, nick: str, action: str) -> str:
    host = item["source"].partition("!")[2]
    reason = f" ({item['text']})" if item.get("text") else ""
    return f"-!- {nick} [{host}] has {action}{reason}"


def event_text(item: dict) -> str:
    kind = item.get("kind")
    nick = nick_of(item.get("source", ""))
    text = item.get("text") or ""
    if kind == SAY:
        return f"<{nick}> {text}"
    if kind == ACT:
        return f"* {nick} {text}"
    if action := MEMBERSHIP_ACTIONS.get(kind):
        return membership(item, nick, action)
    return notice_text(item, nick, text)


def notice_text(item: dict, nick: str, text: str) -> str:
    """The line for an event that is neither speech nor a membership change."""
    kind = item.get("kind")
    if kind == "NICK":
        return f"-!- {nick} is now known as {item['new_nick']}"
    if kind == "KICK":
        reason = f" ({text})" if text else ""
        return f"-!- {item['target']} was kicked by {nick}{reason}"
    if kind == "TOPIC":
        return f"-!- {nick} changed the topic to: {text}"
    return f"-!- {kind} {nick} {text}".rstrip()


def entry_text(item: dict) -> str:
    if item["sk"].startswith(DROPPED_PREFIX):
        return f"[dropped] {item['text']}"
    if item.get("command"):
        return (
            f"ctcp {item['command']} from {nick_of(item['source'])} "
            f"to {item.get('target', '?')}"
        )
    return event_text(item)


def wrap(stamp: str, text: str, width: int) -> list[str]:
    """`text` wrapped to `width`; its first line starts with `stamp`, the rest are indented."""
    indent = " " * STAMP_WIDTH
    lines: list[str] = []
    for number, segment in enumerate(ascii_safe(part) for part in text.split("\n")):
        lead = stamp if number == 0 else indent
        lines += textwrap.wrap(
            segment,
            max(width, MIN_WIDTH),
            initial_indent=lead,
            subsequent_indent=indent,
        ) or [lead.rstrip()]
    return lines


def replies_by_anchor(turns: Sequence[dict]) -> dict[str, dict]:
    """The turns that spoke, by the sort key of the newest line each one heard."""
    return {t["anchor_sk"]: t for t in turns if t.get("said") and t.get("anchor_sk")}


def render(
    items: list[dict], zone: tzinfo | None, width: int, turns: Sequence[dict] = ()
) -> list[str]:
    """The transcript lines, with a day line before the first entry and at each local date change.
    Each self line carries the action of the turn that said it."""
    anchored = replies_by_anchor(turns)
    action, left = "", 0
    lines: list[str] = []
    day = None
    for item in items:
        local = moment(item).astimezone(zone)
        if local.date() != day:
            day = local.date()
            lines.append(f"--- {local:%Y-%m-%d %a}")
        text = entry_text(item)
        if item.get("self") and left:
            text += f" -- action={action}"
            left -= 1
        elif turn := anchored.get(item["sk"]):
            action, left = turn["action"], turn["said"]
        lines += wrap(f"{local:%H:%M} ", text, width)
    return lines


def explain(error: Exception, path: str) -> str:
    if isinstance(error, FileNotFoundError):
        return (
            f"{path} not found; restore a copy with "
            f"litestream restore -o {path} s3://<data bucket>/camosur.db"
        )
    return f"{error}; check that {path} is a restored camosur database"


def render_flags(db: Db) -> list[str]:
    items = db.between(SELF, FLAG_PREFIX, f"{FLAG_PREFIX}~")
    return [
        ascii_safe(
            f"{item['id']}  {item.get('time', '?')}  {item.get('channel', '?')}  {item.get('note', '')}"
        )
        for item in items
    ]


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m scripts.transcript",
        description="Print stored conversation as an irssi-style transcript.",
    )
    ap.add_argument(
        "view",
        help="#channel, a nick for a private conversation, ctcp, drops, flags or case",
    )
    ap.add_argument("flag_id", nargs="?", help="flag id (with view 'case')")
    ap.add_argument("--name", help="case slug (with view 'case')")
    ap.add_argument(
        "--since", default=DEFAULT_SINCE, help="30m, 24h or 7d (default 24h)"
    )
    ap.add_argument("--network", default=NETWORK, help="IRC network (default efnet)")
    ap.add_argument(
        "--db", default=DB_PATH, help="SQLite database (default camosur.db)"
    )
    ap.add_argument("--tz", help="IANA zone for times (default: this machine's)")
    return ap


def fail(message: str) -> int:
    print(f"transcript: {message}", file=sys.stderr)
    return 1


def _run_flags(db_path: str) -> int:
    try:
        lines = render_flags(open_db(db_path))
    except (OSError, sqlite3.Error) as error:
        return fail(explain(error, db_path))
    try:
        for line in lines:
            print(line)
    except BrokenPipeError:
        pass
    return 0


def _run_case(db_path: str, raw_id: str | None, slug: str | None) -> int:
    if not raw_id or not raw_id.isdigit():
        return fail("usage: python -m scripts.transcript case <id> --name <slug>")
    if not slug:
        return fail("case requires --name <slug>")
    try:
        item = open_db(db_path).get(SELF, f"{FLAG_PREFIX}{int(raw_id):04d}")
    except (OSError, sqlite3.Error) as error:
        return fail(explain(error, db_path))
    if item is None:
        return fail(f"no flag {raw_id}")
    print(json.dumps(build_case(item, slug), indent=2))
    return 0


def main(argv: list[str], now: float | None = None) -> int:
    args = parser().parse_args(argv[1:])
    if args.view == "flags":
        return _run_flags(args.db)
    if args.view == "case":
        return _run_case(args.db, args.flag_id, args.name)
    epoch = time.time() if now is None else now
    try:
        since = parse_since(args.since)
        zone = ZoneInfo(args.tz) if args.tz else None
    except ValueError as error:
        return fail(str(error))
    except ZoneInfoNotFoundError:
        return fail(
            f"--tz {args.tz!r} is not a known time zone; use a name like America/New_York"
        )
    pk, prefix = view_key(args.network, args.view)
    try:
        db = open_db(args.db)
        start = iso(epoch - since.total_seconds())
        items = fetch(db, pk, prefix, start)
        turns = fetch(db, pk, TURN_PREFIX, start)
    except (OSError, sqlite3.Error) as error:
        return fail(explain(error, args.db))
    width = shutil.get_terminal_size().columns
    try:
        for line in render(items, zone, width, turns):
            print(line)
    except BrokenPipeError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
