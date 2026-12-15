"""Stored records as reply lines, and the checks on them that more than one noun makes."""

from datetime import datetime

from camosur.brain import identity
from camosur.brain.commands.parse import owner, people
from camosur.brain.commands.registry import CommandError, Context
from camosur.brain.transport import fold as casefold


def mask_ids(ctx: Context, found: str) -> dict[int, dict]:
    return {
        int(item["sk"].rpartition("#")[2]): item
        for item in ctx.store.mask_items()
        if item["handle"] == found
    }


def mask_lines(ctx: Context, found: str) -> list[str]:
    out = []
    multi = len(ctx.config.networks) > 1
    if found == owner(ctx):
        for net_name, net in ctx.config.networks.items():
            prefix = f"[{net_name}] " if multi else ""
            out += [
                f"account (config, not editable): {prefix}{a}"
                for a in net.owner_accounts
            ]
            out += [
                f"mask (config, not editable): {prefix}{m}" for m in net.owner_masks
            ]
    masks = mask_ids(ctx, found)
    for i in sorted(masks):
        item = masks[i]
        net_label = f"[{item['network']}] " if multi and item.get("network") else ""
        out.append(f"mask {i}: {net_label}{item['mask']}")
    return out


def ensure_unique_mask(
    ctx: Context, new_mask: str, found: str, network: str | None = None
) -> None:
    """Refuses a mask equal to a stored or owner mask on `network`, or matching another person's SEEN."""
    net = network or ctx.network or ctx.config.default_network
    folded = casefold(new_mask)
    for owner_mask in ctx.config.owner_for(net).masks:
        if casefold(owner_mask) == folded:
            raise CommandError(f'mask "{new_mask}" is already used by {owner(ctx)}')
    for item in ctx.store.mask_items():
        item_net = item.get("network", ctx.config.default_network)
        if item_net == net and casefold(item["mask"]) == folded:
            raise CommandError(f'mask "{new_mask}" is already used by {item["handle"]}')
    for other in sorted(people(ctx) - {found}):
        seen = ctx.store.seen(other, net)
        prefix = seen.get("prefix")
        if prefix and identity.matches(new_mask, prefix):
            raise CommandError(f'mask "{new_mask}" matches where {other} was last seen')


def directive_lines(ctx: Context, found: str) -> list[str]:
    directives = {
        d["sk"].partition("#")[2]: d["text"] for d in ctx.store.directives(found)
    }
    return [f"directive {i}: {directives[i]}" for i in sorted(directives, key=int)]


def clock(moment: datetime, now: datetime) -> str:
    """`HH:MM`, prefixed with the weekday when `moment` is not on `now`'s date."""
    day = "" if moment.date() == now.date() else f"{moment:%a} "
    return f"{day}{moment:%H:%M}"
