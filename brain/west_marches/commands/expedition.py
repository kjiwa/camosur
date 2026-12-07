"""expeditions: list, propose, accept, join, start, leave and end"""

from dataclasses import replace

from brain.commands.parse import number, owner, text
from brain.commands.registry import (
    PLAYER,
    CommandError,
    Context,
    Post,
    Reply,
)
from brain.west_marches import ACTIVITY, expedition, gm, guide, sites, table, town
from brain.west_marches.characters import DEAD, Character
from brain.west_marches.commands import DND_REGISTRY, typed_as, usage
from brain.west_marches.commands.play import (
    campaign_of,
    changed,
    character,
    my_expedition,
    not_afield,
    not_in_one,
    refusing,
)
from brain.west_marches.expedition import (
    ACTIVE,
    DONE,
    PROPOSED,
    Expedition,
    ExpeditionError,
)
from brain.west_marches.store import CampaignStore, campaign_store

NOT_ALLOWED_TO_START = "only the owner or the expedition's leader can start it"


def _id(n: int) -> str:
    return f"{n:04d}"


def _listing() -> str:
    return typed_as("expedition", "list")


def _unknown(n: int) -> str:
    return f'no expedition {n}; "{_listing()}" shows them'


def _member_of(ctx: Context, campaign: str) -> Expedition:
    exp = my_expedition(ctx, campaign)
    if exp is None:
        raise CommandError(not_in_one())
    return exp


def _party_names(gs, campaign: str, exp: Expedition) -> tuple[str, ...]:
    players = (gs.pc(campaign, h).get("name", h) for h in exp.party)
    return (*players, *(f"{c.name} (hired)" for c in expedition.hired(exp)))


@DND_REGISTRY.command(
    "expedition",
    "list",
    "",
    "the proposed and active expeditions",
    default=True,
    audience=PLAYER,
)
def list_(ctx: Context) -> list[str]:
    gs = campaign_store(ctx.store)
    campaign = campaign_of(ctx)
    open_ones = [e for e in gs.expeditions(campaign).values() if e.status != DONE]
    lines = [
        f"{e.id}: {e.goal} [{e.status}] {', '.join(_party_names(gs, campaign, e))}"
        for e in sorted(open_ones, key=lambda e: e.id)
    ]
    return lines or ["no open expeditions"]


def _require_alive(ctx: Context, campaign: str) -> None:
    leader = character(ctx, campaign)
    if leader.status == DEAD:
        raise CommandError(f"{leader.name} is dead")


def _create(
    ctx: Context, campaign: str, goal: str, target: tuple | None = None
) -> Expedition:
    gs = campaign_store(ctx.store)
    others = list(gs.expeditions(campaign).values())
    name = character(ctx, campaign).name
    with refusing(ExpeditionError):
        proposal = expedition.propose("", ctx.sender, goal, others, target, name)
    return gs.create_expedition(campaign, proposal)


def _proposed(created: Expedition, terms: str = "") -> str:
    goal = f"{created.goal}, {terms}" if terms else created.goal
    return (
        f"proposed expedition {created.id}: {goal}; "
        f'others "{typed_as("expedition", "join", int(created.id))}"'
    )


@DND_REGISTRY.command(
    "expedition",
    "propose",
    "<goal...>",
    "propose an expedition and lead it",
    types=(text,),
    audience=PLAYER,
)
def propose(ctx: Context, goal: str) -> list[str]:
    campaign = campaign_of(ctx)
    _require_alive(ctx, campaign)
    return [_proposed(_create(ctx, campaign, goal))]


@DND_REGISTRY.command(
    "expedition",
    "accept",
    "<1-3>",
    "take a contract from the board and lead its expedition",
    types=(number,),
    audience=PLAYER,
)
def accept(ctx: Context, n: int) -> list[str]:
    campaign = campaign_of(ctx)
    _require_alive(ctx, campaign)
    contracts = table.contracts(ctx.store, campaign)
    if not 1 <= n <= len(contracts):
        raise CommandError(
            "no contract on the board with that number; "
            f'"{typed_as("board")}" lists them'
        )
    contract = contracts[n - 1]
    created = _create(ctx, campaign, contract.goal, contract.hex)
    terms = town.terms(table.srd(), contract.hex)
    start_ = typed_as("expedition", "start")
    return [f'{_proposed(created, terms)}, then the leader runs "{start_}"']


@DND_REGISTRY.command(
    "expedition",
    "join",
    "<id>",
    "join a proposed expedition",
    types=(number,),
    audience=PLAYER,
)
def join(ctx: Context, n: int) -> list[str]:
    gs = campaign_store(ctx.store)
    campaign = campaign_of(ctx)
    name = character(ctx, campaign).name
    exp = gs.expedition(campaign, _id(n))
    if exp is None:
        raise CommandError(_unknown(n))
    others = [e for e in gs.expeditions(campaign).values() if e.id != exp.id]
    with refusing(ExpeditionError):
        joined = expedition.join(exp, ctx.sender, others, name)
    if not gs.save_expedition(campaign, joined, {}):
        raise CommandError(changed())
    return [f"{name} joined expedition {exp.id}"]


@DND_REGISTRY.command(
    "expedition",
    "leave",
    "",
    "leave your expedition; after the start you return to town with no xp from it",
    audience=PLAYER,
)
def leave(ctx: Context) -> list[str]:
    campaign = campaign_of(ctx)
    exp = _member_of(ctx, campaign)
    me = character(ctx, campaign)
    if exp.status == ACTIVE:
        _leave_active(ctx, campaign, exp)
        return [
            f"{me.name} left expedition {exp.id} and is back in town with no xp from it"
        ]
    with refusing(ExpeditionError):
        left = expedition.leave(exp, ctx.sender, ctx.clock.timestamp())
    refunded = town.refund(me, len(expedition.hired_by(exp, ctx.sender)))
    if not campaign_store(ctx.store).save_expedition(
        campaign, left, {ctx.sender: refunded}
    ):
        raise CommandError(changed())
    return [f"{me.name} left expedition {exp.id}"]


def _bot_nick(ctx: Context) -> str:
    net = ctx.network or ctx.config.default_network
    return ctx.store.active_nick(net) or ctx.config.nicks_for(net)[0]


def _leave_active(ctx: Context, campaign: str, exp: Expedition) -> None:
    gs = campaign_store(ctx.store)
    now = ctx.clock.timestamp()
    home = {ctx.sender: replace(character(ctx, campaign), expedition=None)}
    with ctx.store.transaction():
        if exp.party == (ctx.sender,):
            mine = expedition.hirelings_of(exp, frozenset((ctx.sender,)))
            empty = replace(expedition.drop_hirelings(exp, mine), party=(), leader="")
            saved = gs.save_expedition(campaign, empty, home)
            if saved:
                table.bring_home(ctx.store, campaign, empty, now, author=_bot_nick(ctx))
        else:
            saved = gs.save_expedition(
                campaign, expedition.leave(exp, ctx.sender, now), home
            )
    if not saved:
        raise CommandError(changed())


def _proposed_for_start(ctx: Context, campaign: str, n: int | None) -> Expedition:
    gs = campaign_store(ctx.store)
    if n is not None:
        exp = gs.expedition(campaign, _id(n))
        if exp is None:
            raise CommandError(_unknown(n))
        return exp
    mine = my_expedition(ctx, campaign)
    if mine is not None and mine.status == PROPOSED:
        return mine
    proposed = [e for e in gs.expeditions(campaign).values() if e.status == PROPOSED]
    if len(proposed) == 1:
        return proposed[0]
    if not proposed:
        raise CommandError(
            f'no proposed expeditions; "{usage("expedition", "propose")}" makes one'
        )
    raise CommandError(
        "multiple proposed expeditions; "
        f'use "{typed_as("expedition", "start", "<id>")}"'
    )


@DND_REGISTRY.command(
    "expedition",
    "start",
    "[id]",
    "start a proposed expedition",
    types=(number,),
    audience=PLAYER,
)
def start(ctx: Context, n: int | None = None) -> Reply:
    campaign = campaign_of(ctx)
    exp = _proposed_for_start(ctx, campaign, n)
    if ctx.sender not in (owner(ctx), exp.leader):
        raise CommandError(NOT_ALLOWED_TO_START)
    gs = campaign_store(ctx.store)
    _require_uncleared_target(gs, campaign, exp)
    pcs = {
        handle: Character.from_item(item)
        for handle, item in gs.campaign_pcs(campaign).items()
        if handle in exp.party
    }
    with refusing(ExpeditionError):
        active, away = expedition.start(exp, pcs, ctx.clock.timestamp())
    if not gs.save_expedition(campaign, active, away):
        raise CommandError(_blocked(ctx, campaign))
    meta = gs.campaign(campaign)
    channel = next(
        (i["name"] for i in ctx.store.channel_items() if i.get("campaign") == campaign),
        "",
    )
    posts = (
        (
            Post(
                channel,
                guide.expedition_started(
                    active,
                    meta.get("town", "town"),
                    _party_names(gs, campaign, active),
                    guide.target_line(gs, campaign, active),
                    ctx.config.offline,
                ),
                activity=ACTIVITY,
            ),
        )
        if channel
        else ()
    )
    return Reply([f"expedition {exp.id} started"], posts)


def _require_uncleared_target(
    gs: CampaignStore, campaign: str, exp: Expedition
) -> None:
    """Another expedition can clear a contract's site while it waits to start."""
    if exp.target is None or not sites.cleared(gs.hexes(campaign).get(exp.target)):
        return
    name = sites.site(gs.campaign(campaign)["seed"], *exp.target).name
    raise CommandError(
        f'the {name} is already cleared; "{typed_as("expedition", "leave")}", '
        f'then "{typed_as("board")}"'
    )


def _blocked(ctx: Context, campaign: str) -> str:
    running = gm.active(ctx.store, campaign)
    if running is None:
        return changed()
    return f'expedition {running.id} is active; "{_listing()}" shows it'


@DND_REGISTRY.command(
    "expedition",
    "end",
    "",
    "end the active expedition; the party returns to town with its xp",
    audience=PLAYER,
)
def end(ctx: Context) -> list[str]:
    is_owner = ctx.sender == owner(ctx)
    campaign = campaign_of(ctx)
    exp = my_expedition(ctx, campaign)
    if exp is None and is_owner:
        exp = gm.active(ctx.store, campaign)
    if exp is None:
        raise CommandError(not_afield())
    if exp.status != ACTIVE:
        raise CommandError(
            f"expedition {exp.id} has not started; "
            f'"{typed_as("expedition", "leave")}" leaves it'
        )
    if not table.bring_home(
        ctx.store, campaign, exp, ctx.clock.timestamp(), author=_bot_nick(ctx)
    ):
        raise CommandError(f'expedition {exp.id} changed; "{_listing()}" shows it')
    ended = campaign_store(ctx.store).expedition(campaign, exp.id)
    return [
        f"expedition {exp.id} ended; the party is back in town",
        expedition.summary(table.srd(), ended),
    ]
