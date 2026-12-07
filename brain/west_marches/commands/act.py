"""playing an expedition by command"""

from random import Random

from brain.commands.parse import text
from brain.commands.registry import PLAYER, CommandError, Context, Traits
from brain.west_marches import gm, guide, rounds, table, typed
from brain.west_marches.commands import DND_REGISTRY
from brain.west_marches.commands.play import (
    CHANGED,
    campaign_of,
    my_expedition,
    refusing,
)
from brain.west_marches.expedition import ACTIVE

NOT_AFIELD = 'you are in no active expedition; "!dnd expedition list" shows them'


def _board(ctx: Context, campaign: str) -> table.Table:
    exp = my_expedition(ctx, campaign)
    if exp is None or exp.status != ACTIVE:
        raise CommandError(NOT_AFIELD)
    return table.load(
        ctx.store,
        campaign,
        exp,
        ctx.rng or Random(),
        ctx.clock.timestamp(),
        frozenset((ctx.sender,)),
    )


def _play(ctx: Context, noun: str, words: str) -> list[str]:
    campaign = campaign_of(ctx)
    board = _board(ctx, campaign)
    with refusing(typed.WordsError):
        act = typed.parse(board, ctx.sender, noun, words)
    board, calls = rounds.take_turn(board, ctx.sender, act)
    refused = [c.line.removeprefix("error: ") for c in calls if not c.ok]
    results = gm.results(calls)
    if not results:
        raise CommandError(refused[0])
    if not table.save(ctx.store, board):
        raise CommandError(CHANGED)
    after = guide.next_step(ctx.store, campaign, ctx.sender, ctx.config.offline)
    return [*results, *refused, after]


def _words(*words: str | None) -> str:
    return " ".join(w for w in words if w)


@DND_REGISTRY.command(
    "explore",
    "",
    "",
    "search the site in the party's hex, one stage at a time",
    audience=PLAYER,
    traits=Traits(about="search the site where the party stands"),
)
def explore(ctx: Context) -> list[str]:
    return _play(ctx, "explore", "")


@DND_REGISTRY.command(
    "attack",
    "",
    "<foe> [weapon...]",
    "attack a standing foe, with your first weapon unless you name one",
    types=(text, text),
    audience=PLAYER,
    traits=Traits(about="attack a foe"),
)
def attack(ctx: Context, foe: str, weapon: str | None) -> list[str]:
    return _play(ctx, "attack", _words(foe, weapon))


@DND_REGISTRY.command(
    "cast",
    "",
    "<spell> [target...]",
    "cast a spell you know, at one foe or on a party member",
    types=(text, text),
    audience=PLAYER,
    traits=Traits(about="cast a spell"),
)
def cast(ctx: Context, first: str, rest: str | None) -> list[str]:
    return _play(ctx, "cast", _words(first, rest))


@DND_REGISTRY.command(
    "rest",
    "",
    "[dice]",
    "short rest for you and your hirelings; spends one hit die if you are hurt",
    types=(text,),
    audience=PLAYER,
    traits=Traits(about="short rest between fights"),
)
def rest(ctx: Context, dice: str | None) -> list[str]:
    return _play(ctx, "rest", _words(dice))
