"""playing an expedition by command"""

from collections.abc import Callable
from dataclasses import replace
from random import Random

from margrave import hexmap, rounds, table
from margrave.expedition import ACTIVE, Expedition
from margrave.town import INN_CP

from camosur.brain.commands.parse import text
from camosur.brain.commands.registry import PLAYER, CommandError, Context, Traits
from camosur.brain.west_marches import gm, guide, log_failure, typed
from camosur.brain.west_marches.commands import DND_REGISTRY, PLAY, TEXT, town
from camosur.brain.west_marches.commands.play import (
    bot_nick,
    campaign_of,
    changed,
    my_expedition,
    not_afield,
    refusing,
)
from camosur.brain.west_marches.store import campaign_store

Builder = Callable[[table.Table, str, str], rounds.Act]
InTown = Callable[[Context], list[str]]


def _afield(ctx: Context, campaign: str) -> Expedition | None:
    exp = my_expedition(ctx, campaign)
    return exp if exp is not None and exp.status == ACTIVE else None


def _board(ctx: Context, campaign: str) -> table.Table:
    exp = _afield(ctx, campaign)
    if exp is None:
        raise CommandError(not_afield())
    return table.load(
        campaign_store(ctx.store),
        campaign,
        exp,
        rng=ctx.rng or Random(),
        now=ctx.clock.timestamp(),
        actors=frozenset((ctx.sender,)),
        policy=TEXT,
        on_failure=log_failure,
    )


def _play(ctx: Context, build: Builder, words: str) -> list[str]:
    campaign = campaign_of(ctx)
    board = _board(ctx, campaign)
    with refusing(typed.WordsError):
        act = build(board, ctx.sender, words)
    board, calls = rounds.take_turn(board, ctx.sender, act)
    refused = gm.refusals(calls)
    results = gm.results(calls)
    if not results:
        raise CommandError(refused[0])
    if not table.settle(campaign_store(ctx.store), board, author=bot_nick(ctx)):
        raise CommandError(changed())
    after = guide.after_turn(ctx.store, board, ctx.sender, ctx.config.offline)
    return [*results, *refused, after]


def _handler(build: Builder, in_town: InTown | None) -> Callable[..., list[str]]:
    """Runs the command by itself, or `in_town` for a sender on no expedition; `build`
    stays on it for `typed.parse`."""

    def run(ctx: Context, *words: str | None) -> list[str]:
        if in_town and _afield(ctx, campaign_of(ctx)) is None:
            return in_town(ctx)
        return _play(ctx, build, " ".join(w for w in words if w))

    # A function attribute, which mypy does not model; `typed.parse` reads it.
    run.build = build  # type: ignore[attr-defined]
    return run


def _command(
    name: str,
    args: str,
    summary: str,
    build: Builder,
    traits: Traits,
    in_town: InTown | None = None,
) -> None:
    noun, _, verb = name.partition(" ")
    DND_REGISTRY.command(
        noun,
        verb,
        args,
        summary,
        types=(text,) * len(args.split()),
        audience=PLAYER,
        traits=replace(traits, section=PLAY),
    )(_handler(build, in_town))


_command(
    "go",
    "<dir|home>",
    f"travel one hex {', '.join(hexmap.DIRECTIONS)}, or toward home",
    typed.go,
    Traits(about="travel one hex"),
)
_command(
    "flee",
    "",
    "retreat one hex toward town",
    typed.flee,
    Traits(about="retreat toward town"),
)
_command(
    "explore",
    "[site...]",
    "search the site in the party's hex, one stage at a time",
    typed.explore,
    Traits(about="search the site where the party stands"),
)
_command(
    "attack",
    "<foe> [weapon...]",
    "attack a standing foe, with your first weapon unless you name one",
    typed.attack,
    Traits(about="attack a foe"),
)
_command(
    "cast",
    "<spell> [target...]",
    "cast a spell you know, at one foe or on a party member",
    typed.cast,
    Traits(about="cast a spell"),
)
SHORT_REST = "short rest for you and your hirelings; spends one hit die if you are hurt"
_command(
    "short rest",
    "[dice]",
    SHORT_REST,
    typed.short_rest,
    Traits(about="short rest between fights", label="short rest"),
)
_command("rest", "[dice]", SHORT_REST, typed.short_rest, Traits(hidden=True))


_command(
    "long rest",
    "",
    f"long rest at the inn in town for {INN_CP} cp, or in camp with your hirelings "
    "once per expedition",
    typed.long_rest,
    Traits(about="long rest in camp or at the inn", label="long rest"),
    in_town=town.inn,
)
_command(
    "death save",
    "",
    "the death saving throw of your dying character",
    typed.death_save,
    Traits(about="roll against death at 0 hp", label="death save"),
)
