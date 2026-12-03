"""games"""

import secrets

from brain.commands.parse import known_channel, lowered, new_name, text
from brain.commands.registry import (
    CommandError,
    CommandRegistry,
    Context,
    Post,
    Reply,
)
from brain.game import guide, town
from brain.game.store import game_store
from brain.transport import fold as casefold
from shared.keys import channel_id, split_id

DEFAULT_ROUTE = "game"


def _speaking_route(ctx: Context, route: str) -> str:
    speaking = sorted(n for n, r in ctx.config.routes.items() if r.speaks)
    if route not in speaking:
        raise CommandError(
            f'route "{route}" is not a speaking route; use one of: {", ".join(speaking)}'
        )
    return route


def _channel_name(ctx: Context, chan_id: str) -> str:
    net, name = split_id(chan_id)
    folded = casefold(name)
    for item in ctx.store.channel_items():
        if item["network"] == net and casefold(item["name"]) == folded:
            return item["name"]
    return name or chan_id


def register(registry: CommandRegistry) -> None:
    """Registers `campaign` owner commands onto `registry`."""

    @registry.command("campaign", "list", "", "open and closed campaigns", default=True)
    def list_(ctx: Context) -> list[str]:
        all_campaigns = game_store(ctx.store).campaigns()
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
                open_lines.append(
                    f"{name}: {chan}, route {meta.get('route', 'unknown')}"
                )
        return open_lines + closed_lines

    @registry.command(
        "campaign",
        "show",
        "<name>",
        "show a campaign's details and counts",
        types=(lowered,),
    )
    def show(ctx: Context, name: str) -> list[str]:
        gs = game_store(ctx.store)
        meta = gs.campaign(name)
        if not meta:
            raise CommandError(f'no campaign "{name}"; "campaign list" shows them')
        chan = _channel_name(ctx, meta.get("channel", ""))
        pcs = len(gs.campaign_pcs(name))
        exps = len(gs.expeditions(name))
        journal = len(gs.journal(name, 1000))
        status = f"closed {meta['closed']}" if meta.get("closed") else "open"
        return [
            f"{name} ({status}): {chan}, route {meta.get('route', 'unknown')}, "
            f"town {meta.get('town', 'unknown')}, created {meta.get('created', '?')}",
            f"characters: {pcs}, expeditions: {exps}, journal entries: {journal}",
        ]

    @registry.command(
        "campaign",
        "create",
        "<name> <#chan> [route]",
        "route must speak; default game",
        types=(new_name, known_channel, text),
    )
    def create(ctx: Context, name: str, channel: dict, route: str | None) -> Reply:
        gs = game_store(ctx.store)
        route = _speaking_route(ctx, route or DEFAULT_ROUTE)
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
            raise CommandError(
                f'campaign "{name}" exists; "campaign show {name}" shows it'
            )
        created = ctx.clock.date().isoformat()
        seed = secrets.randbits(32)
        town_name = town.name(seed)
        if not gs.create_campaign(
            name,
            channel_id(channel["network"], channel["name"]),
            route,
            created,
            seed,
            town_name,
        ):
            raise CommandError('campaigns changed; "campaign list" shows them')
        net = channel["network"]
        nick = ctx.store.active_nick(net) or ctx.config.nicks_for(net)[0]
        return Reply(
            [
                f"created campaign {name} on {channel['name']} (route {route}), "
                f"town {town_name}; announced in {channel['name']}"
            ],
            (
                Post(
                    channel["name"],
                    guide.announcement(name, town_name, nick),
                    activity="game",
                    network=channel["network"],
                ),
            ),
        )

    @registry.command(
        "campaign", "close", "<name>", "close and free the channel", types=(lowered,)
    )
    def close(ctx: Context, name: str) -> list[str]:
        gs = game_store(ctx.store)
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

    @registry.command(
        "campaign",
        "delete",
        "<name>",
        "delete a closed campaign and free its name",
        types=(lowered,),
    )
    def delete(ctx: Context, name: str) -> list[str]:
        gs = game_store(ctx.store)
        meta = gs.campaign(name)
        if not meta:
            raise CommandError(f'no campaign "{name}"; "campaign list" shows them')
        if not meta.get("closed"):
            raise CommandError(
                f'campaign "{name}" is still open; run "campaign close {name}" first'
            )
        if not gs.delete_campaign(name):
            raise CommandError('campaigns changed; "campaign list" shows them')
        return [f"deleted campaign {name}"]
