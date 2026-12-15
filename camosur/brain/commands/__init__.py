"""Owner commands sent as private messages; importing a noun module registers its commands."""

from collections.abc import Callable
from datetime import datetime
from random import Random
from typing import NamedTuple

# isort: off
# The order of these imports is the order `help` lists the nouns.
from camosur.brain.commands import person, mask, channel, budget, status  # noqa: F401
from camosur.brain.commands import help  # noqa: F401

# isort: on
from camosur.brain.commands.parse import convert, split
from camosur.brain.commands.registry import (
    OWNER,
    OWNER_REGISTRY,
    PLAYER,
    CommandError,
    CommandRegistry,
    Context,
    Post,
    Reply,
    ascii_lines,
)
from camosur.brain.config import Config
from camosur.brain.links import Links
from camosur.brain.store import Store
from camosur.brain.transport import fold as casefold
from camosur.shared.config import s3_target
from camosur.shared.keys import split_pk

for _noun in ("channel", "person", "mask", "budget", "status"):
    OWNER_REGISTRY.set_section(_noun, "Core")


class Result(NamedTuple):
    """`noun` and `verb` come from the registry, `unknown` when no command matched."""

    noun: str
    verb: str
    ok: bool
    lines: list[str]
    posts: tuple[Post, ...] = ()


def run_in(
    registry: CommandRegistry,
    store: Store,
    config: Config,
    now: datetime,
    text: str,
    sender: str | None = None,
    channel_pk: str | None = None,
    network: str | None = None,
    rng: Random | None = None,
) -> Result:
    owner = casefold(config.owner_handle)
    sender = casefold(sender or config.owner_handle)
    try:
        command, rest = registry.lookup(text, OWNER if sender == owner else PLAYER)
    except CommandError as error:
        return Result("unknown", "unknown", False, ascii_lines(str(error)))
    if command.owner_only and sender != owner:
        return Result(
            command.noun,
            command.verb,
            False,
            ascii_lines(f"only the owner can run {registry.usage_of(command)}"),
        )
    effective_network = network or (
        split_pk(channel_pk)[0] if channel_pk else config.default_network
    )
    ctx = Context(
        store,
        config,
        now,
        Links(
            config.pages,
            config.aws.region,
            _local_key(store, config),
            down=bool(config.pages_down),
        ),
        sender,
        channel_pk,
        effective_network,
        rng=rng,
    )
    try:
        outcome = command.run(
            ctx,
            *convert(command, ctx, split(command, rest, registry.usage_of(command))),
        )
    except CommandError as error:
        return Result(command.noun, command.verb, False, ascii_lines(str(error)))
    if isinstance(outcome, Reply):
        raw_lines, raw_posts = outcome.lines, outcome.posts
    else:
        raw_lines, raw_posts = outcome, ()
    lines = [clean for line in raw_lines for clean in ascii_lines(line)]
    posts = tuple(
        Post(
            post.target,
            [clean for line in post.lines for clean in ascii_lines(line)],
            post.activity,
            post.network,
        )
        for post in raw_posts
    )
    return Result(command.noun, command.verb, True, lines, posts)


def _local_key(store: Store, config: Config) -> Callable[[], bytes] | None:
    """The database's key when the pages are served from a directory."""
    served = config.out and not s3_target(config.out)
    return store.signing_key if served else None


def ensure_activity_commands() -> None:
    """Lets loaded activities register their owner commands onto `OWNER_REGISTRY`."""
    from camosur.brain import activities

    for activity in activities.activities():
        hook = getattr(activity, "register_owner_commands", None)
        if hook:
            before = set(OWNER_REGISTRY.nouns)
            hook(OWNER_REGISTRY)
            for noun in OWNER_REGISTRY.nouns:
                if noun not in before and noun not in OWNER_REGISTRY.sections:
                    OWNER_REGISTRY.set_section(noun, "Activities")


def run(
    store: Store,
    config: Config,
    now: datetime,
    text: str,
    sender: str | None = None,
    network: str | None = None,
) -> Result:
    """The reply for one owner DM command; a failure is one line."""
    ensure_activity_commands()
    return run_in(OWNER_REGISTRY, store, config, now, text, sender, network=network)


run_owner = run
