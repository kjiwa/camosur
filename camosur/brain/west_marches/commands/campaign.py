"""West Marches campaigns and their channels"""

import secrets
from datetime import timedelta

from camosur.brain.commands.parse import duration, known_channel, lowered, new_name
from camosur.brain.commands.registry import (
    CommandError,
    CommandRegistry,
    Context,
    Post,
    Reply,
)
from camosur.brain.transport import fold as casefold
from camosur.brain.west_marches import (
    ACTIVITY,
    ROUTE,
    expedition,
    guide,
    speaking_route,
    town,
)
from camosur.brain.west_marches.store import CampaignStore, campaign_store
from camosur.shared.keys import channel_id, split_id


def _require_route(ctx: Context) -> None:
    if speaking_route(ctx.config) is None:
        raise CommandError(f'config has no speaking route "{ROUTE}"')


def _channel_name(ctx: Context, chan_id: str) -> str:
    net, name = split_id(chan_id)
    folded = casefold(name)
    for item in ctx.store.channel_items():
        if item["network"] == net and casefold(item["name"]) == folded:
            return item["name"]
    return name or chan_id


def _list(ctx: Context) -> list[str]:
    all_campaigns = campaign_store(ctx.store).campaigns()
    if not all_campaigns:
        return ["no campaigns"]
    open_lines = []
    closed_lines = []
    for name in sorted(all_campaigns):
        meta = all_campaigns[name]
        chan = _channel_name(ctx, meta.get("channel", ""))
        if meta.get("closed"):
            closed_lines.append(f"{name}: closed {meta['closed']}, was {chan}")
        else:
            open_lines.append(f"{name}: {chan}")
    return open_lines + closed_lines


def _require_campaign(gs: CampaignStore, name: str) -> dict:
    meta = gs.campaign(name)
    if not meta:
        raise CommandError(f'no campaign "{name}"; "campaign list" shows them')
    return meta


def _show(ctx: Context, name: str) -> list[str]:
    gs = campaign_store(ctx.store)
    meta = _require_campaign(gs, name)
    chan = _channel_name(ctx, meta.get("channel", ""))
    pcs = len(gs.campaign_pcs(name))
    exps = len(gs.expeditions(name))
    journal = len(gs.journal(name, 1000))
    status = f"closed {meta['closed']}" if meta.get("closed") else "open"
    return [
        f"{name} ({status}): {chan}, town {meta.get('town', 'unknown')}, "
        f"created {meta.get('created', '?')}, "
        f"idle limit {expedition.idle_text(expedition.idle_limit(meta))}",
        f"characters: {pcs}, expeditions: {exps}, journal entries: {journal}",
    ]


def _require_free(gs: CampaignStore, name: str, channel: dict) -> None:
    """Refuses a channel that already has a campaign, and a name already used."""
    if channel.get("campaign"):
        raise CommandError(
            f"{channel['name']} already has campaign {channel['campaign']}"
        )
    existing = gs.campaign(name)
    if existing:
        if existing.get("closed"):
            raise CommandError(
                f'campaign "{name}" is closed; "campaign show {name}" inspects it or '
                f'"campaign delete {name}" frees the name'
            )
        raise CommandError(f'campaign "{name}" exists; "campaign show {name}" shows it')


def _create(ctx: Context, name: str, channel: dict) -> Reply:
    gs = campaign_store(ctx.store)
    _require_route(ctx)
    _require_free(gs, name, channel)
    created = ctx.clock.date().isoformat()
    seed = secrets.randbits(32)
    town_name = town.name(seed)
    if not gs.create_campaign(
        name,
        channel_id(channel["network"], channel["name"]),
        created,
        seed,
        town_name,
    ):
        raise CommandError('campaigns changed; "campaign list" shows them')
    net = channel["network"]
    nick = ctx.store.active_nick(net) or ctx.config.nicks_for(net)[0]
    return Reply(
        [
            f"created campaign {name} on {channel['name']}, "
            f"town {town_name}; announced in {channel['name']}"
        ],
        (
            Post(
                channel["name"],
                guide.announcement(name, town_name, nick),
                activity=ACTIVITY,
                network=channel["network"],
            ),
        ),
    )


def _pace(ctx: Context, name: str, limit: timedelta) -> list[str]:
    gs = campaign_store(ctx.store)
    _require_campaign(gs, name)
    seconds = int(limit.total_seconds())
    if not seconds:
        raise CommandError("the idle limit must be more than zero")
    gs.set_pace(name, seconds)
    return [
        f"campaign {name}: an expedition ends after "
        f"{expedition.idle_text(seconds)} without a turn"
    ]


def _close(ctx: Context, name: str) -> list[str]:
    gs = campaign_store(ctx.store)
    channel = next(
        (i for i in ctx.store.channel_items() if i.get("campaign") == name), None
    )
    if channel is None:
        if gs.campaign(name).get("closed"):
            raise CommandError(f'campaign "{name}" is already closed')
        raise CommandError(f'no campaign "{name}"; "campaign list" shows them')
    if not gs.close_campaign(
        name,
        channel_id(channel["network"], channel["name"]),
        ctx.clock.date().isoformat(),
    ):
        raise CommandError('campaigns changed; "campaign list" shows them')
    return [f"closed campaign {name} on {channel['name']}"]


def _delete(ctx: Context, name: str) -> list[str]:
    gs = campaign_store(ctx.store)
    meta = _require_campaign(gs, name)
    if not meta.get("closed"):
        raise CommandError(
            f'campaign "{name}" is still open; run "campaign close {name}" first'
        )
    if not gs.delete_campaign(name):
        raise CommandError('campaigns changed; "campaign list" shows them')
    return [f"deleted campaign {name}"]


def register(registry: CommandRegistry) -> None:
    """Registers `campaign` owner commands onto `registry`."""
    registry.command("campaign", "list", "", "open and closed campaigns", default=True)(
        _list
    )
    registry.command(
        "campaign",
        "show",
        "<name>",
        "show a campaign's details and counts",
        types=(lowered,),
    )(_show)
    registry.command(
        "campaign",
        "create",
        "<name> <#chan>",
        "open a campaign on a channel",
        types=(new_name, known_channel),
    )(_create)
    registry.command(
        "campaign",
        "pace",
        "<name> <duration>",
        "set how long an expedition may go without a turn",
        types=(lowered, duration),
    )(_pace)
    registry.command(
        "campaign", "close", "<name>", "close and free the channel", types=(lowered,)
    )(_close)
    registry.command(
        "campaign",
        "delete",
        "<name>",
        "delete a closed campaign and free its name",
        types=(lowered,),
    )(_delete)
