"""What the CLI prints about a configuration: `camosur check`'s every resolved setting,
and the few lines `camosur run` opens with."""

import textwrap
from collections.abc import Iterator, Mapping, Sequence

from camosur.brain.activities import route_shapes
from camosur.brain.config import CHATTINESS_NAMES, Config, Route
from camosur.relay.config import FAMILIES, NetworkConfig
from camosur.relay.config import Config as RelayConfig
from camosur.runner.config import RunSpec
from camosur.shared.config import s3_target

INDENT = "    "
MIN_WIDTH = 20
FAMILY_NAMES = {value: name for name, value in FAMILIES.items()}

NOT_CONFIGURED = "no language model is configured"

Section = tuple[str, dict[str, object]]


def _show(value: object) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if value is None or value == "" or value == () or value == []:
        return "-"
    if isinstance(value, tuple | list):
        return ", ".join(str(item) for item in value)
    return str(value)


def _level(value: int) -> str:
    return f"{value} ({CHATTINESS_NAMES[value]})"


def _route(route: Route | None) -> str:
    if route is None:
        return "-"
    parts = [
        route.model_id,
        "speaks" if route.speaks else "silent",
        f"{route.max_output_tokens} output tokens",
        f"USD {route.input_usd_per_mtok:g}/{route.output_usd_per_mtok:g} per Mtok",
    ]
    if route.max_context_tokens:
        parts.append(f"{route.max_context_tokens} context tokens")
    return ", ".join(parts)


def _server(net: NetworkConfig, host: str) -> str:
    text = f"{host}:{net.port(host)} {'tls' if net.uses_tls(host) else 'plain'}"
    pinned = net.fingerprints.get(host)
    return f"{text} pinned {pinned}" if pinned else text


def _offline_model(config: Config) -> str:
    return f"none: {config.no_model or NOT_CONFIGURED} (offline)"


def _top(spec: RunSpec, source: str) -> Section:
    brain = spec.brain
    return "", {
        "config": source,
        "persona": spec.persona_path,
        "db": spec.db_path,
        "out": brain.out,
        "timezone": brain.timezone,
        **spec.defaults,
        "ignore_prefixes": brain.ignore_prefixes,
        "default_chattiness": _level(brain.default_chattiness),
        "link_titles": brain.link_titles,
        "calendars": brain.calendars,
    }


def _settings(spec: RunSpec) -> Iterator[Section]:
    brain = spec.brain
    made = "" if s3_target(brain.out) else "made in the db"
    yield "pages", {**vars(brain.pages), "key": brain.pages.key or made}
    yield "owner", {"handle": brain.owner_handle}
    if brain.offline:
        yield "routes", {"banter": _offline_model(brain)}
    else:
        yield (
            "routes",
            {name: _route(brain.routes.get(name)) for name in route_shapes()},
        )
    yield "budget", vars(brain.budget)
    yield "catchup", vars(brain.catchup)
    yield "slap", vars(brain.slap)
    yield "reflection", vars(brain.reflection)
    yield (
        "review",
        {
            **vars(brain.review),
            "chattiness_floor": _level(brain.review.chattiness_floor),
            "chattiness_ceiling": _level(brain.review.chattiness_ceiling),
        },
    )
    yield "aws", vars(brain.aws)


def _network(spec: RunSpec, name: str) -> Section:
    brain, net = spec.brain, spec.relay.networks[name]
    owner = brain.owner_for(name)
    return f"networks.{name}", {
        "servers": [_server(net, host) for host in net.servers],
        "channels": spec.channels[name],
        "nicks": net.nicks,
        "realname": net.realname,
        "family": FAMILY_NAMES[net.family],
        "ident": net.ident,
        "owner_masks": owner.masks,
        "owner_accounts": owner.accounts,
        "ignore_prefixes": brain.ignore_prefixes_for(name),
        "default_chattiness": _level(brain.default_chattiness_for(name)),
        "link_titles": brain.link_titles_for(name),
        "calendars": brain.calendars_for(name),
        "botlist": net.botlist,
        "maintainer": net.maintainer,
        "description": net.description,
        "botlist_commands": net.botlist_commands,
        "sasl_username": net.sasl_username,
        "sasl_password_env": net.sasl_password_env,
        "supervised": net.supervised,
    }


def _wrap(text: str, width: int) -> list[str]:
    ascii_text = text.encode("ascii", "backslashreplace").decode()
    return textwrap.wrap(
        ascii_text,
        max(width, MIN_WIDTH),
        subsequent_indent=INDENT,
        break_on_hyphens=False,
    )


def _lines(section: Section, width: int) -> Iterator[str]:
    title, rows = section
    if title:
        yield ""
        yield from _wrap(f"[{title}]", width)
    for key, value in rows.items():
        yield from _wrap(f"{key} = {_show(value)}", width)


def render(spec: RunSpec, source: str, width: int) -> str:
    sections = [
        _top(spec, source),
        *_settings(spec),
        *(_network(spec, name) for name in spec.relay.networks),
    ]
    return "\n".join(line for s in sections for line in _lines(s, width))


def _status_address(config: Config, nick: str) -> str:
    if config.pages_down:
        return (
            f"unavailable, cannot listen on {config.pages.listen} "
            f"({config.pages_down}); set [pages] listen"
        )
    return f"{config.pages.url}/status (sign in: /msg {nick} status)"


def banner(
    relay: RelayConfig,
    config: Config,
    channels: Mapping[str, Sequence[str]],
    claim: str | None,
    width: int,
) -> str:
    """What is running: `channels` are the joined ones per network, `claim` the one-time
    code of a bot nobody owns yet."""
    nick = config.nicks_for(config.default_network)[0]
    lines = _wrap(f"camosur {config.version}", width)
    for network in config.networks:
        joined = channels.get(network)
        own = config.nicks_for(network)[0]
        none = f"none; once yours: /msg {own} channel join #name"
        net = relay.networks[network]
        rows = {
            "network": f"{network} ({_server(net, net.servers[0])})",
            "nick": own,
            "channels": joined or none,
        }
        lines += _lines(("", rows), width)
    model = (
        _offline_model(config) if config.offline else config.routes["banter"].model_id
    )
    rows = {"model": model, "status": _status_address(config, nick)}
    lines += _lines(("", rows), width)
    if claim is None:
        return "\n".join([*lines, *_wrap("owner = already set", width)])
    lines += _wrap("No owner yet. To claim the bot, send:", width)
    return "\n".join([*lines, f"  /msg {nick} claim {claim}"])
