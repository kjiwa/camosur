"""answer the review's checks and read its summary"""

import re

from brain.chat import chattiness
from brain.chat.chattiness import channel_level
from brain.commands.parse import number
from brain.commands.registry import CommandError, Context, command
from brain.review import calibrate
from brain.review.case import build_case
from brain.review.properties import LABELS
from brain.transport import fold as casefold

LINK_SECONDS = 3600
RUN_KEY = re.compile(r"review/(?P<run>\d{4}-\d{2}-\d{2}T\d{4}Z)/report\.html")


@command("review", "summary", "", "latest review summary", default=True)
def summary(ctx: Context) -> list[str]:
    line = ctx.store.runtime().get("review_summary")
    if not line:
        return ["no review has run yet"]
    return [line, _page(ctx)]


def _page(ctx: Context) -> str:
    key = ctx.store.runtime().get("review_report", "")
    if not key:
        return "no review page: that run came before pages were written"
    run = RUN_KEY.fullmatch(key)
    if not run:
        return "no review page: the stored report key is not a run page"
    link = ctx.links.review_page(run["run"], LINK_SECONDS)
    return link or "no review page: the status page is not configured"


@command("review", "yes", "<n>", "save a check as a slip", types=(number,))
def yes(ctx: Context, check: int) -> list[str]:
    flag = _open_check(ctx, check)
    name = f"review-{flag['run']}-check-{check}"
    case_id = ctx.store.add_case(name, build_case(flag, name))
    ctx.store.update_flag(flag["id"], {"status": calibrate.SLIP, "case": case_id})
    return [f"saved as case {case_id}; {_agreement(ctx, flag, 'yes')}"]


@command("review", "no", "<n>", "dismiss a check", types=(number,))
def no(ctx: Context, check: int) -> list[str]:
    flag = _open_check(ctx, check)
    ctx.store.update_flag(flag["id"], {"status": "no"})
    return [f"not saved; {_agreement(ctx, flag, 'no')}"]


def _open_check(ctx: Context, check: int) -> dict:
    """The unanswered check numbered `check`; a check's number is its flag's id."""
    for flag in ctx.store.flags():
        if flag["id"] == check and flag.get("status") == calibrate.CHECK:
            return flag
    raise CommandError(f'no open check {check}; "review" shows the latest run')


def _agreement(ctx: Context, flag: dict, owner_verdict: str) -> str:
    """Records the answer and says how often the judge has agreed with the owner."""
    name = flag["property"]
    ctx.store.add_answer(name, flag["judge_verdict"], owner_verdict)
    rate = calibrate.agreement(name, ctx.store.answers(), ctx.config.review.trust)
    return f"{LABELS[name]}: judge agrees {rate.agree}/{rate.answers}"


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
