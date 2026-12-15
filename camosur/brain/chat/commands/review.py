"""answer the review's checks and list the open ones"""

import re
import time

from camosur.brain.chat import chattiness
from camosur.brain.chat.chattiness import channel_level
from camosur.brain.commands.parse import number
from camosur.brain.commands.registry import CommandError, Context, command
from camosur.brain.review import answer, calibrate, digest
from camosur.brain.review.digest import Item
from camosur.brain.transport import fold as casefold

LINK_SECONDS = 3600
RUN_KEY = re.compile(r"review/(?P<run>\d{4}-\d{2}-\d{2}T\d{4}Z)/report\.html")


@command("review", "summary", "", "open checks and the review page link", default=True)
def summary(ctx: Context) -> list[str]:
    runtime = ctx.store.runtime()
    facts = runtime.get("review_facts")
    if not facts:
        return ["no review has run yet"]
    flags = ctx.store.flags()
    link = _link(ctx)
    if link:
        ctx.store.update_runtime({"review_link_until": time.time() + LINK_SECONDS})
    return [
        digest.ascii_only(line)
        for line in (
            _header(facts, flags),
            *(digest.check(c) for c in _open_items(flags, facts["run"])),
            link or _no_page(ctx),
        )
    ]


def _header(facts: dict, flags: list[dict]) -> str:
    latest = [f for f in flags if f.get("run") == facts["run"]]
    slips = sum(f["status"] == calibrate.SLIP for f in latest)
    checks = sum(f["status"] == calibrate.CHECK for f in latest)
    return digest.header(
        facts["run"], facts["hours"], facts["bot_lines"], slips, checks
    )


def _open_items(flags: list[dict], latest: str) -> list[Item]:
    """Every open check, oldest first; one from an earlier run carries its date."""
    return [
        Item(
            f["property"],
            f["channel"],
            f["time"][-5:] if f.get("run") == latest else f["time"],
            f["id"],
        )
        for f in flags
        if f.get("status") == calibrate.CHECK
    ]


def _link(ctx: Context) -> str | None:
    """The signed review page link, or None when `_no_page` says why there is none."""
    run = _run_key(ctx)
    return ctx.links.review_page(run, LINK_SECONDS) if run else None


def _run_key(ctx: Context) -> str | None:
    key = ctx.store.runtime().get("review_report", "")
    match = RUN_KEY.fullmatch(key)
    return match["run"] if match else None


def _no_page(ctx: Context) -> str:
    key = ctx.store.runtime().get("review_report", "")
    if not key:
        return "no review page: that run came before pages were written"
    if not _run_key(ctx):
        return "no review page: the stored report key is not a run page"
    return "no review page: the status page is not configured"


@command("review", "yes", "<n>", "save a check as a slip", types=(number,))
def yes(ctx: Context, check: int) -> list[str]:
    return [answer.settle(ctx.store, ctx.config, check, "yes")]


@command("review", "no", "<n>", "dismiss a check", types=(number,))
def no(ctx: Context, check: int) -> list[str]:
    return [answer.settle(ctx.store, ctx.config, check, "no")]


@command(
    "review",
    "undo",
    "<n>",
    "revert a move the review made and pin the channel",
    types=(number,),
)
def undo(ctx: Context, move: int) -> list[str]:
    knob = ctx.store.knob(move)
    if knob is None:
        raise CommandError(f'no move {move}; "review" shows the latest run')
    if knob["source"] != "review":
        raise CommandError(
            f'move {move} was your own "channel set"; set the level you want with "channel set"'
        )
    if knob["undone"]:
        raise CommandError(f"move {move} was already undone")
    network, name = knob["network"], knob["channel"]
    _require_level(ctx, knob)
    with ctx.store.transaction():
        ctx.store.put_channel(network, name, {"chattiness": knob["old"]})
        ctx.store.pin_channel(network, name, True)
        ctx.store.undo_knob(move)
    return [
        f"{name} back to {chattiness.NAMES[knob['old']]} and pinned; "
        f'"channel set {name} auto" lets it tune again'
    ]


def _require_level(ctx: Context, knob: dict) -> None:
    """Refuses to put back a level the channel has since left."""
    name = knob["channel"]
    item = next(
        (
            i
            for i in ctx.store.channel_items()
            if i["network"] == knob["network"] and casefold(i["name"]) == casefold(name)
        ),
        None,
    )
    if item is None:
        return
    current = channel_level(item, ctx.config)
    if current != knob["new"]:
        raise CommandError(
            f"{name} is at {chattiness.NAMES[current]} now, not "
            f'{chattiness.NAMES[knob["new"]]}; "channel set {name} <level>" sets it'
        )
