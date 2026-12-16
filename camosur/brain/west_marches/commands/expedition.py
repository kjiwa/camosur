"""expeditions: list, propose, accept, join, start, leave and end"""

from margrave import expedition, roster, table, town
from margrave.expedition import ACTIVE, DONE, PROPOSED, Expedition, ExpeditionError
from margrave.roster import RosterError

from camosur.brain.commands.parse import number, owner, text
from camosur.brain.commands.registry import (
    PLAYER,
    CommandError,
    Context,
    Post,
    Reply,
)
from camosur.brain.west_marches import ACTIVITY, gm, guide
from camosur.brain.west_marches.commands import DND_REGISTRY, TEXT, typed_as, usage
from camosur.brain.west_marches.commands.play import (
    bot_nick,
    campaign_of,
    changed,
    character,
    my_expedition,
    not_afield,
    not_in_one,
    refusing,
)
from camosur.brain.west_marches.store import campaign_store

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


def _create(
    ctx: Context, campaign: str, goal: str, target: tuple | None = None
) -> Expedition:
    character(ctx, campaign)  # refuses a player with no character in the game's words
    with refusing(ExpeditionError, RosterError):
        return roster.propose(
            campaign_store(ctx.store),
            campaign,
            ctx.sender,
            goal,
            target=target,
            policy=TEXT,
        )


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
    return [_proposed(_create(ctx, campaign_of(ctx), goal))]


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
    with refusing(RosterError):
        roster.require_alive(character(ctx, campaign))
    contracts = table.contracts(campaign_store(ctx.store), campaign)
    if not 1 <= n <= len(contracts):
        raise CommandError(
            "no contract on the board with that number; "
            f'"{typed_as("board")}" lists them'
        )
    contract = contracts[n - 1]
    created = _create(ctx, campaign, contract.goal, contract.hex)
    terms = town.terms(contract.hex)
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
    with refusing(ExpeditionError):
        saved = roster.join(gs, campaign, exp, ctx.sender)
    if not saved:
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
    with refusing(ExpeditionError):
        saved = roster.leave(
            campaign_store(ctx.store),
            campaign,
            exp,
            ctx.sender,
            now=ctx.clock.timestamp(),
            author=bot_nick(ctx),
            policy=TEXT,
        )
    if not saved:
        raise CommandError(changed())
    if exp.status == ACTIVE:
        return [
            f"{me.name} left expedition {exp.id} and is back in town with no xp from it"
        ]
    return [f"{me.name} left expedition {exp.id}"]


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
    with refusing(ExpeditionError, RosterError):
        active = roster.start(gs, campaign, exp, now=ctx.clock.timestamp(), policy=TEXT)
    if active is None:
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
    if is_owner and (exp is None or exp.status != ACTIVE):
        exp = gm.active(ctx.store, campaign) or exp
    if exp is None:
        raise CommandError(not_afield())
    if exp.status != ACTIVE:
        raise CommandError(
            f"expedition {exp.id} has not started; "
            f'"{typed_as("expedition", "leave")}" leaves it'
        )
    if not table.bring_home(
        campaign_store(ctx.store),
        campaign,
        exp,
        now=ctx.clock.timestamp(),
        author=bot_nick(ctx),
        policy=TEXT,
    ):
        raise CommandError(f'expedition {exp.id} changed; "{_listing()}" shows it')
    ended = campaign_store(ctx.store).expedition(campaign, exp.id)
    assert ended is not None  # `bring_home` just saved it
    return [
        f"expedition {exp.id} ended; the party is back in town",
        expedition.summary(ended),
    ]
