"""people the bot knows"""

from datetime import datetime

from camosur.brain import activities, identity
from camosur.brain.commands.parse import (
    claimed,
    handle,
    new_handle,
    nick,
    opt_network,
    owner,
    people,
    text,
)
from camosur.brain.commands.parse import mask as mask_arg
from camosur.brain.commands.records import (
    directive_lines,
    ensure_unique_mask,
    mask_ids,
    mask_lines,
    place,
    regard_line,
)
from camosur.brain.commands.registry import CommandError, Context, command
from camosur.brain.config import Owner
from camosur.brain.lines import HUMAN_KINDS
from camosur.brain.transport import display_name as nick_of
from camosur.brain.transport import fold as casefold
from camosur.brain.turn.people import seen_snippet
from camosur.shared.keys import GUEST_PREFIX, MASK, split_id, split_pk

FORGOTTEN = "notes, follow-ups, stats, regard, characters and the lines they said"


def _note(note: dict) -> str:
    channel = f" ({split_id(note['channel'])[1]})" if note.get("channel") else ""
    return f"{note['text']}{channel}"


def _moment(moment: dict) -> str:
    where = split_id(moment["channel"])[1]
    span = f"{moment['first'][5:]}..{moment['last'][5:]}"
    return f"moment: {moment['text']} ({where}, {span})"


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'s' * (count != 1)}"


def label(ctx: Context, found: str) -> str:
    return f"{found} (owner)" if found == owner(ctx) else found


def _seen_line(ctx: Context, found: str) -> str:
    seens = ctx.store.seens(found)
    seen = max(seens.values(), key=lambda s: float(s.get("seen_at", 0)), default={})
    if "seen_at" not in seen:
        return f"{label(ctx, found)}: never seen"
    at = datetime.fromtimestamp(float(seen["seen_at"]), ctx.clock.tzinfo)
    where = f" in {place(seen['channel'])}" if seen.get("channel") else ""
    seen_nick = nick(seen)
    alias = (
        f" as {seen_nick}"
        if seen_nick and casefold(seen_nick) != casefold(found)
        else ""
    )
    return f"{label(ctx, found)}: seen {at:%m-%d %H:%M}{where}{alias}"


@command("person", "list", "", "handles with last seen time and place", default=True)
def list_(ctx: Context) -> list[str]:
    return [_seen_line(ctx, found) for found in sorted(people(ctx))]


@command(
    "person",
    "show",
    "<handle>",
    "masks, directives, notes and follow-ups",
    types=(handle,),
)
def show(ctx: Context, found: str) -> list[str]:
    masks = mask_lines(ctx, found)
    directives = directive_lines(ctx, found)
    notes = ctx.store.notes(found)
    note_lines = [f"style: {_note(n)}" for n in notes["style"]]
    note_lines += [f"life: {_note(n)}" for n in notes["life"]]
    moment_lines = [_moment(m) for m in notes["moments"]]
    followups = [
        f"follow-up due {item['sk'].split('#')[1]}: {item['text']}"
        for item in ctx.store.followups(found, "9999-12-31")
    ]
    counts = ", ".join(
        (
            _plural(len(masks), "mask"),
            _plural(len(directives), "directive"),
            _plural(len(note_lines), "note"),
            _plural(len(moment_lines), "moment"),
            _plural(len(followups), "follow-up"),
        )
    )
    header = f"{label(ctx, found)}: {counts}"
    felt = regard_line(ctx, found)
    regard = [f"regard: {felt}"] if felt else []
    return [
        header,
        *masks,
        *directives,
        *note_lines,
        *moment_lines,
        *followups,
        *regard,
    ]


@command(
    "person",
    "add",
    "<handle> <mask> [network]",
    "create a person; adopts matching guest notes",
    types=(new_handle, mask_arg, text),
)
def add(ctx: Context, new: str, new_mask: str, raw_net: str | None) -> list[str]:
    net = opt_network(ctx, raw_net)
    ensure_unique_mask(ctx, new_mask, new, net)
    claimed(ctx.store.put_mask(new, 1, new_mask, network=net))
    lines = [f"added {new} with mask 1"]
    adopted = _adopt_guests(ctx, new, new_mask)
    if adopted:
        lines.append(f"adopted notes from {adopted} guest{'s' * (adopted != 1)}")
    return lines


def _adopt_guests(ctx: Context, found: str, new_mask: str) -> int:
    """Merges the notes of every guest the mask's user@host matches, then deletes them."""
    userhost = new_mask.partition("!")[2]
    guests = [
        item
        for item in ctx.store.guest_notes()
        if identity.matches(userhost, item["pk"].removeprefix(GUEST_PREFIX))
    ]
    if not guests:
        return 0
    merged = ctx.store.notes(found)
    for guest in guests:
        for kind in merged:
            merged[kind] = merged[kind] + guest.get(kind, [])
    ctx.store.put_notes(found, merged)
    ctx.store.delete_items([{"pk": g["pk"], "sk": g["sk"]} for g in guests])
    return len(guests)


@command(
    "person",
    "rm",
    "<handle>",
    "delete the person and everything stored about them",
    types=(handle,),
)
def rm(ctx: Context, found: str) -> list[str]:
    if found == owner(ctx):
        raise CommandError(
            f'{found} is the owner; "person forget {found}" clears {FORGOTTEN}'
        )
    events = _events_of(ctx, found)
    with ctx.store.transaction():
        removed = [*_forget_lines(ctx, events), *_forget_all(ctx, found)]
        keys = [{"pk": i["pk"], "sk": i["sk"]} for i in ctx.store.person_items(found)]
        keys += [{"pk": MASK, "sk": i["sk"]} for i in mask_ids(ctx, found).values()]
        ctx.store.delete_items(keys)
    return [f"removed {found} and everything stored about them", *removed]


def _events_of(ctx: Context, found: str) -> list[dict]:
    """The stored events whose source resolves to `found` as certain, on each one's network.

    Read before the command's transaction: it scans every kept line.
    """
    by_network: dict[str, tuple[Owner, dict[str, list[str]]]] = {}

    def known(network: str) -> tuple[Owner, dict[str, list[str]]]:
        if network not in by_network:
            masks: dict[str, list[str]] = {}
            for item in ctx.store.mask_items():
                if item.get("network", ctx.config.default_network) == network:
                    masks.setdefault(item["handle"], []).append(item["mask"])
            owned_by = identity.effective_owner(
                ctx.config, ctx.store.runtime(), ctx.store.auth(network), network
            )
            by_network[network] = owned_by, masks
        return by_network[network]

    def is_theirs(event: dict) -> bool:
        network = split_pk(event["pk"])[0]
        owned_by, masks = known(network)
        who = identity.resolve(
            event.get("source", ""),
            owned_by,
            masks,
            {},
            ctx.clock.timestamp(),
            network,
            account=event.get("account"),
        )
        return who == identity.Identity(found, identity.CERTAIN)

    return [
        e
        for e in ctx.store.conversation_events()
        if "!" in e.get("source", "") and not e.get("self") and is_theirs(e)
    ]


def _forget_lines(ctx: Context, events: list[dict]) -> list[str]:
    """Deletes the lines among `events` and each last-seen record that quotes one of them."""
    lines = [e for e in events if e.get("kind") in HUMAN_KINDS]
    ctx.store.delete_items(lines)
    for event in events:
        who = nick_of(event["source"])
        quoted = ctx.store.channel_seen(event["pk"], who).get("text")
        if quoted and quoted == seen_snippet(event.get("text", "")):
            ctx.store.delete_channel_seen(event["pk"], who)
    return [f"deleted {_plural(len(lines), 'line')} they said"] if lines else []


def _forget_all(ctx: Context, found: str) -> list[str]:
    return [
        line
        for activity in activities.activities()
        for line in activity.forget(ctx.store, found)
    ]


@command(
    "person",
    "forget",
    "<handle>",
    f"clear {FORGOTTEN}",
    types=(handle,),
)
def forget(ctx: Context, found: str) -> list[str]:
    events = _events_of(ctx, found)
    with ctx.store.transaction():
        removed = [*_forget_lines(ctx, events), *_forget_all(ctx, found)]
    return [
        f"cleared notes, follow-ups, stats, regard and characters for {found}",
        *removed,
    ]
