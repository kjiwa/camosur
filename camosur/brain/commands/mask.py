"""how a person is recognized"""

from camosur.brain.commands.parse import (
    claimed,
    editable_handle,
    handle,
    handles,
    mask,
    number,
    opt_network,
    text,
)
from camosur.brain.commands.records import ensure_unique_mask, mask_ids, mask_lines
from camosur.brain.commands.registry import CommandError, Context, command


@command(
    "mask",
    "list",
    "[handle]",
    "masks, for everyone or one person",
    types=(handle,),
    default=True,
)
def list_(ctx: Context, one: str | None) -> list[str]:
    out = [f"{h} {line}" for h in handles(ctx, one) for line in mask_lines(ctx, h)]
    return out or ["no masks"]


@command(
    "mask",
    "add",
    "<handle> <mask> [network]",
    "add a mask",
    types=(editable_handle, mask, text),
)
def add(ctx: Context, found: str, new_mask: str, raw_net: str | None) -> list[str]:
    net = opt_network(ctx, raw_net)
    ensure_unique_mask(ctx, new_mask, found, net)
    mask_id = max(mask_ids(ctx, found), default=0) + 1
    claimed(ctx.store.put_mask(found, mask_id, new_mask, network=net))
    return [f"added mask {mask_id} for {found}"]


@command(
    "mask", "rm", "<handle> <id>", "remove a mask", types=(editable_handle, number)
)
def rm(ctx: Context, found: str, mask_id: int) -> list[str]:
    masks = mask_ids(ctx, found)
    if mask_id not in masks:
        raise CommandError(
            f'no mask {mask_id} for {found}; "person show {found}" lists ids'
        )
    if len(masks) == 1:
        raise CommandError(
            f'{found} has one mask; "person rm {found}" deletes the person'
        )
    ctx.store.delete_mask(found, mask_id)
    return [f"removed mask {mask_id} for {found}"]
